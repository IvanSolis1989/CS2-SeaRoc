# 06 经济、财政与地价税概念（economy-fiscal-agent）

> 审核状态：**DRAFT / PENDING_REAUDIT**（CS2 适配精炼版；全本阅读台账 `READING_LEDGER.json` 已登记 full_read=complete、转换卡已登记 `CS2_CONVERSION_MAP.md` §3.3/§6；待独立 `redteam-auditor` 五维复核；P0 清零前不得变更审核状态）。
> 主责边界：本册主责**预算/OPEX/CAPEX、贷款、税费/服务费/补贴/线路票价、公司经济、需求与就业、财政可持续、地价税（LVT/ELVT）概念**。产业资源/供应链/枯竭归 11；旅游/酒店/景点/Park Adventures 归 12；住房/租金/无家可归/地价防火墙归 05；税率外的具体工程数值不写。
> 前置：先锁定 `finite`/`unlimited` 经济模式并绑定 `save_id`/`run_id`/`synthetic`/`revision`；模式画像按 `save_id`+`synthetic` 跨 revision 复用，`profile.revision` 仅记录最近一次确认；current 审计/地图/时序/决策必须同 revision，旧 revision 产物失效。 [工具: detect_game_mode.py][工具: run_audit.py]
> 定性标签：`[机制: cities2-kb]` 游戏真实机制；`[工具:T4]` 脚本/项目常量（不得冒充国标）；`[论文概念]` 仅核心思想/转换后概念；`[人工接管]` 人类市长或面板确认；`[规划纪律]` 项目双轨/分期规则。
> 标准原文与阅读证据：`docs/standards/sources.json`、`docs/standards/CS2_CONVERSION_MAP.md`、`docs/standards/TAXONOMY_REVIEW.md`、`docs/research/cs2-simulation-inventory.md`；论文阅读笔记见 `docs/papers/reading-notes/06-industry-tourism-economy.md`、`docs/papers/reading-notes/05-landuse-housing-commuting.md`、`docs/papers/reading-notes/04-transit-active-tod.md`。本册财政/经济阈值均为游戏机制或脚本 T4，不来自 GB 国标原文。 [工具: source_contract.py]

## 0. 核心思想

- **双轨财政（T3）**：`finite` 以正现金流、OPEX/CAPEX 可负担和税基可持续为先，现金储备、OPEX 与维护费红线优先于扩张；`unlimited` 解除国库破产拦截、走骨架先行，但**不解除** T0 人类审批、T1 生命线/污染红线、T2 强制条文与微观告警（高租金/地价失衡、进口依赖、失业/技能错配、公用容量、公交满载）。未锁定模式前不得给财政/分区结论。 [机制: cities2-kb][工具: detect_game_mode.py][工具: city_growth_check.py]
- **公共品与使用者付费**：公共服务由税基（住宅按工资、商业/工业/办公按利润）与使用者付费（电、水、医疗、垃圾、教育、道路停车、交通票价等）共同支撑；服务预算百分比影响效率与容量，不能靠击穿水/电/医疗/消防/垃圾最低预算换盈余。 [机制: cities2-kb][工具: run_audit.py]
- **土地价值捕获**：地价受道路可达性、服务覆盖、无污染、需求与购物/学校/工作可达影响；公共投入会资本化进地价与租金。土地价值捕获是把公共投资形成的土地增值回收到公共财政的概念，CS2 无独立“土地税”字段，只能落地为“税率/服务费 + 供给 + 分区”组合。 [机制: cities2-kb Land value][论文概念: LVT 2024]
- **财政可持续与税基多元**：1.1.5 起自动政府补贴移除，市政收入更依赖多元税基、服务费与就业；财政激励应投交通可达性、供应链与教育等共享条件，避免长期补贴低效产能或依赖单一资源税基；贷款只能量力借还，不得当作续命工具。 [机制: cities2-kb v1.1.5][论文概念: 产业集聚 2008][工具: city_growth_check.py]
- **反投机与住房供给 / LVT 原则**：地价税（LVT）概念是对未改良土地价值征税、降低/免除改良价值税，抑制囤地投机、鼓励内填与紧凑开发；生态影响加权地价税（ELVT）把生态价值内生化，但须警惕绿色绅士化、地价上涨与原住民挤出。CS2 无土地/改良分离税率或生态加权税率，只能以“地价/租金告警 + 住房/商业用地供给 + 小地块/紧凑分区 + 税费补贴组合”落地。 [论文概念: Walker et al. 2024 DOI 10.3390/land13111795]
- **D-T 悖论（概念）**：公路扩容不能孤立评价；若扩容吸走公交客流后公交减频/提价以保盈亏，两个模式都会变差。交通扩容须与公交服务、票价、补贴与预算作为同一干预包评估；补贴区分为“补运营者成本”与“补乘客票价”，仅降票价不能自动阻止削线减车。CS2 无均衡成本公式，只作概念与定性检查。 [论文概念: Zhang et al. 2014 DOI 10.1016/j.tra.2014.10.022; Wang et al. 2016 DOI 10.1016/j.tra.2016.11.003]

## 1. CS2 实际机制与字段

### 1.1 财政、税费、服务费、贷款、地图格与公司经济

| 模块 | 游戏内真实机制/字段 | 使用边界 |
|---|---|---|
| 预算与收支 | `cs2_budget`: `totalIncome,totalExpenses,totalTaxIncome,balance,moneyDelta,income{},expenses{}`；`cs2_city_overview.money`；Budget 页显示月收入/支出/月结余与分项 | `budget_totals` 为 source_direct；收入/支出为月率；费用分类 `budget_expense_categories` 为 derived，只有总额时不能断言哪项维护费最高。 [机制: cities2-kb][工具: source_contract.py] |
| CAPEX/OPEX | 建筑/道路/升级有一次性 `Cost` 与月度 `Upkeep`；服务预算 `cs2_service_budgets: services[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}]`，可调 50%–150%，影响效率/车辆/容量与部分覆盖；地图格维护费（1.1.5）、外联服务进口费、贷款月供、Park District upkeep（1.7 DLC）计入支出 | `service_budgets_state` 为 source_direct；source-aligned 严格拒绝旧字典形态（legacy 字典仅展示且 UNVERIFIED）；缺字段按契约阻断，不静默补 0。 [机制: cities2-kb v1.1.5/v1.7][工具: validate_snapshot_schema.py] |
| 税费 `cs2_get_taxes` | 住宅按居民**月工资**征；Commercial/Industrial/Office 按公司**月利润**征；可按 Zone 大类设总税率，并展开按教育水平/产品类型细调；每项范围 **−10% 至 30%**（以 `allowedRange.min/max` 为准）；低税帮助建筑更快升级；**负税率=城市补贴**；返回 `allowedRange{min,max}`、`stalenessWarning`、`taxRates{<TaxAreaType>:{rate,effectiveRateSpan{min,max}}}` | 所有调整不得越界；`stalenessWarning` 时须先人工复核游戏内税率面板再计算，旧税率快照不得用于新提案；1.1.5 起自动政府补贴已移除，负税率是现存定向补贴机制。 [机制: cities2-kb Taxation][工具: source_contract.py] |
| 服务费 `cs2_get_fees` | 可收费：道路（停车）、电力、给水、医疗、垃圾、教育、交通票价（逐线设置）；返回 `fees{<resource>:{fee,estimatedMonthlyIncome,sliderRange{min,max,defaultValue}}}`；政策收费：区 `Roadside Parking Fee` ₡1–50、建筑 `Parking Fee` ₡1–50、城市 `Taxi Minimum Fare`；1.1.5 新增 `Import City Services`（外联派服务车，费用随人口规模计，默认关闭） | 具体默认费率/旧 Wiki 弹性随版本敏感，只查当前 `sliderRange` 与面板；服务费高低会影响消耗、公司效率与幸福度（方向性机制），不把旧弹性精确数值当硬阈值。 [机制: cities2-kb services/economy/policies v1.1.5][工具: source_contract.py] |
| 贷款 `cs2_get_loan` | 按里程碑授予借款上限；可部分/全部提前还款；月还款增加月度支出；返回 `currentLoan{amount,dailyInterestRate,dailyPayment}`、`creditworthiness`；unlimited money 下贷款页不显示 | 额度/利率/月供比例与 City Hall/Central Bank 降息精确百分比在旧 Wiki 文本冲突且版本敏感，不写死；缺失时标 `UNOBSERVABLE_MANUAL_CHECK` 并以游戏内贷款面板/建筑信息面板为准。 [机制: cities2-kb Loans][人工接管] |
| 地图格 `cs2_tiles_info` / `cs2_list_map_tiles` | `cs2_tiles_info`: `totalTiles,ownedTiles,availableToPurchase,upkeepEnabled,upkeepCostMultiplier`；`cs2_list_map_tiles`: `permitsRemaining,moreMilestonesGrantPermits,money,tiles[]`；购格需金钱+扩张许可；首 9 格免维护，其余按购价递增比例收月度维护费（2024 开发者日志 5%→25% 仅版本敏感口径，以 `upkeepCostMultiplier`/面板为准） | `map_tiles_and_money` 为 source_direct，但地图格不在 19 个 `FULL_REQUIRED_BLOCKS` 内，需单独采数/补证；`Unlock all map tiles` 会禁用成就与地图格维护费（须人工确认）。 [机制: cities2-kb Map tiles][工具: source_contract.py] |
| 土地/租金/建筑等级 | 地价沿道路扩散，受服务、可达性、污染、需求影响；Economy 2.0 移除虚拟房东：租客共担 upkeep，租金由地价、区划类型、建筑等级、地块面积与空间系数决定；付足 upkeep→建筑状况/等级上升，付不起→下降、弃置/坍塌；等级 1–5 提高容量/效率并提高维护/租金；高租金通知按收入而非现金 | 租金/住房/无家可归细则归 05；本册只取地价/租金对财政、公司成本与税基的影响。 [机制: cities2-kb Economy 2.0][05 分册] |
| 需求 `cs2_demand` | `residential{householdDemand,buildingDemand{low,medium,high},factors}`、`commercial`、`industrial`、`office`、`storage`；需求由家庭构成、财富、就业、消费者、公司、空置、税收、服务/学校容量、无家可归等综合决定；1.1.5 家庭按可支配收入算需求，1.6.2 修正住宅需求城市规模敏感，1.6.0/1.7 修正商业需求 | 不得沿用“堆住宅=涨需求”旧经验；需求是信号不是放行绿灯，须叠加 `cash_ok`、无 utility critical 与 05 TIA/分期约束。 [机制: cities2-kb Zoning Demand + 补丁] |
| 公司与效率 | Commercial/Industrial/Office 由具名/品牌公司入驻；公司购买投入、付工资/租金/税、销售产出；本地销售利润高于出口（出口越远利润越低、市场会过饱和）；效率默认 100%，受员工幸福、员工数量、城市生产专门化、签名建筑加成、电价、水费、邮递、教育匹配、生病/受伤缺勤等影响；Company Profitability InfoView 仅可人工看平均利润 | MCP 无逐企业盈利/租金/投诉字段（`company_rent_profit_complaints` blind）；公司税按利润逐月征收，可按产品/资源类别差异化；生产链/进出口细则归 11。 [机制: cities2-kb Economy/Production][工具: source_contract.py] |
| 劳动力与工资 `cs2_labor` | `employed,unemploymentRate,homelessCitizens,homelessnessRate,jobs{total,free,totalByEducation,freeByEducation},ageStructure{children,teens,adults,seniors,totalCitizens}`；工资按教育等级分档；外联通勤工不在本市缴税、不入住、不列入人口/工作地信息；家庭儿童/养老/失业补助为游戏外部转移、不扣市政账 | 工资金额、补助金额与税率起征点为旧快照/版本敏感，不写成规则数值；缺失时 `UNOBSERVABLE_MANUAL_CHECK` 查劳动力/就业面板。 [机制: cities2-kb Citizens][工具: source_contract.py] |

### 1.2 数据分层、脚本 T4 与盲区速查

| 指标/字段 | 分类 | 口径与缺失处置 | 人工面板 |
|---|---|---|---|
| `budget_totals` / `tax_rates` / `service_budgets_state` / `map_tiles_and_money` / `loan_and_fees` / `production_resources` / `natural_resource_maps` | source_direct | 可直接采信，但须校验 schema、身份与时效（`stalenessWarning`） | — |
| `budget_expense_categories` | derived | 由 `expenses{}` 分类归并；只有总额时不能断言维护费最高项 | 预算/服务预算分类明细 |
| `maintenance_cost_exact` | blind | 快照无单列维护费保证；`maintenance_known=false` 时维护费比输出 `null`，标 `UNOBSERVABLE_MANUAL_CHECK`，严禁按 0 算绿；脚本仅按 `expenses` 键名含 maintenance/upkeep 汇总作代理 | 预算/服务预算面板费用分项 |
| `company_rent_profit_complaints` | blind | 无企业级租金负担/利润率/投诉；高租金/低利润集群与补贴方向只能待人工核验或对代理输入预警 | 经济/企业面板（租金负担、利润率、投诉） |
| `import_dependence_exact_share` | blind | `production.importExport` 是仓储贸易净额；用 `production.resources` 的 `balance/consumption` 赤字代理只能作预警，不得当 source_direct 绿灯或对外宣称闭环达标 | 生产/进口资源面板 |
| `game_economy_mode_unlock_all` | blind | 无法判定 `finite`/`unlimited` → 禁止建设类派单与财政放行结论 | 选项/难度面板 |
| 关联盲区（跨册） | blind | `transit_daily_riders_capacity`、`leisure_venue_capacity_visitors`、`nonrenewable_remaining_depletion`、`building_occupancy_households`、`service_actual_coverage_capacity` 等仅可人工面板核验，不得按 0/正常填报 | 公交/旅游/资源/住房/服务面板 |

- 统一纪律：凡 blind 字段未取得实测值一律输出 `status:"UNOBSERVABLE_MANUAL_CHECK"` + `manual_check_hint`；`run_audit.py` 存在未人工清理的 UNOBSERVABLE 阻断项时 `build_allowed=false`；人工清理只对当次 `save_id/run_id/synthetic/revision` 生效，换档、改地形或新 revision 必须重扫。 [工具: run_audit.py][人工接管]

## 2. 标准/论文转换表

| 来源 | 原文核心思想/指标 | CS2 机制/字段 | 转换结果（游戏内用法） | 定性/排除边界 |
|---|---|---|---|---|
| 财政/税费/贷款/使用者付费标准与论文概念（`CS2_CONVERSION_MAP.md` §3.3） | 财政可持续、公共品与使用者付费、债务风险、税费调节 | `budget`、`service_budgets`、`cs2_get_taxes`、`cs2_get_fees`、`cs2_get_loan`、OPEX/CAPEX、冷却期 | 税率/费用与预算按脚本 T4 与游戏 `allowedRange` 执行；调税/票价 2 月、新轨交/立交 3 月、学校 6 月冷却；`cash<0` 为 T1 红线 | 机制+工具 T4；现实累进税率表/宏观模型/精确债务公式排除 |
| Walker et al. 2024, *Land* 13(11):1795（LVT） | 仅对未改良土地价值征税、降低/免除改良价值税；抑制囤地投机、提高开发强度与密度、压缩投机收益 | CS2 无“土地价值 vs 改良价值”分离税率/税基字段；仅有区划税率（−10%–30% allowedRange）、`land_value_index`、`high_rent_pct`、住房/商业需求 | 原则：避免对开发改良与持有土地同等惩罚；地价/租金过热时用“允许范围内税率调节 + 增加住房/商业用地供给 + 小地块/紧凑分区”组合，并监测地价/租金/无家可归 | 概念（原则）；税率 3.5%/10%、房价降幅 27.8%/30.8%、税负 +512%/+580% 等数值全部排除；不得写成 CS2 原生 LVT |
| Walker et al. 2024（ELVT） | 按生态潜力 EP × 生态价值 EV 调整 LVT、修复减免；保护城市自然空间；绿色绅士化/地价加速上涨/修复套利风险 | CS2 无 EP/EV 字段与生态加权税率；对应绿地/污染/生态保护概念（09 主责）与地价监测 | 仅作“生态价值内生化”理念：高生态价值/潜力空间优先保护、少开发；政策后复测地价/租金/无家可归；必须与住房供给、保障房/福利兜底、地价防火墙联动 | 参考概念（风险提示）；公式/税率/补贴阈值全部排除 |
| Barbić 2024, *Economies* 12(12):337（旅游—住房—土地） | 旅游强度更推高公寓（投资性）购买而非家庭自住房；短租占比与住房建设用地购买正相关；市政环保/住房支出与住房需求/土地市场正相关（宜居性资本化） | CS2 无公寓/家庭住房交易、短租、购房贷款字段；有 `land_value_index`、`high_rent_pct`、`gridmaps.landValue`、`labor` 无家可归、`budget` 服务支出 | 旅游/酒店扩张伴随地价/租金/无家可归压力时，优先保护居住用地与增加住房供给；环保/宜居投入须与地价防火墙联动，防“改善→地价涨→挤出原住民” | 概念+参考概念（监测）；回归系数、R²、样本、面板年份排除；短租管制仅政策概念，不写成游戏机制 |
| Zhang et al. 2014（DOI 10.1016/j.tra.2014.10.022）与 Wang et al. 2016（DOI 10.1016/j.tra.2016.11.003）：D-T 悖论与公交补贴 | 公路扩容→公交客流降→为保盈亏减频/提价→双模式恶化；区分运营成本补贴与乘客补贴；补贴需覆盖固定运营成本才有意义；低票价须配足够班次与路权 | `roads`/`traffic` + `transit_lines`/`transit_stops` + `budget` + 线路票价/补贴；冷却 2/3 月；02 满载 >90% 加车/扩站 | 01/02/06 联审：道路扩容与公交服务/票价/补贴/预算作为同一干预包评估；扩容后若小汽车拥堵未改善且公交使用/服务双降，触发 D-T 式复核并回滚或改配资源；补乘客（降票价）不自动防削线，须同时保住/增加车辆与频率 | 概念+项目 T4（服务阈值沿用 02/06）；B>F、N>N̄、HK$ 参数、效用/成本函数、路桥时变收费专款全部排除 |
| Lu & Tao 2008 MPRA 6597（产业集聚财政外部性） | Marshall 三机制（知识溢出、劳动力池、投入共享）+规模经济/资源禀赋；地方保护/市场分割保护低效产能；出口与知识溢出重要性上升 | CS2 无地方保护/关税/国企份额；有专门化工业、供应链、教育/研发、办公、货运外联（11 主责） | 财政投共享条件（交通可达、供应链/仓储、教育），避免长期补贴落后产能与单一税基依赖；产业布局细节归 11；地方保护只作反市场分割原则 | 概念；EG γ、Gini/Herfindahl、2SLS/IV、回归系数、75.98%/16.2%/7.82% 等全部排除 |
| Qi et al. 2025, *Land* 14(6):1292（资源枯竭城市财政转型） | 资源枯竭与人口/经济收缩可伴随工业用地反增、闲置废弃主导；需生命周期式再开发与接续产业，避免“修复后再闲置” | `resources` 剩余量/枯竭（11 主责）；`budget` 转型预算；10/12/08 接续（加工/旅游/办公/高教）；货运走廊 04（`<25%/<10%` 为既有工具 T4，不是论文阈值） | 资源剩余预警时把新增财政资源从“扩采”转向加工/接续产业/公共服务/货运重构；税基多元化、不再投向新开采扩产；转型项目仍过 OPEX 与 T1 红线 | 概念；11.01 km²/144 宗/87.5%/Kappa/4 维 13 指标权重等全部排除；低效工业用地诊断归 11 |
| cities2-kb Economy 2.0/需求/劳动力机制 | 政府补贴移除、虚拟房东移除、租金/建筑等级/租客共担 upkeep、税率细调、服务费影响、贷款、地图格维护费 | `budget`、`tax_rates`、`fees`、`loan`、`tiles`、`demand`、`labor`、`production` | 按 §1/§3/§4 游戏机制与脚本 T4 执行；旧版政府补贴/虚拟房东不作当前机制 | 机制（版本敏感数值标注旧快照，不写死） |

## 3. 预算 / CAPEX / OPEX / 贷款与双轨纪律

### 3.1 双轨纪律（T3）

- **模式锁定**：`/state` 无 `economy_mode/unlimited_money/unlock_all`，必须由 `detect_game_mode.py`/`logs/save-profile.json` 锁定；无法确认时输出 `UNOBSERVABLE_MANUAL_CHECK`，请人类市长查看游戏内『选项/难度』面板后 `--confirm finite|unlimited --save`；模式未知时不得给财政/分区放行结论、不得派建设类工单。 [工具: detect_game_mode.py][人工接管]
- **finite 国库与跑道**：现金储备红线默认 **100,000**（`--reserve` 可调）；`money<0` → `CASH_NEGATIVE`（critical；同时属 `forecast_trends.py` T1 红线），立即停非必要 CAPEX 并查贷款/税率/服务预算；`money<reserve` → `CASH_RESERVE_LOW`（high）冻结高维护费新项目（地铁/地标/大学大医院等）；周跑道 `weeks_to_bankruptcy = 现金 / |月结余| × 4.345`（仅当 `balance<0` 且 `money>0`）：**<4 周** `BANKRUPTCY_RISK`（critical，冻结非关键支出、禁止高维护费建设与免费公交新线），**<8 周** `CASH_RUNWAY_LOW`（high，延期高维护费项目）。 [工具: city_growth_check.py][工具: audit_city_systems.py]
- **cash_ok 与扩张条件**：`cash_ok(money,reserve,runway,balance)` 要求 `money≥reserve`、`runway≥8`（若存在）、且当 `balance<0` 时 `money≥2×reserve`；只有 `cash_ok` 且无 utility critical 时，RCI 单项 ≥60 才可作“小批量分区”候选，单次仍受 05 TIA（≤2 完整街坊、人口 10%–15% 或 0 人口 bootstrap ≤1200、v/c 人工确认 ≤0.85）约束，不得把 RCI 高当无限扩区绿灯。 [工具: city_growth_check.py][05 分册]
- **T1 民生例外**：现金低于红线或跑道 <8 周时只冻结高维护费项目；供水/供电/垃圾/医疗等 T1 生命线扩容不冻结，但须在提案卡写明例外依据；现金 <100,000 但供水负载 92% 时先保 T1 供水扩容、同时冻结地铁/地标/大学大医院等高维护费项目。 [工具: city_growth_check.py][机制: 本手册 T1]
- **unlimited 骨架先行**：仅解除国库现金与 OPEX 破产拦截；`city_growth_check.py` 骨架清单为：外环/绕城高速 → 地下/高架主干（全立交立体主干） → 高压环网 + ≥2 处变电站 → 轨交骨架 → P+R 预埋；骨架字段属 `infrastructure_skeleton_flags` blind（source-aligned 的 `rail_skeleton` 亦按 unknown），须人工/面板确认，不得把“线路存在”当骨架完成。不得把骨架先行套用到 finite。 [工具: city_growth_check.py][工具: source_contract.py]
- **unlimited 仍保留的微观纪律**：T0 人类审批、T1 生命线/污染红线、T2 强制条文全部保留；高租金/地价失衡、进口依赖、失业≥10% 或技能错配、公用负载、公交满载 >90% 仍告警；政策工具限于精准负税/补贴、公交低票价/免票 + 加密班次、地价/租金税收调控（概念）、保障房供给（05），**禁止全城零税率或放弃服务预算绩效**。 [工具: city_growth_check.py][工具: audit_city_systems.py]
- **存档与 revision**：切换存档须重新匹配 `save_id`+`synthetic` 画像；同一 `save_id`+`synthetic` 的 `economy_mode` 跨 revision 复用，`profile.revision` 仅最近确认、不因与 summary revision 不同而阻断；current snapshot/audit_summary/map/timeseries/decisions 必须同当前 revision，跨 revision 改动须新 run 全量重扫并归档旧 revision 时序，旧 revision 产物作废不得接力。 [工具: run_audit.py][人工接管]

### 3.2 OPEX、维护费与服务预算红线

- **OPEX 警戒（budget 月率：支出/收入）**：`>70%` 观察（监控月度现金流、保持 ≥15% 盈余）；`>85%` `OPEX_RATIO_HIGH`/`FINITE_OPEX_RATIO_HIGH`（high）停止新增高维护费设施、优先提高就业/税基；`>100%`（critical）冻结所有扩张性支出；`cash<0` 先停非必要 CAPEX 并查贷款/税率/服务预算。 [工具: city_growth_check.py][工具: audit_city_systems.py]
- **维护费警戒（维护费/收入）**：`>35%` 黄灯（`MAINTENANCE_RATIO_HIGH` medium / `FINITE_MAINTENANCE_HIGH` medium；新增项目必须先算 OPEX，优先低成本分期）；`>50%` 红灯（`MAINTENANCE_RATIO_CRITICAL` high；关停/精简低效高维护设施，避免 OPEX 反噬）。 [工具: city_growth_check.py][工具: audit_city_systems.py]
- **维护费口径边界**：`maintenance` 非数值或无 maintenance/upkeep 费用键时 `maintenance_known=false`、维护费比输出 `null`，必须标 `UNOBSERVABLE_MANUAL_CHECK` 并请人类查『预算/服务预算』面板费用分项，严禁按 0 算绿；仅拿到总额（balance/income/expenses）而无费用分类时不能断言“哪项维护费最高”。 [工具: city_growth_check.py][工具: source_contract.py][人工接管]
- **服务预算绩效**：读 `cs2_service_budgets.services[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}]`，优先处理“预算高、效率低、建筑分散”的服务；削减/精简不得击穿水/电/医疗/消防/垃圾清运最低服务预算；先砍/并低效与空置重复设施（重叠公交线路、空置高 OPEX 场馆），不得为凑盈余牺牲 T1。 [工具: run_audit.py][工具: source_contract.py]
- **市政余量联动**：水/电/污水/垃圾负载 ≥80% 规划扩容、≥85% 高优先、≥95% 或容量 ≤0 且用量 >0 为 `utility critical`；utility critical 时冻结新增住宅/工业分区（07 主责）。 [工具: city_growth_check.py][07 分册]
- **预算不可观测**：桥接离线、预算字段缺失或 `service_budgets` 非 source-aligned 数组时，不得用旧快照推算当前 OPEX；保持 `UNOBSERVABLE_MANUAL_CHECK` 并冻结高维护费新项目。 [工具: run_audit.py][人工接管]

### 3.3 CAPEX、贷款与地图格

- **先算 OPEX 再谈 CAPEX**：维护费/收入 >35% 不得新增高 OPEX 设施；优先诊所/小学/小游园/中型公用设施，避免早期大医院/大体育场/地标（08/07/12 主责）；大型地标/体育场/机场/港口/新片区属 T0，须先出 2 个备选方案、基准槽/回滚槽，人类市长批准后才可出施工单。 [工具: city_growth_check.py][人工接管]
- **贷款**：借款上限随里程碑提高，可部分/全部提前还款，月还款计入月度支出；`unlimited` 下贷款页不显示；贷款额、利率、可用额度以 `cs2_get_loan`/游戏贷款面板为准，缺失标 `UNOBSERVABLE_MANUAL_CHECK`，不得假设可借新债续命；现金 <红线或跑道 <8 周时不得新增贷款或靠新债上高维护费项目；`City Hall`/`Central Bank` 降息/进口成本效果文本冲突且版本敏感，不写精确百分比，按建筑信息面板/实测。 [工具: source_contract.py][机制: cities2-kb Loans][规划纪律][人工接管]
- **地图格维护费（Tile Upkeep）**：购新格需金钱 + `Expansion Permits`；首 9 格免维护，其余格按月计维护费并受 `upkeepEnabled/upkeepCostMultiplier` 影响；前期只买与已建区相邻、1–2 期内有明确开发时序的地块；`OPEX/收入 >85%` 时禁止购新地；禁止飞地跳建与无时序囤地（游戏允许不相邻购格，但财政上应避免未开发格拖累 OPEX）。 [机制: cities2-kb Map tiles/1.1.5][工具: cs2_tiles_info][规划纪律]
- **预算与服务费/补贴边界**：服务预算百分比与税费/服务费调整必须留痕；存在 `stalenessWarning` 的税率/费用快照不得用于新提案；任何超出现有机制的“自动政府补贴/财政转移支付”不得写进方案。 [工具: source_contract.py]

### 3.4 每期财政复核顺序（操作速查）

1. 身份与模式：核对 `save_id/run_id/synthetic/revision`、模式画像与 `profile.revision` 政策；模式未知先暂停。 [工具: run_audit.py][人工接管]
2. 现金流：记录 `money`、月收入、月支出、月结余、维护费、贷款月供；按 `budget` 月率计算 OPEX% 与维护费%，另算周跑道并按 §3.2 标黄/红。 [工具: city_growth_check.py][工具: audit_city_systems.py]
3. 服务预算绩效：查 `budgetPercent/efficiencyPercent/estimatedUpkeep/buildings`，优先处理高预算低效率，削减不得击穿 T1。 [工具: source_contract.py]
4. 税费/服务费合法性：查 `cs2_get_taxes` 的 `allowedRange/stalenessWarning` 与 `cs2_get_fees` 的 `sliderRange`，越界/过期先人工复核面板。 [工具: source_contract.py]
5. 市政余量与土地：查水/电/污水/垃圾负载、地图格 `ownedTiles/permitsRemaining/upkeepEnabled/upkeepCostMultiplier` 与已购未开发时序。 [工具: city_growth_check.py][工具: cs2_tiles_info]
6. 公司/就业与需求：区分 source_direct 与盲区，查失业、技能错配、高租金/低利润企业（缺实测则人工面板），按需精准税补而非普降税。 [工具: audit_city_systems.py][人工接管]
7. 冷却与时序：把调税/票价、轨交/立交、学校等干预写入 `timeseries.jsonl` 的 `interventions` 并记录基准槽；按 `forecast_trends.py` 判 `IN_COOLDOWN`/T1 覆盖。 [工具: forecast_trends.py]
8. 提案卡：按 §7 输出 ≤20 行提案卡，必附模式、UNOBSERVABLE 清单、人工审批项与基准/回滚槽。 [工具: render_dashboard.py]

## 4. 税费 / 服务费 / 补贴 / 票价、冷却与公司经济

- **税率调整纪律**：税率只能按区划大类与游戏支持的细分（教育水平/产品类型）在 `allowedRange` 内调整；住宅低/中/高密与商业/工业/办公按收入或利润征税；不得对低利润企业再征高税；低税有助建筑升级，但不得以全城免税换增长；负税率（≥`allowedRange.min`）可作为定向补贴，且须每期复核受补企业盈利与就业，严禁全行业无差别补贴。 [机制: cities2-kb Taxation][工具: source_contract.py]
- **差异化与精准补贴**：低学历/蓝领低税或负税用于留住产业工人与升级；紧缺中间品（木材、金属、塑料等）、进口替代、受高租金冲击小企业与紧缺蓝领可精准减税/负税（供应链与产品分类归 11）；高端办公/高科技可适度征税但不得赶走企业；出现高租金低利润集群时先补住房与商业用地供给（05），再谈加税。 [机制: cities2-kb Taxation][11 分册][05 分册]
- **1.1.5 补贴口径**：自动“政府补贴”已随 Economy 2.0 移除，不得再写为当前兜底机制；现存定向工具是负税率（城市补贴）与预算内的服务/线路投入。 [机制: cities2-kb v1.1.5]
- **服务费使用**：电/水/医疗/垃圾/教育/停车/票价逐项有 `sliderRange`，调整前看 `estimatedMonthlyIncome` 与对服务容量/公司效率的影响；不能靠把服务费拉满或削减水/电/医疗/消防/垃圾最低预算来凑盈余；先精简低效重复设施与空置高 OPEX 资产，再评估收费与预算百分比（预算 50%–150% 影响效率/容量）。 [机制: cities2-kb services/economy][工具: source_contract.py]
- **线路票价与公交补贴**：交通票价逐线设置；`finite` 低票价/换乘优惠须以财政可承受为前提（`money<reserve`/跑道 <8 周冻结高维护费新增；周跑道 <4 周脚本 `BANKRUPTCY_RISK` 直接阻断 `build_toll_free_transit`，不得新增免费线路；`OPEX/收入 >85%` 停止新增高维护费设施）；`unlimited` 可低票价/零票价，但满载 >90% 必须先加车/扩站，低票价不是无限运能；冷门接驳线仅按 02/既有 T4 口径处理。 [工具: city_growth_check.py][02 分册]
- **D-T 联审概念**：新增/扩建道路容量、立交或轨道时，01/02/06 必须把道路扩容与公交服务、票价、补贴、预算作为一个干预包评估；禁止“公路扩容后公交客流下降就顺势减车/提价保盈亏”的反射操作；若扩容后小汽车拥堵（`traffic`）未改善且公交使用/服务双降，判 D-T 式反噬风险，优先回滚道路方案或补公交运力、补贴与路权。成本补贴（补运营者、概念上需覆盖固定运营成本）与乘客补贴（降票价）须区分；CS2 不作 B>F 精确计算，也不模拟 Vickrey 时变路桥收费专款。 [论文概念: Zhang et al. 2014; Wang et al. 2016][01/02 分册]
- **冷却与防震荡（`forecast_trends.py`）**：干预事件写入时序 `interventions`（或 `--timeseries` 每行含 `interventions`）；冷却窗口：`tax_fare` **2 月**（冻结影响域 `cash/land_value_index/high_rent_pct`）、`transit_grade` **3 月**（`land_value_index/high_rent_pct`）、`school` **6 月**（`elementary_saturation_pct`）；冷却期内受影响指标输出 `status:"IN_COOLDOWN"`、`rollback_blocked=true`，禁止因短期阵痛反向微调；`cooldown_months` 可覆盖默认窗口。 [工具: forecast_trends.py]
- **前馈击穿阈值（T4 默认）**：`land_value_index >150`、`high_rent_pct >35`、`cash <0`、`elementary_saturation_pct >100`、`power_reserve_pct/water_reserve_pct <20`、`garbage_load_pct >95`；预测到击穿进入前馈清单。T1 存亡红线（`power_reserve_pct/water_reserve_pct/electricity_reserve_pct/cash/garbage_load_pct/garbage_overflow_pct/pollution_index/air_pollution/water_pollution/ground_pollution/noise_pollution`）击穿时输出 `T1_REDLINE_OVERRIDE` 立即处置，优先于冷却限制。 [工具: forecast_trends.py]
- **公司经济与就业信号**：公司效率受员工幸福/数量、电价、水费、邮递、教育匹配、签名建筑等影响，故服务费与市政可靠性也是营商环境；本地销售优先、出口利润随距离衰减（细节归 11）；`company_rent_profit_complaints` 为 blind，不得编造企业利润/租金精确值。 [机制: cities2-kb Economy][工具: source_contract.py]
- **高租金/低利润集群与失业 T4**：`audit_city_systems.py` 对单企业按租金负担 ≥40% 或利润率 ≤0 计入风险，同片区 ≥3 家为 `high`、否则 `medium`，只输出最严重前 4 个片区（`company_rent_profit_complaints` 缺失时只能基于人工/代理输入预警）；`city_growth_check.py` 另以 `rent_burden_pct`/`high_rent_pct ≥35%` 或高租金投诉 ≥5 判 `MICRO_HIGH_RENT_RISK`；两套输入口径分别保留、不得混改阈值。失业率 ≥10% 或 `education_mismatch=true` → 高优先级，先查教育/技能匹配（08）并匹配岗位结构；高学历不足先补中学/大学与技能链路，不得先堆高端办公再补教育。 [工具: audit_city_systems.py][工具: city_growth_check.py][08 分册]
- **需求与税收/就业联动**：住宅需求按家庭收入/就业/空置等综合判断；商业需求按客流/消费/库存平衡，空置高先查可达性与消费而非盲目扩商业；办公需求依赖受教育人口/大学转化（11/08）；不得用单一需求指标宣称政策有效（代理行为与城市级需求修正可能不一致）。 [机制: cities2-kb Zoning Demand/1.1.5–1.7 补丁][11 分册][08 分册]

## 5. LVT / ELVT / 旅游—住房—土地联动概念（引 05/11/12）

- **LVT 原则（概念，不可游戏直接设税种）**：对未改良土地价值征税、降低/免除改良价值税，抑制囤地投机、提高开发资本强度与密度、压缩投机收益。CS2 **不存在**“土地价值 vs 改良价值”分离税率、土地价值单独税基、生态加权税率、空置税或短租税字段；只能落地为“允许范围内税率调节 + 增加住房/商业用地供给 + 小地块/紧凑分区 + 05 地价防火墙/保障房”组合，并监测 `land_value_index>150`、`high_rent_pct>35`、租金投诉与 `labor.homelessnessRate`。严禁把 LVT 等同“对全部住房/改良价值普加税”，以免抑制改良与供给。 [论文概念: Walker et al. 2024][05 分册]
- **ELVT 与绿色绅士化警示**：生态加权地价税/修复减免仅作“生态价值内生化”理念；高生态价值/高潜力空间优先保护、少开发（09/11），但这会提高开发密度与可达性、加速地价上涨，可能挤出原住民（绿色绅士化），也可能被“修复换低税”套利。此类政策不得单独使用，必须与住房供给（尤其小地块/中低密度）、保障房/福利兜底（05/08）、地价防火墙联动，并在政策后复测地价/租金/无家可归。 [论文概念: Walker et al. 2024][05 分册]
- **旅游—住房—土地联动（引 05/12）**：旅游强度上升会推高投资性公寓/住房需求结构变化，短租扩张与建设用地购买正相关；市政环保/住房支出等宜居投入也会资本化进地价/租金。CS2 不模拟短租、公寓 vs 家庭住房交易或购房贷款；规划上要求酒店/旅游用地扩张不得挤占住宅供给，旅游升温伴随地价/租金/无家可归压力时优先保护居住用地、增加小地块/中密度供给，并对受租金/客流冲击小商业精准税补（05/06/12 联审，旅游大项目仍走 12 承载力与 T0/TIA）。 [论文概念: Barbić 2024 DOI 10.3390/economies12120337][12 分册][05 分册]
- **资源枯竭与产业税基转型（引 11）**：资源型城市可能出现“经济/人口收缩但工业用地反增、闲置废弃主导”的财政陷阱；不可再生资源剩余 `<25%`（预警）与 `<10%`（危机）为 11 册既有工具 T4，不是论文阈值。`<25%` 起新增财政资源不再投向新开采扩产，转向加工/接续产业/公共服务/货运走廊重构（11/04/12/08），并避免“修复后再闲置”、长期补贴落后产能与单一资源税基依赖；产业集聚的财政角色是投共享条件（交通、供应链、教育），地方保护/市场分割只作反模式原则。 [论文概念: Qi et al. 2025; Lu & Tao 2008][11 分册]
- **概念与机制边界**：LVT/ELVT/旅游外溢/产业集聚均只作概念或参考概念，不写成 CS2 原生税种、公式、税率或硬阈值；任何税率调整仍须在 `cs2_get_taxes.allowedRange` 内并遵守 2 月冷却。 [论文概念][工具: source_contract.py][工具: forecast_trends.py]

## 6. excluded_non_cs2 清单

> 下列内容已在标准/论文阅读笔记中见证（seen），但按 `COLLATION_RULES.md` §7–§8 与 `CS2_CONVERSION_MAP.md` §4 标为 `excluded_non_cs2` 或仅离线保留；本册不将其作为规则、硬阈值或伪实测值。

| 来源/类别 | 已读但排除/降级的现实内容 | 本册处理 |
|---|---|---|
| 现实宏观/财政制度（CS2 不模拟） | GDP/CPI/通胀/汇率、复式记账/资产负债表/折旧/资本预算/债券、累进个人所得税法定税率表、企业三表/股价/信用评级、投入产出精确系数、政府间财政转移支付 | `excluded_non_cs2`；只用 `budget` 月收支分项、建筑 Cost/Upkeep、税率 −10%–30%（allowedRange）、服务费、贷款额度/利息、公司盈亏/效率、租金机制作代理；1.1.5 起自动政府补贴已移除，不得把旧版补贴当现代机制 |
| 旧 Wiki/版本敏感数值 | 1.0 政府补贴递减规则；服务费弹性精确百分比（±1%→消耗/效率/幸福变化）；服务预算 50%→25%/150%→125% 效率映射；贷款额度 ₡100,000–26,100,000 与月还款 2.3%–20%；City Hall/Central Bank −1%/−2%/−50% 利率文本；地图格维护 5%→25%（2024 日志）；工资/补助固定金额 | 仅作旧快照/版本敏感说明，不写死为规则；以当前面板、`allowedRange`、`sliderRange`、`upkeepCostMultiplier`、`cs2_get_loan` 实读为准 |
| 论文 #27 LVT/ELVT（Walker et al. 2024） | ABM 100×100 元胞（不是 CS2 格）、0.325–6 英亩地块、税率 3.5%/10%、`eco_burden_denom` 20–140/基线 50、修复成本 5,000 美元/英亩、折现率 10/25/33%、EP/EV 公式、房价降幅 27.8%/30.8%、无房户 64%→27.5%/28.1%、税负 +512%/+580%、投机者财富变化、式 1–19 | 全部不进入规则/脚本；只保留“税土地非改良、抑投机促内填；ELVT 生态价值内生化；绿色绅士化/地价上涨风险”概念方向 |
| 论文 #51 旅游—住房—土地（Barbić 2024） | 面板回归系数（0.001、0.003、6.3×10⁻⁶、1.6×10⁻⁶、3.3×10⁻⁷、−0.009、1.46、0.02、−0.04、−0.016 等）、R² 0.96/0.53/0.68、N=1,245/1,146/2,256、样本 196/375/459 城、2012–2021 面板、公寓/家庭住房/城市土地成交量与中位价、短租占比 | 全部排除；CS2 无短租/购房贷款/交易面板；短租牌照/短租所得税/长期租赁引导仅作政策概念，不写成游戏可设税种 |
| 论文 #10/#35 D-T 与公交补贴 | 双模式均衡广义成本、效用/运营成本函数、BPR 函数、需求 d=10,000、β=1.5 HK$/min、容量 2,000→6,000/5,275/5,671/5,900 等、B>F、N>N̄、HK$ 参数、精细时变路桥收费/收费收入专款 | 公式与数值全部排除；只保留“扩容须同评估公交服务/票价/补贴/预算、区分成本补贴与乘客补贴、补贴不自动阻止减车、低票价+高频+路权组合”概念；CS2 无 Vickrey 时变收费/专款字段 |
| 论文 #56 产业集聚（Lu & Tao 2008） | EG γ 指数、Gini/Herfindahl 分解、1998–2005 企业面板、2SLS/1995 普查工具变量、全部回归系数、75.98%/16.2%/7.82% 与美英法比例、出口/新产品/投入强度阈值 | 全部排除；地方保护主义/市场分割不写成 CS2 机制；只保留“财政投共享条件、避免长期补贴低效产能与单一税基”原则；产业集聚测算与工业布局细节归 11 |
| 论文 #20 资源枯竭城市（Qi et al. 2025） | 4 维 13 指标权重（0.356/0.333/0.311 等）、AHP-EWM-博弈论组合、FAR<0.3/绿地<10%/>20%/固投低于均值 20%/地均就业低于均值 50%/污染≥3 级/专利≤1/区位等级=3 等阈值、144 宗/11.01 km²/98 宗/7.63 km²/46 宗/3.38 km²、5.4%、87.5%、Kappa 0.785、SDE/KDE 公式 | 全部排除；`<25%/<10%` 为既有工具 T4，不归本文；低效工业用地五类型/诊断/再开发框架归 11；06 只保留资源枯竭型财政转型与税基多元化概念 |
| 跨册越界内容（不复制） | 产业资源/供应链闭环/进出口/货运、旅游吸引力/酒店/景点/Park Adventures 门票与公园政策、住房/租金/无家可归/地价防火墙/小地块/TIA 数值、市政/教育/医疗/消防覆盖半径、道路/交通工程数值 | 分别归 11/12/05/07/08/01/15；06 只在财政、税费、预算、冷却与联审接口引用，不重复设硬阈值 |
| 无 CS2 字段的现实工具/工程 | 国家/地方标准中的税率与税制公式、短租管制/租户保护/社区土地信托/文化商业区/营业中断基金、空置税/土地闲置税/土地价值税/生态加权税/分离税率（split-rate）作为游戏可直接设定的税种、GDP/CPI 等外部经济指标、任何无字段的工程/设备数值 | 一律 `excluded_non_cs2`；不写成 CS2 原生税种/字段/脚本阈值；LVT/ELVT 概念只按 §5 转化 |

## 7. 提案卡字段与跨局联动

### 7.1 06 提案卡字段（≤20 行）

- `[依据]` 本分册条款与工具脚本（含 identity：`save_id`/`run_id`/`synthetic`/`revision`）；引用摘要与脚本输出，不粘贴原始大 JSON。 [工具: run_audit.py]
- `[模式]` 当前模式（`finite`/`unlimited`）与来源（`logs/save-profile.json`/人工确认）；未锁定标 `UNOBSERVABLE_MANUAL_CHECK` 不出财政建议。 [工具: detect_game_mode.py]
- `[财政诊断]` `money`、月收入/支出/结余、OPEX%、维护费%（注明 `maintenance_known`/blind）、周跑道、贷款余额/月供（`dailyPayment`/`creditworthiness`，缺失标 UNOBSERVABLE）、服务预算高预算低效率项、地图格 `ownedTiles/permitsRemaining/upkeepEnabled`。 [工具: city_growth_check.py][工具: audit_city_systems.py]
- `[税费/费用]` 现有税率与 `allowedRange`/`stalenessWarning`、服务费 `sliderRange`、拟调整项、目标对象（紧缺中间品/蓝领/受租金冲击小企业等）、预计预算与效率影响、是否与 `HIGH_RENT_LOW_PROFIT_CLUSTER`/高租金/失业信号对应。 [工具: source_contract.py]
- `[补贴/票价]` 负税率/服务预算/线路票价与频次方案；是否涉及 D-T 联审（道路扩容与公交服务/票价/补贴/预算同包）；是否属 2 月冷却范围。 [论文概念: D-T 2014/2016][工具: forecast_trends.py]
- `[冷却与回滚]` 拟写入 `timeseries.interventions` 的类型/月份、基准槽与回滚槽、受影响指标（`cash`/`land_value_index`/`high_rent_pct`/`elementary_saturation_pct`）与复测时点。 [工具: forecast_trends.py]
- `[冲突仲裁]` 冲突 T 级（T0–T5 裁决依据）与受影响分册；`[风险/审批]` T0 人类审批项、`[人工接管]` 项、`UNOBSERVABLE_MANUAL_CHECK` 项与面板读数/截图留存；未批不出施工单。 [人工接管]
- `[施工/回执]` 批复后仅由主控派 `builder-ops` 持 `work-order.lock` 施工；回执 ≤15 行含 `wo_id`、`revision`、实际税率/预算/费用/票价或购格动作、现金/OPEX/服务预算变化、失败/熔断与已更新 `logs/city-log.md`/`logs/spatial-registry.json`；主控复测，不把提案目标当交付。 [工具: work_order_lock.py][人工接管]

### 7.2 跨局联动（命中触发才唤醒；只传稀疏摘要与缺口状态）

| 联动局 | 触发条件（06 侧） | 06 输出/联审要求 | 溯源 |
|---|---|---|---|
| 01 路网 | 新增/改线主干路、外环高速、立交，或提出道路扩容影响公交客流/地价 | 先交财政余量、OPEX 与公交补贴/票价/预算同包评估（D-T 概念）；01 做路网容量/交通体检/TIA，v/c 盲区标 UNOBSERVABLE 人工查道路面板；扩容后复测 `traffic` 与公交使用/服务，恶化则回滚或补运力 | [论文概念: D-T 2014/2016][工具: city_growth_check.py][人工接管] |
| 02 轨交/公交 | 票价调整、零票价/低票价、补贴、满载 >90%、冷门线缩编、新地铁/轻轨/有轨预算 | 移交票价/补贴方案与 OPEX 影响；`finite` 轨道纪律按 02 册人口/OPEX 门槛，`OPEX/收入 >85%` 不新建地铁/有轨；调票价 2 月、新轨交 3 月冷却；低票价/免票须同步加车扩站，低票价不当无限运能 | [工具: forecast_trends.py][02 分册] |
| 04 货运/港口陆侧 | 进口依赖 >50%/>75%、资源枯竭后重构货运走廊、仓储/货运铁路/货运站投资 | 06 交进口依赖风险（精确或代理状态）、财政补贴/税基影响与货运走廊预算；货运路由/重卡禁行/站场选址由 04 与 11 主导；外部运价梯度/仓储细节归 04/11，不写成精确费率阈值 | [工具: audit_city_systems.py][11/04 分册] |
| 05 用地/住房 | 高租金/地价预警、`HIGH_RENT_LOW_PROFIT_CLUSTER`、无家可归上升、拟调土地/住房相关税费或补贴 | 05 主责住房供给/小地块/地价防火墙/TIA；06 提供允许范围内税率/服务费/补贴组合与冷却提醒；不得对低利润企业加税或全城免税；政策后复测 `land_value_index`/`high_rent_pct`/无家可归 | [论文概念: LVT 2024; Tourism 2024][工具: forecast_trends.py][05 分册] |
| 07 市政生命线 | 水/电/污水/垃圾负载 80%/85%/95%、utility critical、拟调电/水/垃圾服务费或服务预算 | 07 主责容量与 T1；06 核 OPEX/服务预算与费用 `sliderRange`；utility critical 时冻结新增住宅/工业分区；T1 民生扩容不因现金红线冻结；不得削减水/电/医疗/消防/垃圾最低服务预算凑盈余 | [工具: city_growth_check.py][07 分册] |
| 08 教育/医疗/福祉 | 拟调教育/医疗/福祉预算、学校干预、办公需求与高学历不足、失业/技能错配、无家可归福利兜底 | 08 主责教育/医疗/福祉容量与覆盖；06 核 OPEX 与服务预算绩效（不替 08 判学位绿灯）；学校干预 6 月冷却（`elementary_saturation_pct`）；高学历不足先补教育链路再扩办公 | [工具: forecast_trends.py][08 分册] |
| 09 生态/污染 | 拟上高污染产业/高级工业污染治理、生态价值保护/修复补贴、污染 T1 红线 | 09 主责污染/生态/噪声缓冲；高级工业污染治理须先核垃圾处理余量（07/11）；06 只核财政成本与生态价值概念（ELVT 不作税率公式）；污染 T1 指标出 `T1_REDLINE_OVERRIDE` 立即处置 | [机制: cities2-kb Policies][论文概念: ELVT 2024][09 分册] |
| 10 设计/政策/大项目 | 地价税/空置税概念、标志性建筑、大型地标/体育场/滨水/天际线项目、政策组合跨册复核 | 先读 `aesthetic_redlines` 与 T0 审批要求，给 2 个备选方案；06 先核建造/维护费、OPEX 与片区交通容量，未批只出方案；大型项目基准槽/回滚槽与 2D 视觉复核 | [人工接管][10 分册] |
| 11 产业/资源/供应链 | 产业扩区、进口依赖、资源枯竭 <25%/<10%、中间品/蓝领精准负税、产业税基与转型预算 | 11 主责资源/生产链/供应链/布局；06 主责税率、负税补贴、预算与 OPEX；枯竭预警触发财政转型与税基多元化；禁止全城免税/对低利润企业加税；资源税率/补贴须复核盈利与就业 | [工具: audit_city_systems.py][11 分册] |
| 12 旅游/休闲 | 旅游/酒店/景点扩张、Park Adventures 门票/公园经营、旅游地价/租金外溢、旅游补贴/票价、大型旅游项目 | 12 主责旅游/酒店/景点/营收与承载；06 核预算/OPEX/补贴/服务费与冷却，不长期补贴空置设施；旅游升温伴随地价/租金/无家可归恶化时联 05/06 控地价、增住宅供给；Park Adventures 门票/员工/维护细节归 12 | [论文概念: Tourism 2024][工具: forecast_trends.py][12 分册] |
| 14 航空/水运 | 机场/港口/轮渡 CAPEX/OPEX、外部服务进口、进出口与旅游/货运对税基影响 | 14 主责选址/岸线/航道/噪声/集疏运；06 核大型项目建造/维护费、现金跑道与 OPEX 余量，T0 未批不出方案；`Import City Services` 等外部服务费用按人口规模计，不写精确外部运价/服务贸易价 | [机制: cities2-kb v1.1.5][人工接管][14 分册] |

## 8. Anti-Patterns（严禁 → 连锁后果 → 正确替代）

| 严禁 | 连锁后果 | 正确替代 |
|---|---|---|
| 未锁定 `finite`/`unlimited` 就做财政或分区放行 | finite 误用骨架先行导致 OPEX >100% 与破产；unlimited 误用冻结错失骨架窗口 | 先锁定模式画像；未知标 `UNOBSERVABLE_MANUAL_CHECK` 并请人类查选项/难度面板后再分流。 [工具: detect_game_mode.py][人工接管] |
| 现金 <100,000 或跑道 <8 周仍上地铁/地标/大学大医院 | 维护费/收入 >35%–50%、跑道 <4 周触发破产倒计时 | 冻结高 OPEX 大项目，只做 T1 水/电/垃圾/医疗扩容与低成本分期；T1 例外须写明。 [工具: city_growth_check.py] |
| `OPEX/收入 >85%` 仍买新地图格或飞地跳建 | 地图格维护费与贷款月供吞噬预算、未开发购地空转 | 只买与已建区相邻且 1–2 期内可开发地块并附时序；`OPEX/收入 >85%` 禁止购新地；先核 `upkeepCostMultiplier` 与许可。 [机制: cities2-kb Map tiles][规划纪律] |
| 把缺失维护费/企业利润/进口占比/税率快照当 0 或绿灯 | 误判预算健康与本地闭环、拒绝必要补贴或掩盖高价进口/过期税率 | 标 `UNOBSERVABLE_MANUAL_CHECK` + 面板提示（预算/服务预算、经济/企业、生产/进口、税率面板）；代理只作预警；带 `stalenessWarning` 先人工复核。 [工具: source_contract.py][人工接管] |
| 为补财政搞全城免税、对低利润企业加税，或仍按旧版自动政府补贴编预算 | 税基崩塌、企业倒闭/失业上升、高租金低利润集群扩大；预算缺口误判 | 用负税率/定向补贴紧缺中间品、进口替代与蓝领/受租金冲击小企业；高端办公/无形商品在受教育人口充足后适度征税；1.1.5 起不假设自动政府补贴。 [机制: cities2-kb Taxation/1.1.5] |
| 把 LVT/ELVT 当成游戏可直接设定的税种或对全部住房/改良普加税 | 抑制改良与供给、误解机制；忽略绿色绅士化与地价上涨挤出原住民 | 只作概念：税土地非改良、抑投机促内填；与增加住房/商业用地供给、小地块/紧凑分区、05 地价防火墙/保障房、08 福利兜底联动；政策后复测地价/租金/无家可归。 [论文概念: Walker et al. 2024][05/08 分册] |
| 把“修路”孤立评价，或公路扩容后顺势给公交减车/提价保盈亏 | D-T 式双输：小汽车更堵、公交客流与服务双降、财政支出效益恶化 | 01/02/06 把道路扩容与公交服务/票价/补贴/预算同包评估；保留/加密公交、必要时补贴兜底；低票价+高频+路权组合；扩容后复测，恶化回滚或补运力。 [论文概念: D-T 2014/2016] |
| 为凑盈余拉满服务费或削减水/电/医疗/消防/垃圾最低预算 | 居民福祉/健康下降、公司效率下降、T1 风险上升，长期税基受损 | 先精简/合并低效重复设施与空置高 OPEX 资产，按服务预算绩效与 `sliderRange`/`allowedRange` 适度调整；T1 生命线预算不击穿。 [机制: cities2-kb services][工具: source_contract.py] |
| 冷却期内因短期波动反复调税/改票价/撤线或加税减税震荡 | 政策震荡、预测失真、不可逆回滚、企业/居民预期受损 | 把干预写入 `timeseries.interventions`，冷却期标 `IN_COOLDOWN`/`rollback_blocked=true` 不反向微调；仅 T1 红线允许 `T1_REDLINE_OVERRIDE` 立即处置。 [工具: forecast_trends.py] |
| 用无限金钱放任高租金、失业、进口依赖与公交满载 | 微观失衡累积成绅士化、技能错配、站台爆满与税基空心化 | unlimited 仍保留微观告警：精准负税/补贴 + 住房/商业用地供给 + 低票价/免票且满载 >90% 先加车；不放弃服务预算绩效。 [工具: audit_city_systems.py][工具: city_growth_check.py] |
| 长期补贴空置/低效设施、全行业无差别补贴或只靠单一资源税基 | 财政失血、低效产能锁定、资源枯竭后税基与就业崩塌 | 补贴限紧缺中间品/进口替代/受冲击小企业与蓝领，每期复核盈利与就业；财政投交通/供应链/教育等共享条件；资源预警时转向加工/接续产业/办公服务并多元税基。 [论文概念: 产业集聚 2008; 资源城市 2025][11 分册] |
| 把单期需求高或单一总指标当政策效果证明、按 0 伪造未观测值 | 假绿灯、错误放行或错误加税，实际企业/居民行为已恶化 | 结合 `budget`、就业、企业面板、地价/租金时序与盲区清单判断；代理/估计值注明“估计/待人工核验”；不编造企业利润/租金/税率精确值。 [机制: cities2-kb][工具: source_contract.py][人工接管] |

## 9. 冷启动 0–5000 人（财政/就业）

> 0–5000 人是以观察带做分阶段复核、不是脚本硬阈值；硬门槛仍是 bootstrap 单次 ≤1200（0 人口白纸）、TIA 单次 ≤2 完整街坊且新增人口 10%–15%、以及水/电/垃圾负载与 OPEX 阈值（05/07 主责）。1.1.5 起政府补贴移除、里程碑现金奖励下调，冷启动预算更紧，优先低成本分期、不借新债赌增长。 [工具: audit_city_systems.py][机制: cities2-kb v1.1.5]

| 阶段 | 财政动作 | 就业/税基动作 | 联动 08/05 服务分诊 |
|---|---|---|---|
| P0 0 人口白纸 | 锁模式；以现金 ≥100,000、跑道 ≥8 周为扩张前提（不足先守低成本与 T1 底线）；不买新地图格/只留首 9 格免维护优势；不建高 OPEX 大项目；服务预算保持基本覆盖 | 首块低密住宅 bootstrap 单次 ≤1 完整街坊；沿已通水电道路预留小规模本地特产原料→加工点（11），不宣称进口闭环达标；不急于贷款 | 0 人口且无需求点覆盖体检为 `BOOTSTRAP/NOT_APPLICABLE`（不得伪造 100%）；预留小学/诊所/小游园/公交站用地 |
| P1 首批入住至约 1200 人 | 首块入住后重跑预算/OPEX/维护费；维护费未知先查『预算/服务预算』面板；跑道 <8 周或现金 <红线冻结高维护费项目 | RCI 单项 ≥60 且 `cash_ok`、无 utility critical 才小批量分区；低利润/蓝领按税率规则低税或负税扶持小企业；职住就近+技能匹配（05） | 需求点出现后重检覆盖，缺小学/诊所/小游园/公交站先补齐；Health 负分先治污染/给排水/医疗（08） |
| P2 约 1200–5000 人 | `OPEX/收入 <85%`（>70% 即观察）；维护费/收入 ≤35%；现金 <红线或跑道 <8 周冻结高维护费项目、不得新增贷款；不买无时序地块 | 扩加工/商业/办公就业但办公须匹配受教育人口（08/11）；本地供应/进口依赖按 11 工具口径与精确/代理状态（代理只作预警）；失业 ≥10% 或技能错配介入；不依赖单一税基 | 每新增 1 住宅片区同步小学/诊所/小游园/公交站各 ≥1（08/05）；学校干预 6 月冷却；Health vs Well-being 分诊先治健康红线 |

- **人机手操接力（不对人类提脚本名）**：触发暂停 = 模式未知、关键字段 `UNOBSERVABLE_MANUAL_CHECK`、桥接离线、T0 人类审批（拆改/主干路立交/滨水/水坝海岸/地形平整/新片区总规）或 CS2MCP 不支持的复杂操作；人类只需自然语言说明目标或报读面板数值/截图，不需输入脚本名或技术参数；人类财政/就业侧核对面板：①选项/难度确认 `finite/unlimited`；②预算/服务预算维护费分项；③税率/服务费面板当前值与可调范围；④贷款面板；⑤企业与生产/进口统计。回传格式：“面板名 + 读数/截图 + 游戏内日期 + 是否改动存档”，主控按 `save_id/run_id/synthetic/revision` 绑定，旧 revision 读数不复用；人工补数后只清对应 UNOBSERVABLE 并重跑体检，若仍有未清盲区或 T0 未批保持 `build_allowed=false`；每次只推进一个可逆小步并复测现金/OPEX/失业/覆盖 KPI。 [工具: run_audit.py][人工接管]

## 10. 来源与待独立复核

- **来源与阅读状态**：本册依据 `AGENTS.md` §7、`docs/manual/INDEX.md`、`docs/standards/COLLATION_RULES.md`、`docs/standards/CS2_CONVERSION_MAP.md`、`docs/standards/TAXONOMY_REVIEW.md`、`docs/research/cs2-simulation-inventory.md`、`docs/capability-truth-matrix.md`；论文阅读笔记为 `docs/papers/reading-notes/06-industry-tourism-economy.md`（选题 08/20/27/51/56，笔记记录 121/121 页覆盖）、`docs/papers/reading-notes/05-landuse-housing-commuting.md`（用地/地价/住房接口）、`docs/papers/reading-notes/04-transit-active-tod.md`（#10/#35 D-T 与公交补贴，186/186 页覆盖）；标准阅读笔记 `docs/standards/reading-notes/05-landuse-housing-tia.md`。本册不直接引用 GB 国标税率条文。
- **机制/工具依据**：`scripts/source_contract.py`、`scripts/detect_game_mode.py`、`scripts/city_growth_check.py`、`scripts/audit_city_systems.py`、`scripts/forecast_trends.py`、`scripts/run_audit.py`、`scripts/validate_snapshot_schema.py`、`scripts/work_order_lock.py`、`scripts/render_dashboard.py`；所有阈值、阻断码与字段名以当前脚本为准，不一致立即回写本册并重跑回归。
- **台账与转换卡**：`READING_LEDGER.json` 论文 #27/#51/#56/#20 与 D-T #10/#35 等 `full_read=complete`；转换卡已登记于 `docs/standards/CS2_CONVERSION_MAP.md` §3.3/§6（LVT/ELVT、旅游—住房—土地、产业集聚、资源型城市、D-T/补贴概念），不移植模型系数/税率/回归数值。
- **待独立 `redteam-auditor` 五维复核要点**：
  1. **溯源防幻觉**：核对每条机制/阈值与 `cities2-kb`、`cs2-simulation-inventory.md`、阅读笔记一致；确认未把旧 Wiki 快照数值（政府补贴、服务费弹性、贷款利息/上限、City Hall/Central Bank 百分比、地图格 5%→25%）写成当前硬规则；确认 LVT/ELVT/旅游/D-T/集聚/资源城市仅作概念且数值已列入 §6。
  2. **引擎/MCP 能力边界**：核对字段名（`cs2_budget`、`cs2_get_taxes`、`cs2_get_fees`、`cs2_get_loan`、`cs2_tiles_info`、`cs2_service_budgets`、`cs2_demand`、`cs2_labor`、`cs2_production`）与盲区分类；确认无 CS2 原生 LVT/ELVT/空置税/短租税/分离税率/自动政府补贴被写成游戏机制；确认盲区全部 `UNOBSERVABLE_MANUAL_CHECK`、无按 0 报正常。
  3. **跨分册冲突压测**：检查本册与 05（住房/租金/无家可归/地价防火墙/TIA）、11（供应链/资源/枯竭）、12（旅游/酒店/Park Adventures/承载）、02（轨道财政/票价）、07（市政容量/服务费）、08（教育/医疗/福祉 OPEX）、01/04/09/10/14 的边界是否一致；确认高租金两套阈值（≥40%/利润≤0 集群 vs ≥35%/投诉≥5）未混改、D-T 未越界写成 02 服务硬阈值。
  4. **Doc-Code Parity**：逐项比对 `city_growth_check.py`（reserve=100000、cash_ok、OPEX 70/85/100、维护费 35/50、RCI ≥60、utility 80/85/95、高租金 ≥35% 或投诉 ≥5、失业 ≥10%）、`audit_city_systems.py`（OPEX >85/>100、维护费 >35、进口 >50/>75、高租金集群 ≥40%/利润≤0/同片区 ≥3 家/前 4 片区）、`forecast_trends.py`（DEFAULT_TH: land_value_index>150、high_rent_pct>35、cash<0 等；冷却 2/3/6 月与 `IN_COOLDOWN`/`T1_REDLINE_OVERRIDE`）以及 `source_contract.py` 盲区 id/字段名，任何漂移须回写手册并重测。
  5. **轻量模型可执行性**：验证 20 行提案卡字段、§3.4 复核顺序、§7.2 联动表、§8 Anti-Patterns、§9 冷启动表在只读摘要下可执行且无歧义；确认日常无需通读 `docs/standards/`/`docs/papers/` 原文即可依据静态分册与 `cities2-kb` 单次精准查询工作。
- **复核状态**：本册当前为 **DRAFT / PENDING_REAUDIT**；本次仅重写 `docs/manual/06-economy-and-fiscal.md`，未改动其他文件、脚本、台账、配置或 git。待独立 `redteam-auditor` 五维复核 P0 清零并按项目流程完成同步与回归后，才可由主控变更审核状态；复核前不得将本册规则用于实战放行。
