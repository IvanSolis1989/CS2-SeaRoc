# 05 用地、住房与增长时序（landuse-housing-agent）

> 审核状态：**DRAFT / PENDING_REAUDIT**（CS2 适配精炼版；全本阅读笔记与转换卡已衔接，待独立 `redteam-auditor` 五维复核，P0 清零前不得变更审核状态）。
> 目标：以 CS2 真实模拟的区划、需求、地价/租金、住房阶梯、生活圈设施覆盖、TIA 与增长时序为核心，服务职住平衡、可负担小地块、防无家可归与分期平滑人口。
> 前置：先锁定 `finite`/`unlimited` 经济模式并绑定 `save_id`/`run_id`/`synthetic`/`revision`；模式画像按 `save_id`+`synthetic` 跨 revision 复用，current 审计/地图/时序/决策必须同 revision，旧 revision 产物失效。 [工具: detect_game_mode.py][工具: run_audit.py]
> 空间尺：1 格 = 8 m；1 格² = 64 m²；1 hm² = 156.25 格²；半径格数 = 米 ÷ 8；最大可生长地块 6×6 格。
> 定性标签：`[机制: cities2-kb]` 游戏真实机制；`[工具:T4]` 脚本/项目常量，不得冒充国标；`[空间换算]` 单位换算；`[国标概念]`/`[论文概念]`/`[案例报告/概念参考]` 仅核心思想或转换后概念；`[人工接管]` 人类市长或面板确认。
> 标准原文入口：`docs/standards/sources.json`（完整原文清单与 SHA-256）；本地完整原文见 `docs/standards/README.md`；转换卡见 `docs/standards/CS2_CONVERSION_MAP.md`；全本阅读笔记见 `docs/standards/reading-notes/05-landuse-housing-tia.md`、`docs/papers/reading-notes/05-landuse-housing-commuting.md`。

## 0. 核心思想与概念框架

### 0.1 用地—交通—地价—住房—公共服务反馈环（LUTI 概念参考）

- LUTI 只作**概念框架**，不是 CS2 内置模型：土地利用/分区 → 活动区位与出行 → 交通可达性与拥堵 → 地价/租金与住房、企业负担 → 需求与公共服务压力 → 反馈到下一期分区与配套。 [论文概念: Acheampong & Silva 2015 DOI 10.5198/jtlu.2015.806]
- CS2 不运行四步法、O-D 矩阵或 LUTI 方程；项目以“概念审计闭环”落地：新增住宅/就业前查 `audit_city_systems.py`、`audit_road_hierarchy.py`、`check_service_coverage.py` 摘要与人工面板 → 施工/入住后复测 `traffic`、`landValue` 地价层、`demand`、服务覆盖 → 观察地价/租金/拥堵反馈 → 调整下一期分区或配套；保留基准槽用于回滚。 [工具: run_audit.py][机制: cities2-kb]
- 长期预测不确定性大，故必须分期开发、滚动体检、保留基准槽与回滚路径，不因单期预测替代建成后实测。 [论文概念: Acheampong & Silva 2015]
- 可达性覆盖口径警示：`check_service_coverage.py` 的直线服务半径属于地点聚合可达性，可能跨过高速、铁路、水体等不可步行屏障；覆盖成图必须叠加真实步行路径/屏障人工截图或 2D 复核。 [工具: check_service_coverage.py][人工接管]

### 0.2 职住平衡、就业优先与零售互补

- 职住平衡是**就近岗位可达 + 可负担性 + 技能/收入匹配**的组合概念，不是单一岗位/人口数量比；市场高房价与租金压力会把低收入家庭挤到远郊并拉长通勤，可负担住房与公共住房靠近就业片区是正向概念。 [论文概念: Zhao, Lü & de Roo 2011 DOI 10.1016/j.jtrangeo.2009.09.008]
- 新增就业要与本地劳动力教育/技能结构匹配，不能只数总岗位；CS2 用 `labor`（jobs 总量/空闲/按教育、失业率）与 `demand`（住宅按收入与就业）做定性匹配检查，不把论文回归系数或比例写成脚本阈值。 [机制: cities2-kb][工具: source_contract.py]
- 就业可达性优先用于削减通勤车行压力；零售—住宅混合**互补不替代**，同时服务购物与非工作出行，不能因“就业优先”砍掉社区商业。CS2 无 VMT/VHT 字段，只能用 `traffic` 的 `flowPercent`/`bottlenecks`/`volume` 与道路面板作通勤压力代理。 [论文概念: Cervero & Duncan 2006 DOI 10.1080/01944360608976767][机制: cities2-kb]
- 商业需求按客流与消费平衡决定（2026 补丁）；空置偏高时先查就业、收入、公交可达性与消费客流，不脱离需求盲目扩大商业分区。 [机制: cities2-kb 2026 补丁]

### 0.3 TOD 反置换、可负担住房与小地块

- TOD 概念圈层：轨道站约 0.5 mile ≈ 800 m ≈ 100 格（与项目 `metro=800 m` 口径一致），仅作混合开发与设施优先级参考，不把“圈内必须高密”写成规则。 [空间换算][工具:T4: check_service_coverage.py]
- 轨道/道路/绿色投资提升可达性，也抬升地价与商业/住宅租金，可能挤出原住民、蓝领与小企业；TOD 应混合可负担小地块住房与本地服务小商业，对受租金或客流冲击的小商业用 06 的精准税补工具缓释，不在 TOD 内只做高价商业置换。 [案例报告/概念参考: Pacoima TOD 商业反置换报告 2021 DOI 10.17610/T60K66][机制: cities2-kb]
- 小地块供给：优先以单户占地约 2×2 格（16×16 m）或 2×3 格（16×24 m）的低/中密度住宅作为长期供给与建筑升级底线，避免连片 6×6 格大地块推高地价并排挤低收入家庭；该尺寸为项目规划参考而非国标或脚本硬阈值，实际占比需人工/2D 复核。 [机制: cities2-kb Economy 2.0][空间换算][人工接管]
- TOD 内小商业的顾客停车/装卸与步行、绿化、过街环境应平衡保留，不能把“一律取消路侧停车”当作 TOD 必选项；租户保护、租金管制、社区土地信托等法制工具无 CS2 字段，标 `excluded_non_cs2`，不入规则。 [案例报告/概念参考: Pacoima 2021]

### 0.4 住房阶梯与无家可归

- 住房阶梯：福利/收容兜底 → 低收入小户型（小地块低/中密）→ 中密度公寓 → 改善型住宅；游戏按分区密度、建筑等级与可负担供给方向落实，具体比例以人口阶段与人工/2D 复核为准，不设脚本外精确配比。 [机制: cities2-kb v1.7][人工接管]
- 无家可归成因链路：失业 + 高租金 + 低福祉 + 灾害/破产连锁；流浪者占用公园与公共空间会降低吸引力与地价。快照 `cs2_labor` 可读 `homelessCitizens`/`homelessnessRate`，缺失时标 `UNOBSERVABLE_MANUAL_CHECK`。 [机制: cities2-kb][工具: source_contract.py]
- 处置顺序：① 增加可负担小地块与本地就业；② 启用福利/收容设施精准兜底（每阶段按人口预留用地，规划参考）；③ 清理被占公园并恢复设施；④ 禁止用拆除公园来“解决”无家可归。 [机制: cities2-kb][人工接管]

### 0.5 紧凑连片与增长时序

- 新区优先在建成区边缘连片紧凑发展，避免孤立卫星城、孤立大型购物或园区组团等碎片化飞地扩张；建成区规模扩大必须同步高质量公交（线路、频次、运力、接驳）与足够道路/路网供给，不能只靠提高人口密度。 [论文概念: Song et al. 2017 DOI 10.3390/su9071150]
- 新区与高密住宅走 System 2 慢深思并须人类市长 T0 审批；TIA 通过不等于自动获施工权，T1 安全/生命线红线与 T0 审批始终优先。 [工具: audit_city_systems.py][人工接管]

## 1. CS2 实际机制与字段

| 领域 | CS2 实际机制/字段（快照/工具） | 适用边界与盲区 |
|---|---|---|
| 区划 zoning | `cs2_zoning`：`scope`、`zonableCells`、`zonedCells`、`byZone{<zone>:{cells,occupied,empty}}`；可读住宅低/中/高密、商业、工业、办公、混合等分区格数与占用率；`zoning` 需求与 `demand` 相互校验。 [机制: cities2-kb][工具: source_contract.py] | 只有分格统计，无地块/用途多边形；`zoning_landuse_polygons` 为盲区，小地块几何、用地结构占比只能由摘要+人工面板/2D 图复核并标 `UNOBSERVABLE_MANUAL_CHECK`。 |
| 需求 demand | `cs2_demand`：`residential{householdDemand,buildingDemand{low/medium/high},factors}`、`commercial`、`industrial`、`office`、`storage`；住宅需求按收入与就业计算，商业按客流/消费平衡；2026 补丁后“堆住宅=涨需求”经验作废。 [机制: cities2-kb 2026 补丁][工具: source_contract.py] | 需求为信号不是施工许可；`demand` 缺失/异常时先补采，不得按 0 或绿灯处理；分区规模仍受 TIA、设施、市政与审批约束。 |
| 地价与租金 | `cs2_gridmap(layer=landValue)` 返回 `layer/textureSize/worldMin/worldMax/cellSize/unit/values[]` 数值栅格；地价随地块价值、建筑等级、住房档次、服务与可达性上升，并沿可达道路向外渗透推高蓝领/工业/小企业租金。 [机制: cities2-kb Economy 2.0][工具: source_contract.py] | 地价网格只有数值、无来源标注，梯度需人工标定与地价信息视图复核；`land_value_index`（>150 前馈）、`high_rent_pct`（>35% 前馈）来自时序指标；企业逐户租金/利润为盲区 `company_rent_profit_complaints`。 [工具:T4: forecast_trends.py] |
| 住房与劳动力 | `cs2_labor`：`employed`、`unemploymentRate`、`homelessCitizens`、`homelessnessRate`、`jobs{total,free,totalByEducation,freeByEducation}`、`ageStructure{...}`；`buildings`/`cs2_buildings_near` 可看建筑等级与类型，住房阶梯与高密/中密/低密分区对应。 [机制: cities2-kb][工具: source_contract.py] | 建筑逐户入住率、户数、容量、逐户租金/利润为盲区 `building_occupancy_households`，标 `UNOBSERVABLE_MANUAL_CHECK`；租金负担与投诉面板走 06/人工核验。 |
| 建筑升级与残余现金流 | 建筑升级依赖住户剩余现金流；高租金、高税负、灾后维修支出会锁死建筑在 1–2 级；控租导向、合理税率与灾后修复预算共同保障升级链路。 [机制: cities2-kb v1.7] | 无逐栋升级概率/现金流直读字段，靠摘要趋势与面板观察；不能凭“已划高密”假定自动升级为高等级建筑。 |
| 公共服务与生活圈 | `services` 覆盖 + `check_service_coverage.py` 的 `RULES_M` 半径硬检查；覆盖状态：`coverage_pct ≥90%` 为 ok、`≥70%` 为 warn、`<70%` 为 critical；critical/missing_service 使 `health_ok=false` 阻断 build；`shared` 默认必需项含幼儿园、小学、初中、诊所、医院、小游园、社区公园、居住区公园、公交站、地铁等。 [工具:T4: check_service_coverage.py] | 盲区按 200 m 网格聚合并按 8 m 对齐补点；直线半径跨高速/铁路/水体等屏障不得算同一覆盖；屏障两侧须人工截图/2D 复核；人口 0–5000 且确无需求点才是 `BOOTSTRAP/NOT_APPLICABLE`（不得伪造 100% 覆盖）。 |
| 选址与地形工具 | `find_buildable_zone.py` 输出 `terrain_grades`、`candidates`、`terrace_candidates`；逐格坡度 ≤6% 核心平地、6%–12% 仅低密顺坡台地（`density_cap=low_density_only`、最短边 ≥12 格=96 m）、>12% 生态禁建；剔除水深 >0.05 m 水域、污染栅格 >0.05、`reserved_corridors`/`exclude_rects`、污染缓冲（风向未知按 max(基础缓冲,1000 m=125 格) 保守）。 [工具:T4: find_buildable_zone.py] | 缺 `grid.elevation` 直接报错不得按 0 放行；不得按候选地平均坡度放行；默认 `top_k=5` 候选边界/质心供提案卡；地形平整/水坝/海岸 `[人工接管]` 且改造后递增 revision 全量重扫。 |
| TIA 施工前判定 | `audit_city_systems.py` 的 `tia_admission`：输入 `tia.blocks`、`tia.population`、`tia.population_increment`、`tia.v_c`、`tia.v_c_confirmed`；输出 `applicable/build_allowed/admitted/blocked/admission/status/bootstrap/violations/warnings` 等；仅 `admission=ALLOW` 且 `status=APPROVED`、violations 为空可提审批。 [工具:T4: audit_city_systems.py] | 硬门禁适用于高密住宅、地标/枢纽/商业加密及触发国标启动阈值的项目；低密单街坊也不得跳过地形/服务/污染噪声红线；TIA 常量非国标条文，v/c 盲区须人工面板确认，未确认即 DENY。 |
| 时序预测与冷却 | `forecast_trends.py` 默认阈值：`elementary_saturation_pct>100`、`power_reserve_pct<20`、`water_reserve_pct<20`、`garbage_load_pct>95`、`land_value_index>150`、`high_rent_pct>35` 触发前馈；`cash` 破零为 T1 红线（行文写为 cash<0）；冷却 `tax_fare=2`、`transit_grade=3`、`school=6` 月，期内受影响指标标 `IN_COOLDOWN`、`rollback_blocked=true`，T1 红线以 `T1_REDLINE_OVERRIDE` 立即处置。 [工具:T4: forecast_trends.py] | 冷却按月计是项目防震荡 T4，不是国标评价年限；时序指标缺失不得按 0 判正常；经济模式画像按 save_id+synthetic 跨 revision 持久，但 current 审计/时序必须同 revision。 |
| 增长体检与居住风险 | `city_growth_check.py`：`rent_burden ≥35%` 或高租金投诉 `≥5` 判高租金风险（建议增加中小户型/小地块供给、避免过早大片高密豪宅）；水/电等公用负载 ≥80% 扩容线、≥85% 高风险、≥95% 临界（临界时解决前不新增住宅/工业分区）；`audit_city_systems.py` 以 `residential_added` 计算搬家潮阈值并给建议。 [工具:T4: city_growth_check.py][工具:T4: audit_city_systems.py] | 高租金投诉与租金负担两套输入口径并存，不得混改成同一阈值；`city_growth_check` 的 utility 负载为数据输入，缺失不得报 0 正常；搬家潮告警仅事后监测，不是 TIA 准入绿灯。 |
| 证据门禁与 identity | 仅 `run_audit.py --profile full` 且 19 个 `FULL_REQUIRED_BLOCKS` 齐全、列表计数一致可输出施工放行语义 `build_allowed`；缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE`；任一专项 `health_ok=false` 阻断 build；独立 CLI 必须显式传 `--save-id/--run-id/--synthetic/--revision`。 [工具: validate_snapshot_schema.py][工具: run_audit.py] | `service_coverage` 人口缺失或 >5000 且无需求点判 `DATA_MISSING`、`ok=false`、`health_ok=false` 阻断，不得套 BOOTSTRAP；`allow-legacy` 仅诊断，不作正式审计/施工依据；economy_mode/unlock_all 不在 `/state`，须人工确认画像。 |

- 地价防火墙概念（Land Value Firebreak）：在高端住宅/商业与工业/蓝领居住之间布置绿化带/水系/高速/铁路/商办组合缓冲并**断开连续支路直连**，防火墙内不设小学/诊所/高吸引力社区公园；既有项目规划参考约 ≥100 m（12.5 格），非国标非脚本硬常量，须由 `cs2_gridmap` 地价层/地价视图与 2D 图人工复测，仅画绿带而支路仍连通不算防火墙。 [机制: cities2-kb][人工接管]
- 用地大类概念映射（GB 50137-2011 表 3.3.2 思想，仅概念参考）：R 居住→residential 低/中/高密与混合；B 商业服务业→commercial；M/W 工业仓储→industrial/仓储概念并按干扰污染分级隔离；A 公共管理与公共服务→`services` 独立服务建筑（中小学、医疗、社会福利、公园等归属 08 公共设施而非“居住配套”）；G 绿地→parks/landscaping；S 交通设施→`roads`/`transit`；U 市政→`services` 公用设施。不建立用地编码字段，不把结构百分比当游戏硬阈值。 [国标概念: GB 50137-2011 表 3.3.2/3.3.2][参考概念]
- 留白与混合（自然资发〔2023〕234号概念）：城镇住宅按层数/配套分档支撑低/中/高密梯度；社区服务设施不含中小学/幼儿园；工业仓储二类不可布局于居住和公共设施集中区、三类需防护隔离；混合利用与地上地下复合对应 CS2 混合分区与 Z 轴分层；留白用地对应 `spatial-registry.json` 的 `reserved_corridors` 与 10 分册留白，不误划高密或停车场，不设比例硬指标。 [国标概念: 自然资发〔2023〕234号 表2.1/1.5.6/2.4.2][参考概念]

### 1.1 数据分层速查（直接可观测 / 脚本派生 / 盲区）

| 层级 | 本册涉及项 | 使用规则 |
|---|---|---|
| 直接可观测（source_direct） | `cs2_zoning` 格数/占用；`cs2_demand` 分项需求；`cs2_gridmap(layer=landValue)` 数值栅格与污染/噪声栅格；`cs2_labor` 就业、失业、无家可归、年龄结构；`cs2_traffic` 的 `flowPercent`/volume/bottlenecks；`services` 覆盖输入 | 可直接引用字段名与数值，但必须同时说明口径边界（如 `flowPercent` 不是 v/c、地价栅格无来源标注、分区只有格数无多边形），不得跨字段脑补。 |
| 脚本派生（indirect） | `check_service_coverage.py` 覆盖率/盲区网格/`health_ok`；`audit_city_systems.py` 的 `tia_admission`/学校饱和度/电力水垃圾负载；`city_growth_check.py` 高租金与公用负载分级；`forecast_trends.py` 前馈击穿与冷却；`find_buildable_zone.py` `terrain_grades`/候选 | 必须引用脚本输出及同次身份（`save_id`/`run_id`/`synthetic`/`revision`）；派生指标缺失或不可判定时标盲区，不按 0 或默认绿灯。 |
| 盲区（blind） | v/c、排队米数与延误、车道数与限速、风向/污染源类型位置、分区多边形/单户地块几何、逐户入住率/户数/容量/租金/利润、企业租金/利润/投诉、地价来源标注、经济模式/全解锁、曲线道路几何 `ENDPOINTS_ONLY` | 统一输出 `status:"UNOBSERVABLE_MANUAL_CHECK"` + `manual_check_hint`；由人类查看对应游戏面板或 2D/截图确认并留证；在确认前 TIA 相关缺项一律 DENY。 |
| 不可作精确计算的现场量 | 平均通勤分钟、VMT/VHT、置换人数、居民个体步行路径、单企业承受租金阈值 | 仅以交通压力代理（`traffic`）、覆盖/屏障人工复核、租金/投诉/无家可归信号与提案卡定性检查项表达，不伪造数值或模型输出。 |

## 2. 标准/论文转换后的规则表

| 来源（条款/章节） | 核心思想/概念 | CS2 机制/字段 | 换算/落地动作 | 定性 |
|---|---|---|---|---|
| GB 50137-2011 3.1/3.3.2/表3.3.2/4.4.1 | 8 大类按主要性质不重不漏；A 公益性必须保障、B 营利性；居住按密度分档；工业仓储按干扰污染分级；总量控制与紧凑发展 | `zoning`、`buildings`、`services`、`gridmaps` 污染层 | 仅作大类→分区/服务建筑/污染缓冲概念映射；A/B 区分用于 05↔08 设施用地归属；用地结构百分比与人均 m²/人只作参考，不设伪硬阈值 | 参考概念+机制 |
| GB 50180-2018 2.0.2–2.0.5/表3.0.4 | 十五/十/五分钟生活圈与居住街坊以步行距离、支路/边界围合定圈，按圈层配设施；公共绿地“分级配置” | `check_service_coverage.py` 半径覆盖、`services`、`city_overview` 人口、`zoning` | m÷8=格：15 分钟 800–1000 m=100–125 格；10 分钟 500 m=62.5 格；5 分钟 300 m=37.5 格；街坊以支路/边界围合完整地块计，与工具“≤2 完整街坊”衔接；不列人口/套数规模数值 | 空间换算+参考概念 |
| GB 50180-2018 3.0.5/5.0.1/5.0.3 概念 | 新建居住区统筹规划、同步建设、同期投用；旧区改建按设施承载能力确定人口与住宅容量，不匹配时先增补设施或控制住宅增量；配套与人口/住宅规模匹配 | `services`、`buildings`（OPEX 由 06 预算）、`check_service_coverage.py`、`forecast_trends.py` 学校 6 月冷却 | 转成“先预留/补齐设施再扩住宅”的分期规则；旧区拆改先 T0 审批并核设施承载；不把千人指标 m²/千人换算为伪建筑数量 | 参考概念+机制 |
| GB 50180-2018 附录C/表4.0.4/4.0.5（4.0.4/4.0.5 已有页面图人工核对） | 附录C 各级设施服务半径（原文“不宜大于”）：教育、医疗、文化、体育、商业、公交等；表4.0.4 各级公共绿地集中设置与最小规模；4.0.5 旧区不足可多点分布 | `check_service_coverage.py RULES_M`（`kindergarten`/`primary_school`/`middle_school`/`clinic`/`hospital`/`small_park`/`community_park`/`district_park`/`bus_stop`/`bus_stop_500`/`metro` 等） | 教育/医疗/公交半径 m→格：幼儿园 300→37.5、小学 500→62.5、初中与社区医院 1000→125、诊所 300→37.5、公交站 300/500→37.5/62.5、地铁 800→100 格；公园覆盖半径小游园 300/社区公园 500/居住区公园 1000→37.5/62.5/125 格为工具 T4 对齐生活圈（非附录C明文）；面积最小规模 5.0/1.0/0.4 hm²=781.25/156.25/62.5 格²（约 28×28/12.5×12.5/8×8 格）须人工/2D 核面积且不被住宅/商业/停车挤占；人均 m²/人、宽度、体育场地比例、旧区比例下限、日照阴影及立体绿化折算不作规则 | 空间换算+工具 T4（面积阈值另标国标原文已有核验） |
| GB 50180-2018 4.0.2/4.0.3/4.0.7/6.0.2/6.0.3/7.0 概念 | 街坊密度/限高/开敞度梯度；小街区密路网、慢行连续与生活性街道；安全宜居、应急避难、公共空间与风貌、噪声/异味设施远离住宅 | `zoning` 低/中/高密、`roads` 道路类型/人行道自行车道/限速、`services` 公园、`gridmaps` 污染噪声；01/03/10 分册 | 只吸收“低密→高密梯度、支路围合完整街坊、住区慢行优先、禁货运穿行、地形安全选址”概念；容积率/建筑密度/绿地率/限高/日照/红线宽度/慢行精确宽度均无 CS2 字段，排除出规则 | 参考概念 |
| GB/T 51328-2018 4.0.1/4.0.3/4.0.4/5.1.5/9.x/11.2.1/11.3.3/13.3.3/13.3.6 概念 | 交通与用地协同引导职住匹配；TOD 沿公交走廊/枢纽高强度并加密道路公交慢行；更新按交通承载力；货运走廊不穿中心区与居住区、集散点不设居住用地；停车以建筑配建为主、公共为辅、路内仅临时 | `zoning`、`roads`/`traffic`/`transit_stops`/`transit_lines`、`roads` 货车禁行与路内停车、`check_service_coverage.py`、04/09 工具缓冲 | 站点圈层 TOD 400–800 m=50–100 格、公交 500 m=62.5 格、轨道 800 m=100 格作覆盖与混合开发参考；货运隔离按 04/09 工具 `POLLUTION_BUFFER`/`NOISE_BUFFER` m÷8=格；不设出行分担率、通勤分钟、车速、人均 m²、路网密度、红线宽度硬阈值 | 概念+空间换算 |
| CJJ/T 141-2010 1.0.4/2.0.2/4.0.2/5.0.3/6.1.2/6.2.2/8.0.x/9.0.3 概念 | TIA 将项目新生成交通与背景交通叠加，评价对周边交通系统运行指标的显著影响；显著影响须提改善措施，改善后指标低于显著门槛、公交余量足、停车内部平衡、慢行/公交设施满足才可接受，否则调整选址或方案；项目分类 T01–T11；评价范围按道路围合、年限按正常使用初年与分期初年 | `tia_admission`、`traffic`（`flowPercent`/`bottlenecks`/`vehicles`）、`zoning`/`buildings` 增量、`transit_stops`/`transit_lines` | 启动阈值/中类小类/报告模板/出行率表/延误秒数表/公交剩余容量公式/入住率推算均只作概念或排除；项目类别仅映射住宅 T01、商业 T02、服务 T03、办公 T04、学校 T07、医疗 T06、工业 T09、混合 T10 作背景说明；评价年限转为分期复测概念（游戏月冷却另为 T4）；附录B 0.85 是信号交叉口 D/E 分界与 S>0.85 必算延误触发点，不是自动绿灯；CS2 施工前准入采用工具 T4 三条件 | 工具 T4+概念+人工盲区 |
| CJJ/T 141-2010 8.0.3–8.0.7/9.0.1–9.0.5 概念 | 公交剩余载客容量不足、停车需求超项目内部配建能力、慢行/公交设施需改扩建均构成显著影响；改善措施涵盖出入口组织、公交、慢行、停车、信号/渠化等 | `transit_stops`/`transit_lines`（线路/站点/使用率，无载客率直读）、`buildings` 停车场、`roads` 路内停车/道路类型、`traffic` 寻泊 | 转成“先配公交/慢行/停车设施再划高密住宅”“不得把停车需求推给周边道路”的定性规则；TIA 受限时先加公交班次/线路、改出入口、补慢行与停车布局，再复测；无容量字段不伪造公式数值 | 参考概念+工具 T4 |
| TD/T 1065-2021 5.4/6.1/6.2/8.2/附录A/B | 中心城区视线廊道、高度分区、天际线、开放空间与一般/重点控制区定性导控；高密/超高层住宅谨慎处理外部空间形态与公共空间；地标/大型公建选址先做形态、风貌、视廊、公共空间、交通接驳审查；山前/滨水低冲击不削山填湖 | 10 分册形态与留白、`buildings`/`zoning` 高密与混合、`roads` 慢行、`services` 公园、`terrain`、`spatial-registry.json`、T0 审批 | 高密住宅提案卡增加“外部空间形态与公共空间/慢行接驳”定性检查并与 10 联审；全篇无定量阈值，不从中推导格数、限高、退界数值；历史/老城只做保护更新不拆建成区，拆改走 T0 | 概念参考 |
| 自然资发〔2023〕234号 表2.1/1.5.6/2.4.2 | 统一分类按主要功能不重不漏；居住含城镇住宅与社区服务设施（不含中小学/幼儿园）；工业仓储按干扰污染分一二三类，二类不布局居住与公共设施集中区、三类需防护隔离；混合利用/地上地下复合；留白用地暂不开发 | `zoning` 低/中/高密梯度、`services` 教育医疗福利、`gridmaps` 污染、`spatial-registry.json` `reserved_corridors`、10 分册留白 | 只作分类归属与缓冲概念核对（学校/幼儿园归公共设施而非社区服务；留白不误划）；不建 24/113/140 类编码字段；工业/仓储缓冲距离仍用 04/07/09 工具 `POLLUTION_BUFFER` 口径；地下 UG 码/管廊/人防不写入游戏规则 | 参考概念+机制 |
| 论文 #24 Zhao et al. 2011（JTG 19(1):59–69；DOI 10.1016/j.jtrangeo.2009.09.008；数据 2001） | 同街道办职住邻近与更短通勤相关；制度性/可负担住房靠近岗位有益；市场化高房价挤出低收入导致长通勤；岗位—技能/收入匹配；低收入/公交依赖者更脆弱 | `labor`（就业、教育结构、失业、无家可归）、`demand` 住宅按收入/就业、`zoning` 可负担小地块与就业用地、地价密集监测、`traffic` 通勤压力代理 | 提案卡增加“本地职住匹配/可负担住房靠近就业/技能匹配”定性检查项；旧手册职住比数值区间、回归分钟数、人口密度分组与 FCA 公式均不进规则（数值已移除）；CS2 无平均通勤分钟字段 | 概念参考 |
| 论文 #25 Cervero & Duncan 2006（JAPA 72(4):475–490；DOI 10.1080/01944360608976767） | 职业匹配岗位可达性对工作车行削减大于零售—服务可达性，但二者互补不替代；购物等非工作出行同样重要 | `labor` 教育/技能匹配、`zoning` 就业与商业、`traffic` 压力代理、`demand` 商业客流/消费平衡 | 写“就业可达性优先降通勤车行，零售—住宅混合互补服务购物/非工作出行”，再按客流补社区商业；VMT/VHT 弹性、优势百分比、区域可达性半径尺度不进规则，不声称 CS2 测 VMT/VHT | 概念参考+机制 |
| 论文 #26 Acheampong & Silva 2015（JTLU 8(3):11–38；DOI 10.5198/jtlu.2015.806） | LUTI 双向反馈环：土地利用→活动区位→出行可达性→区位选择→土地利用/地价；居住与工作岗位区位联合决定；location-based 可达性有聚合局限；不确定性大，需滚动评估 | `zoning`/`demand`/`gridmaps(landValue)`/建筑等级 + `roads`/`traffic`/`transit_stops`/`transit_lines`/`services` | 建立“施工前评估 → 施工后复测交通/可达性/地价/需求 → 调整下一期分区与配套”的 LUTI 概念闭环；直线半径须叠加屏障/路径人工复核并保留 `UNOBSERVABLE_MANUAL_CHECK`；CS2 不跑四步法/活动链/ABM，LUTI 公式模型清单不进规则 | 概念参考 |
| 论文 #45 Song et al. 2017（Sustainability 9(7):1150；DOI 10.3390/su9071150） | 连片紧凑、空间集聚度高与更短通勤相关；碎片化/飞地扩张与更长通勤相关；建成区规模越大越需高质量公交；人均道路面积/路网供给与更短通勤相关而非“越宽越好”；密度单独不显著 | 2D 图/`zoning` 建成区连片度人工复核、`roads`/`road_graph`、`transit_stops`/`transit_lines`、`traffic`、`find_buildable_zone.py` 选址 | 新区总规优先连片紧凑、避免碎片化飞地，规模扩大同步公交与路网供给，不只靠提高密度；NCI/GMI/Moran's I 遥感流程、相关系数、方式比例、通勤分钟与城市排名均不设阈值，仅人工/2D 审图 | 概念参考 |
| 案例报告 #5 Pacoima 2021（UCLA ITS capstone report，非期刊论文；DOI 10.17610/T60K66） | TOD/轨道与绿色投资伴随商业与住宅绅士化/置换风险；“交通导向无置换”社区案例显示小企业受商业租金与低收入客群流失压力；小企业顾客停车/装卸与步行、绿化、过街环境重要；需提前介入与租户稳定支持 | `gridmaps landValue`/租金与投诉信号、`zoning` 混合小商业与小地块可负担供给、06 精准税补/贷款工具、`roads` 路内停车与慢行类型 | 在轨道站 0.5 mile≈800 m≈100 格概念圈层混合可负担小地块与本地服务小商业，保留商业停车/装卸与慢行改善，避免高价商业置换；不把报告中的可负担住房政策比例、问卷样本比例等写成规则；租约法/土地信托/诉讼支持等法制工具排除 | 案例报告/概念参考 |

### 2.1 读表与引用规则

- 原文条款只证明“思想/概念出处”，不自动等于 CS2 硬规则：表格“定性”列为“参考概念”或“概念参考”的内容只能进入提案卡定性检查、联审触发或规划说明；只有“工具 T4”项可进入 `audit_city_systems.py`/`check_service_coverage.py`/`find_buildable_zone.py`/`forecast_trends.py`/`city_growth_check.py` 的硬判定。
- 原文用词为“不宜大于/宜/不应大于”的间距/半径/规模，在手册中必须按转换卡定性标注；本册只有 `check_service_coverage.py RULES_M` 的覆盖半径、`audit_city_systems.py` 的 TIA 常量与阈值、`find_buildable_zone.py` 的坡度/过滤阈值、`forecast_trends.py`/`city_growth_check.py` 的阈值属于工具 T4 硬口径，不得把工具阈值回写成国标条文。
- OCR 未完成补图核验或仍有串行/缺值的标准表格不得作为数值依据；GB 50180-2018 表 4.0.4/4.0.5 仅以“已有页面图人工核对”的公园最小规模作空间换算，且面积门槛仍需人工/2D 核验，不能由脚本“画圈覆盖”替代。
- 任何新增/修订标准、论文、脚本常量或手册条款，必须先更新阅读笔记与 `CS2_CONVERSION_MAP.md` 转换卡，再由独立 `redteam-auditor` 五维复核；未复核内容保持在 DRAFT，不得用于正式施工放行。

## 3. TIA 与增长时序

### 3.1 TIA 施工前硬门禁（工具 T4，非国标原文）

- 权威常量来自 `scripts/audit_city_systems.py`：`TIA_DEFAULT_MAX_BLOCKS=2`、`TIA_DEFAULT_WARN_PCT=0.10`、`TIA_DEFAULT_HARD_PCT=0.15`、`TIA_DEFAULT_BOOTSTRAP_MAX_POP=1200`、`TIA_DEFAULT_MAX_VC=0.85`。该组常量是项目工具 T4 施工前判定，不得写成 CJJ/T 141-2010 或 GB 50180-2018 的国标条文。 [工具:T4: audit_city_systems.py]
- 必填输入：`tia.blocks`（单次完整街坊数）、`tia.population`（现有人口）、`tia.population_increment`（新增人口）、`tia.v_c`（人工确认的 v/c 数值）、`tia.v_c_confirmed`（人工确认标志，如 `true`/`confirmed`/`人工确认`）。任一缺失、非法或未确认即 violation，`build_allowed=false`。 [工具:T4: audit_city_systems.py]
- 条件一（街坊）：`blocks ≤2` 个完整街坊；缺失/非法/超限分别判 `TIA_BLOCKS_MISSING`/`TIA_BLOCKS_INVALID`/`TIA_BLOCKS_EXCEEDED`；完整街坊以支路/边界围合的整块可开发街坊人工/2D 确认，不得把碎片或跨路地块凑算。 [工具:T4: audit_city_systems.py]
- 条件二（人口增量）：现有人口 >0 时，`新增人口 ≤现有人口 10%` 为常规；`>10%` 且 `≤15%` 记 warning（警戒带 `TIA_POPULATION_INCREMENT_ABOVE_10PCT`）并要求同步扩容学校/水电/垃圾；`>15%` 判 `TIA_POPULATION_INCREMENT_EXCEEDED`；缺失、非正数等分别判 `TIA_POPULATION_UNKNOWN`/`TIA_POPULATION_INVALID`/`TIA_INCREMENT_MISSING`/`TIA_INCREMENT_NONPOSITIVE`。 [工具:T4: audit_city_systems.py]
- 条件三（v/c 人工确认）：`tia.v_c` 必须由人工确认且 `0 ≤ v_c ≤ 0.85`；未确认/缺失/负数/超限判 `TIA_VC_UNCONFIRMED`/`TIA_VC_MISSING`/`TIA_VC_INVALID`/`TIA_VC_EXCEEDED`。CS2 无 v/c 字段，人工读取游戏内道路信息面板/交通信息视图的周边关键交叉口（项目抽样 1–3 km=125–375 格）v/c 填入并标 `v_c_confirmed=true`；未确认输出 `UNOBSERVABLE_MANUAL_CHECK` + DENY，禁止用 `flowPercent` 冒充或反推 v/c。 [工具:T4: audit_city_systems.py][人工接管]
- 0 人口 bootstrap：仅 `population <=0` 走固定上限 `TIA_DEFAULT_BOOTSTRAP_MAX_POP=1200`（>1200 判 `TIA_BOOTSTRAP_INCREMENT_EXCEEDED`），不机械套 10%–15%=0；但**仍强制 ≤2 完整街坊、v/c 人工确认且 ≤0.85**，不是免检；负数人口先判非法。 [工具:T4: audit_city_systems.py]
- 1–5000 人阶段不套 bootstrap：现有人口 1–5000 仍执行 10%–15% 分期上限（进入警戒带需同步扩容）；不得把 1200 当整段冷启动期免检额度。 [工具:T4: audit_city_systems.py]
- 放行与例外：仅 `tia_admission` 输出 `admission=ALLOW` 且 `status=APPROVED`、`violations` 为空可提交审批，其余 DENY 先缩批次/改用地/补设施重跑；TIA 适用于高密住宅、地标/枢纽/商业加密及触发国标启动阈值的项目，低密单街坊也要过地形、服务覆盖与污染噪声红线；新片区总规/高密/滨水/拆改仍需人类市长 T0 审批，TIA 通过不等于自动获施工权。 [工具:T4: audit_city_systems.py][人工接管]
- 国标概念衔接：CJJ/T 141 的“新生成 + 背景交通叠加、显著影响、改善后复评”用于组织提案卡的受限原因与改善动作（加公交/改出入口/补慢行/停车内部平衡/调规模或选址），但国标阈值表、出行率表、评价年限公式不转为 CS2 数值；附录 B 的 0.85 是服务水平 D/E 分界与必须计算延误的触发点，不是施工前自动放行绿灯。 [国标概念: CJJ/T 141-2010 2.0.2/8.0.1/9.0.3/附录B]

### 3.2 搬家潮告警、冷却与盲区纪律

- 事后搬家潮告警（**不是准入绿灯**）：`audit_city_systems.py` 按 `residential_added`（`zoning_history` 的 `capacity_added`/`residential_units_added`/`residential_added` 或 `logs/city-log.md` 中 `residential_added=N`）计算预警阈值 `max(1200, 20% 现有人口)` 与危机阈值 `max(2400, 35% 现有人口)`；达到预警输出 `MOVING_WAVE_RISK` medium，建议下一期拆成 2–3 个小批次并同步补学校/诊所/公交、观察 1 个模拟周期；达到危机输出 critical，立即停止一次性大批量高密住宅并扩容水电学校垃圾。仅在 TIA 已 `ALLOW` 后作为事后监测与降速信号，每次施工必须在 `logs/city-log.md` 记 `residential_added=N`。 [工具:T4: audit_city_systems.py][人工接管]
- 分期开发（Phased Zoning）：每期住宅增量 ≤现有人口 10%–15%，同步扩容水/电/学校/垃圾并记台账；单期增量较前期峰值异常放大时脚本给 `PHASED_ZONING_SUGGESTION`，用于平滑年龄队列、防搬家潮/学位爆满/死亡潮。 [工具:T4: audit_city_systems.py]
- 干预冷却（防震荡）：`forecast_trends.py` 默认 `tax_fare` 2 月（影响 cash、land_value_index、high_rent_pct）、`transit_grade` 3 月（影响 land_value_index、high_rent_pct）、`school` 6 月（影响 elementary_saturation_pct）；冷却期内受影响指标标 `IN_COOLDOWN`、`rollback_blocked=true`，禁止因短期阵痛反向微调或误判回滚；T1 存亡红线（cash/电力/水/垃圾/污染等）输出 `T1_REDLINE_OVERRIDE` 立即处置。 [工具:T4: forecast_trends.py]
- 前馈优先：时序击穿阈值 `land_value_index>150`、`high_rent_pct>35%`、`elementary_saturation_pct>100%`、`power_reserve_pct<20%`、`water_reserve_pct<20%`、`garbage_load_pct>95%`、`cash<0` 优先响应；`city_growth_check.py` 的高租金风险（`rent_burden ≥35%` 或投诉 `≥5`）与公用负载 ≥80%/≥85%/≥95% 用于决定是否先扩容再分区。 [工具:T4: forecast_trends.py][工具:T4: city_growth_check.py]
- 盲区纪律：`[当前盲区/人工盯面板]` 项统一输出 `status:"UNOBSERVABLE_MANUAL_CHECK"` 并附 `manual_check_hint`，严禁按 `0` 报正常/绿灯。本册涉及盲区至少包括：v/c/排队米数/车道数/限速（`cs2_traffic` 只有 `flowPercent`、volume、bottlenecks；`flowPercent=100%` 为畅通、与 v/c 反向，只作预警）；风向/污染源类型与位置；分区多边形/单户地块几何；逐户入住率/户数/容量/租金/利润；企业租金/利润/投诉；地价网格来源标注；经济模式/全解锁；道路曲线几何 `ENDPOINTS_ONLY` 时不得弦线绿灯、须人工截图确认 `road_centerline_geometry`。 [工具: source_contract.py][人工接管]

### 3.3 施工前判定顺序与留痕（缺一步即停）

1. 身份与模式：确认 `save_id`/`run_id`/`synthetic`/`revision` 完整且 current 审计同 revision；确认 `finite`/`unlimited` 画像已锁定；模式未知不出分区建议。 [工具: detect_game_mode.py][工具: run_audit.py]
2. 选址过滤：snapshot-analyst 采数并跑 `find_buildable_zone.py` 与 full 体检；05 只读摘要，仅用 `candidates`（≤6% 核心平地）或经 T0 批准的 `terrace_candidates`（低密顺坡、最短边 ≥12 格=96 m、z_layer/保留走廊复核）；缺 elevation 报错不绿灯；地形平整/海岸/水坝由人类手操。 [工具: find_buildable_zone.py][人工接管]
3. 覆盖与红线：先看 `check_service_coverage.py` 盲区/`health_ok` 与 09 污染/噪声/水/生态红线；`BOOTSTRAP` 仅为 0–5000 且确无需求点的 NOT_APPLICABLE，不是 100% 覆盖；盲区未清不得扩大住宅；T1 红线未清零不进入施工项。 [工具: check_service_coverage.py][工具: audit_city_systems.py]
4. TIA 三条件：按 3.1 填齐 `tia.blocks`/`tia.population`/`tia.population_increment`/`tia.v_c`/`tia.v_c_confirmed` 并跑 `audit_city_systems.py`；仅 `admission=ALLOW` 且 `status=APPROVED`、无 violations 才可提交审批；DENY 先缩批次、调用地或补设施重跑。 [工具: audit_city_systems.py]
5. 人工盲区留证：人类查看游戏内道路信息面板/交通视图读周边关键交叉口 v/c 并确认 `v_c_confirmed=true`；确认地价/租金/污染源/风向等盲区；曲线道路端点 `ENDPOINTS_ONLY` 不得弦线绿灯，须人工截图并单独确认 `road_centerline_geometry`。 [人工接管][工具: source_contract.py]
6. T0 审批与派单：05 出 ≤20 行提案卡并给 2 个备选（若涉重大项）；人类市长批准新片区总规、任何高密住宅、滨水/绿地/拆改/台地改造与美学红线；主控按 T0–T5 仲裁；未批只出方案图/报告。 [人工接管]
7. 施工留痕：批准后才由主控派 `builder-ops` 以 `work_order_lock.py` 取含 revision 的 `logs/work-order.lock` → 0 倍速 → 5 槽基准档 `pre_wo_slot_1`…`pre_wo_slot_5` → 全步 dryRun → 先路后楼两阶段（Phase A 回读真实 `road_id`/路肩坐标，Phase B 挂建筑与划区）→ 失败 2 次熔断 → 清弹窗 → 释放锁并确认空闲无锁文件。 [工具: work_order_lock.py][人工接管]
8. 复测与回滚：snapshot 复跑覆盖/系统/路网/时序脚本，carto 出 2D 图并刷新驾驶舱；记录 `logs/city-log.md`（含 `residential_added=N`）与 `logs/spatial-registry.json`；若服务盲区未清、TIA 不再 ALLOW 或搬家潮红灯，则拆小批次/调整配套，恶化时回滚对应基准槽。 [工具: run_audit.py][人工接管]

## 4. 边界与排除清单（seen / excluded_non_cs2，不进入手册规则）

> 下列内容已在全本阅读/阅读笔记中见证（seen），但按 `COLLATION_RULES.md` §7–§8 标为 `excluded_non_cs2` 或仅留离线笔记；本手册正文不将其作为规则、硬阈值或伪实测值。

| 来源 | 已读但排除/降级的现实内容 | 本手册处理 |
|---|---|---|
| GB 50137-2011 | 8 大类/35 中类/44 小类完整编码与含义、气候区划指标与统计口径、人均建设用地/人均居住/交通/绿地 m²/人、用地结构百分比、图纸比例与面积精度、现状人均双因子控制表 | 仅保留大类概念映射与紧凑发展思想；全部精确比例/人均值不进入规则 |
| GB 50180-2018 | 日照标准与建筑/消防间距、容积率/建筑密度/绿地率/限高、人均公共绿地 m²/人、公园最小宽度、体育场地比例、旧区人均公共绿地比例下限、日照阴影绿地比例、立体绿化/屋顶绿化折算、道路纵坡/红线/人行道工程宽度、千人指标 m²/千人、班级/床位/座位规模、停车配建与地面停车比例、附录A面积计算细则 | 仅保留四级生活圈/设施覆盖半径的工具换算、公园最小规模空间换算与“先设施后住宅/旧区按承载力”概念；宽度、人均值、比例下限、立体绿化等全部排除，不作硬判据 |
| GB/T 51328-2018 | 设计速度/服务交通量 pcu/h、红线断面与车道宽度、立交用地 hm²、轨道与场站控制边界及用地 m²/标台、枢纽集散面积、出行分担率、通勤分钟/时耗、车速低限、人均 m²/人、路网密度 km/km²、四步法调查与模型公式、评价年限推算 | 仅保留 TOD/公交/慢行/货运隔离/停车配建概念与工具半径换算；全部工程数值与统计口径排除 |
| CJJ/T 141-2010 | T01–T11 中类/小类强制代码字段、附录A报告模板、高峰出行率参考表（人次/户、人次/百 m²等）、信号交叉口延误秒数完整分级表、信号周期上限、无信号/环岛/长路段/交织区 pcu/h 流量与密度阈值、公交剩余容量公式及载客率参数、项目投用后入住率推算、法定报审/选址阶段行政程序 | 仅保留“新生成+背景叠加、显著影响、改善复评、分类概念、评价范围/分期理念”与工具 T4 硬门禁；0.85 仅作国标 D/E 分界与延误触发概念，不是放行绿灯；其余阈值表与公式全部排除 |
| TD/T 1065-2021 | 国土空间规划成果图件清单与许可行政程序、BIM/CIM/自动化审查/公众参与操作流程、建筑退线/立面/檐口/第五立面/色彩材质具体导则、设计负面清单条文、风景道/滨海慢行道/生态修复景观细部 | 全篇无定量阈值；仅保留高密住宅外部形态、公共空间/慢行、地标先审形态等定性审查语句，不推导任何格数/限高/退界数值 |
| 自然资发〔2023〕234号 | 24 一级/113 二级/140 三级分类完整编码与含义、耕地/园地/林地/草地/湿地/农业设施细分、用海用岛/其他土地细分、三调/三大类/湿地对照附录、地下空间 UG 码与地下管廊/人防分类、审批/出让/确权行政程序、沟渠田坎调查宽度标准 | 仅保留居住分档、社区服务与教育设施归属、工业仓储污染分级、混合利用/地上地下复合、留白用地概念；编码、用海、调查与审批细节全部排除 |
| 论文 #5 Pacoima 2021 | 商业租金管制、just cause eviction、right to counsel、社区土地信托/社区持有物业、文化商业区、营业中断基金具体金额与资格、小企业协会、问卷样本比例（租户/驾车/法律援助需求等）、Metro 联合开发可负担住房政策先例、施工扰动补偿等现实行政/法制工具 | 仅保留 TOD 置换风险、小企业停车/装卸/步行环境、混合可负担小商业与精准税补概念；不把任何样本/政策数字当阈值，确名“2021 UCLA ITS capstone 报告（非期刊量化论文）” |
| 论文 #24/#25/#26/#45 | #24 FCA 公式与站点可达性阈值、同街道办二值邻近度、通勤分钟回归系数、人口密度分组、OLS/VIF 细节；#25 VMT/VHT 弹性系数、优势百分比、区域最优可达性半径、包容性住房比例与密度奖励、案例城市；#26 四步法/活动链/微模拟/ABM 模型公式与模型清单、20 年不确定性百分比、可达性测度公式；#45 Landsat/ISODATA 遥感流程、NCI/GMI/Moran's I 引力与空间自相关公式、相关系数、方式比例、通勤分钟、35 城排名 | 仅保留各自概念思想（职住就近+可负担+技能匹配；就业可达性优先与零售互补；LUTI 概念闭环与不确定性→分期/回滚；连片紧凑+公交/路网供给）；全部系数、公式、样本比例与排名不进手册/脚本阈值 |
| 旧手册误挂与已移除指标 | 旧版职住比数值区间（两篇论文均无此结论且无脚本常量支撑）；把地价防火墙宽度、小地块比例、福利设施配比、高租金投诉与租金负担阈值误挂到案例报告；把 1200 当作 1–5000 人通用免检 | 职住比数值已从手册移除，降为“职住就近+技能匹配”定性联审；小地块 2×2/2×3 尺寸与地价防火墙约 100 m≈12.5 格仅保留为既有项目规划参考并标非国标非脚本常量、须人工/2D 复核；高租金投诉 ≥5 与租金负担 ≥35% 已改挂 `[工具:T4: city_growth_check.py]`；1200 仅限 0 人口 bootstrap 与事后预警公式 |
| 无 CS2 字段的现实物理/工程量 | 工程构造与设备施工细节、声环境 dB(A) 直判、人均用水 L/(人·d)、消防水压/管道埋深/配筋等无字段物理量（分属其他分册的排除项） | 一律 `excluded_non_cs2`，不进入本册正文或硬阈值；只能转成服务覆盖/缓冲距离/人工面板核验概念 |

## 5. 提案卡字段与跨局联动

### 5.1 05 提案卡字段（≤20 行）

- `[依据]` 本分册条款、工具脚本与数据摘要（含 identity：`save_id`/`run_id`/`synthetic`/`revision`）；引用条款与脚本名，不粘贴原始大 JSON。 [工具: run_audit.py]
- `[现状]` 现有人口与需求信号（`demand` 分项、`labor` 就业/教育/失业/无家可归）、TIA 输入 `blocks/population/population_increment/v_c`（注明人工来源与确认人）、服务覆盖盲区与 `BOOTSTRAP`/`DATA_MISSING` 状态、小地块/入住/租金/地价信号（缺失标 `UNOBSERVABLE_MANUAL_CHECK`）、片区职住与技能匹配定性判断。 [工具: check_service_coverage.py][工具: audit_city_systems.py][人工接管]
- `[提案]` 候选坐标框/质心（来自 `find_buildable_zone.py` 的 `candidates`/`terrace_candidates`，标明 `core_flat` 或 `low_density_only`）、分区类型与数量、密度梯度（低/中/高密）、小地块优先排布（2×2/2×3 格方向；占比缺失不报达标）、设施预留清单（学校/诊所/公园/公交/福利兜底）、分期批次与每期新增人口上限（bootstrap 或 10%–15%）、TIA 余量与 v/c 证据、可选项目 TIA 类别（T01–T11 概念）。 [工具: find_buildable_zone.py][人工接管]
- `[冲突仲裁]` 冲突 T 级（T0–T5 裁决及依据）与受影响分册；`[风险/审批]` 列出 T0 人类市长审批项（新片区总规/任何高密住宅/滨水/绿地/拆改/地形平整）、`[人工接管]` 项与 `UNOBSERVABLE_MANUAL_CHECK` 项；未批不出施工单，不自行扩大范围。 [人工接管]
- 项目 TIA 类别（参考概念）：高密住宅→T01、商业→T02、服务→T03、办公→T04、学校→T07、医疗→T06、工业→T09、混合用途→T10；仅用于说明项目性质与补做设施/交通评估，不建立 T011–T112 编码字段。 [国标概念: CJJ/T 141-2010 表4.0.2/4.0.3]
- 施工与回执：仅在 TIA `ALLOW`/`APPROVED` + T0 批准后由主控派 `builder-ops` 持 `work-order.lock` 原子施工；builder 回执 ≤15 行须含 `wo_id`、`revision`、分区完成数量/位置、`residential_added=N`、小地块/同步设施实际完成项、失败重试与熔断状态、已更新 `logs/city-log.md`/`logs/spatial-registry.json`；主控据回执复测，不把提案目标当实际交付。 [工具: work_order_lock.py][人工接管]

### 5.2 跨局联动（命中触发条件才唤醒对应局）

| 联动局 | 触发条件 | 05 输出/联审要求 | 溯源 |
|---|---|---|---|
| 01 路网 | 新增住宅/商业/就业分区使人口或岗位增量上升；周边关键交叉口 v/c 接近或超过 0.85；候选地需接主次干路/桥梁/新匝道；TIA 街坊边界与道路围合冲突 | 05 输出坐标框、完整街坊数、新增人口、v/c 人工证据与分期；01 用 `audit_road_hierarchy.py` 复核路网容量/开口/过境剥离；v/c 未确认 TIA DENY 不得开工 | [工具: audit_road_hierarchy.py][人工接管] |
| 02 轨交与公交 | 地块位于轨道/公交站 TOD 圈层（400–800 m≈50–100 格；公交 300/500 m、轨道 800 m=100 格），拟高密加密，或新增人口将造成公交覆盖不足 | 05 给混合密度/小地块/可负担方向与生活圈设施预留；02 用 `audit_multimodal_transit.py` 与 `check_service_coverage.py` 确认频次/站距/换乘≤1；无公交接驳不得单方面推高密 TOD | [工具: audit_multimodal_transit.py][工具: check_service_coverage.py] |
| 06 经济与财政（含 05 住房金融联动） | 地价指数>150、高租金占比>35%、租金负担≥35% 或投诉≥5；企业高租金/低利润集群；拟调地价税/空置税/豪宅税或精准税补；`finite` 模式下现金/OPEX 承压 | 05 给地价防火墙/小地块供给/可负担住房与分期方案；06 用 `forecast_trends.py`/`city_growth_check.py` 复核税率、补贴、贷款、现金流与需求就业匹配；高租金时优先增加小地块/中密度供给，不继续压缩供给；税补阈值不挂论文名下 | [工具: forecast_trends.py][工具: city_growth_check.py] |
| 07 市政生命线 | 任一住宅/工业/商业新增分区；水/电/污水/垃圾负载 ≥80% 扩容、≥85% 高风险、≥95% 临界；冬季备用 <20% 或 40 MW 低压瓶颈未解 | 05 缩小批次/推迟分区并把水电垃圾扩容列入同步清单；07 用 `audit_city_systems.py`/`city_growth_check.py` 确认容量与冗余；07 判临界时 05 不得新增住宅/工业分区 | [工具: audit_city_systems.py][工具: city_growth_check.py] |
| 08 公共服务（含 05 福利兜底联动） | 新增住宅批次带来学位压力（`elementary_saturation_pct>100%` 前馈触发、学校干预 6 月冷却）；15 分钟小学/诊所/公园/公交盲区；`homelessCitizens`/`homelessnessRate` 上升且高租金/低福祉并存需福利/收容兜底 | 05 分区前预留学校/诊所/公园/公交/福利兜底用地并分期同步；08 用 `check_service_coverage.py`/`audit_city_systems.py` 确认覆盖盲区清零与 capacity；盲区未清或 `health_ok=false` 不得扩大住宅；覆盖 <70% critical、70–90% warn、≥90% ok，BOOTSTRAP 不算 100% 覆盖 | [工具: check_service_coverage.py][工具: forecast_trends.py] |
| 09 生态与韧性 | 候选地涉及坡度 6%–12%/>12%、水域/海岸、污染或噪声缓冲（按 09 工具 `POLLUTION_BUFFER`/`NOISE_BUFFER` 米÷8=格）、取水口/含水层/沃土/渔场、通风廊道、滨水留白、风向未知（保守 1000 m=125 格） | 05 仅用通过过滤的核心平地/低密台地候选，>12% 不划建设用地；09 用 `find_buildable_zone.py`/`audit_city_systems.py` 判污染/噪声/水/生态红线；T1 红线未清零不得进入提案卡施工项 | [工具: find_buildable_zone.py][人工接管] |
| 10 形态政策与性能 | 滨水退界/限高/视线通廊/留白/美学红线缺失或变化；拟调地价税/空置税/豪宅税/重卡或燃油禁行等政策；地标/大型公建选址；拟高密住宅外部形态/公共空间不足 | 05 在地形/高度/留白内给分区方案与 2 个备选并做高密外部空间定性自查；10 复核天际线/风貌/政策组合与算力红线；美学红线未登记或 T0 未批不得施工；税补/贷款细节回 06 | [工具: run_audit.py][人工接管] |
| 11 产业与资源 | 拟新增/调整工业、办公、仓储或专门化产业（农/林/矿/油/渔）分区；新增就业与本地劳动力教育/技能不匹配；供应链/资源枯竭压力影响就业用地 | 05 给职住平衡/就业优先与可负担住房靠近岗位的联审意见；11 复核产业用地需求、资源/供应链与就业类型；新增工业不得挤占生活圈设施或压穿污染红线，09/10 联审污染与缓冲 | [机制: cities2-kb][工具: run_audit.py] |
| 12 旅游与休闲 | 拟新增酒店/Lodging/景点/休闲目的地或地标带动游客增长；旅游区地价/租金外溢、短租置换或休闲容量压力上升；拟在滨水/景观区加密 | 05 监测地价/租金与可负担住房、混合小商业供给，优先小地块防置换；12 复核吸引力/休闲容量/承载力与酒店布局；旅游承载力无游戏精确字段时标概念参考/人工面板，不设伪阈值 | [论文概念: Acheampong & Silva 2015][人工接管] |
| 15 交通组织与车道 | TIA 关键交叉口 v/c 需人工确认；流量/瓶颈需要信号、单行、环岛、限速、车道配置、路内停车或养护改善；货客混行影响住区 | 05 提供 1–3 km 关键交叉口清单、TIA 输入与分期批次；15 复核交通组织/信号/车道/限速/事故养护方案；改善后由 snapshot 复测 `traffic` 与人工 v/c 再判 TIA；v/c 未确认或改善未过复评仍 DENY | [工具: audit_road_hierarchy.py][人工接管] |

## 6. Anti-Patterns（严禁→连锁后果→正确替代）

| 严禁 | 连锁后果 | 正确替代 | 溯源 |
|---|---|---|---|
| 在 >12% 生态护坡划住宅/商业或削山整平 | 切坡/滑坡/排水破坏与生态红线，T1 安全风险 | 保留生态与排水廊道，改选 ≤6% 核心平地或经批准的 6%–12% 顺坡低密台地 | [工具:T4: find_buildable_zone.py][人工接管] |
| 只看候选地平均坡度或把 6%–12% 台地划高密塔楼 | 局部陡坡失稳、遮挡/排水冲突，台地承载被击穿 | 逐格坡度校验，仅用 `terrace_candidates`（`low_density_only`、最短边 ≥12 格=96 m）+ `z_layer` 与保留走廊复核 + T0 审批 | [工具:T4: find_buildable_zone.py][人工接管] |
| 一次高密划区 >2 个完整街坊、新增人口 >15%，或把 1200 当 1–5000 人通用免检 | 搬家潮、学位/水电/垃圾击穿、死亡潮与财政恶化 | 单次 ≤2 街坊、10%–15% 分期；1200 仅用于 0 人口 bootstrap 上限与事后预警公式；同步扩容并按期复测 | [工具:T4: audit_city_systems.py][人工接管] |
| 用缺失/未确认 v/c 或 `flowPercent` 冒充 v/c 放行 | TIA 假绿灯、路口过饱和溢出，后续拆改代价高 | 人工读取道路信息面板/交通视图 v/c 并标 `v_c_confirmed=true`；未确认 `UNOBSERVABLE_MANUAL_CHECK` + DENY；`flowPercent` 只作预警 | [工具:T4: audit_city_systems.py][人工接管] |
| 把事后 `max(1200,20%)`/`max(2400,35%)` 告警当 TIA 准入绿灯 | 先放行再报警，搬家潮/学位爆满已发生 | 先过 `tia_admission` 三条件（≤2 街坊、≤10%–15%、人工 v/c≤0.85），告警仅作事后降速信号并记 `residential_added=N` | [工具:T4: audit_city_systems.py] |
| 将 0–5000 人口无需求点的 `NOT_APPLICABLE/BOOTSTRAP` 当作 100% 覆盖，或人口缺失/>5000 无需求点误套 BOOTSTRAP 放行 | 先住人后补学校/诊所，或数据缺失被伪装成白纸放行，服务盲区与福祉恶化 | 仅 0–5000 且确无需求点才 `BOOTSTRAP/NOT_APPLICABLE`（不伪造 100% 覆盖）；人口缺失或 >5000 无需求点判 `DATA_MISSING`、`health_ok=false` 阻断，先补采/查面板；首批入住后立即重跑覆盖 | [工具:T4: check_service_coverage.py] |
| 大片 6×6 豪宅推高地价、或用拆除公园解决无家可归 | 绅士化挤出蓝领/原住民、低密度贫困、公共空间吸引力下降 | 优先 2×2/2×3 格小地块低/中密度（占比人工/2D 复核），控租导向+地价防火墙+本地就业+福利兜底；禁止拆公园 | [机制: cities2-kb Economy 2.0][人工接管] |
| 只有绿带却保留连续支路直连高端与工业/蓝领居住，或防火墙内放学校/诊所/高吸引力公园 | 地价沿道路渗透，防火墙失效，租金挤出 | 多屏障组合（绿化/水系/高速/铁路/商办）+ 断开连续支路，内部不放学校/诊所/高吸引力公园；用 `cs2_gridmap` 地价层与地价视图人工复测 | [机制: cities2-kb][人工接管] |
| 高租金风险上升（`rent_burden≥35%` 或投诉≥5，或 `high_rent_pct>35%`/`land_value_index>150`）时继续压缩住宅供给 | 无家可归与租金危机，劳动力流失 | 增加小地块/中密度供给、精准税补/贷款支持受冲击群体；商业按客流/消费平衡，不盲目扩商业 | [工具:T4: city_growth_check.py][工具:T4: forecast_trends.py] |
| 为凑 15 分钟指标在高速/铁路/水体阻断一侧画圈或重叠计数 | 假覆盖，实际步行不可达，学校/公园指标被架空 | 按真实步行路径与屏障截图/2D 复核；公园最小规模按格²面积人工核验且不被挤占；旧城不足按承载能力控制增量并 T0 审批，不以立体绿化等无字段概念充数 | [国标概念: GB 50180-2018 4.0.4/4.0.5][工具:T4: check_service_coverage.py][人工接管] |
| 只看 `demand` 数值堆住宅或盲目扩商业，把“堆住宅=涨需求”作经验 | 供需错配、商业空置与地价/租金失真，公共设施击穿 | 住宅需求按收入/就业与 `labor` 匹配，商业按客流/消费平衡；先查 `demand` 分项、就业、覆盖与 TIA，再分期小批量落地并复测 | [机制: cities2-kb 2026 补丁] |
| 把论文/案例报告系数或百分比写成 TIA/脚本阈值，或声称 CS2 直接测 v/c、VMT、通勤分钟 | 伪规则、假绿灯与不可复现结论，误导审批 | 只用本册工具 T4 常量；论文仅作概念参考；盲区输出 `UNOBSERVABLE_MANUAL_CHECK` + 人工面板/2D 证据 | [工具:T4: audit_city_systems.py][人工接管] |

## 7. 冷启动（0–5000 人口）

- 阶段判定：`check_service_coverage.py` 仅在人口 0–5000 且确无需求点（如 0 人口/0 住宅建筑）时输出 `status=BOOTSTRAP`、`applicable=false`、`reason=NOT_APPLICABLE`（不得视为 100% 覆盖）；若人口缺失或 >5000 且无需求点则输出 `status=DATA_MISSING`、`reason=DEMAND_DATA_MISSING`、`ok=false`、`health_ok=false` 并阻断 `build_allowed`，不得误套 BOOTSTRAP。 [工具:T4: check_service_coverage.py]
- baseline 建议顺序（脚本 `baseline_suggestions` 原始口径）：① 最小路网骨架——先铺 1 条接入集散路/次干路（建议 ≥16 m）+ 3×3 超级街区支路（8 m）形成可划区完整街坊；② 水电气三通——接通电网、供水、污水并预留 ≥20% 容量与 40 MW 低压瓶颈余量，垃圾处理先满足最小服务量；③ 首块低密住宅 bootstrap——单次 ≤1 个完整街坊、低密度起步；④ 建立服务基线——产生首批需求点/住宅入住后重跑 `check_service_coverage.py`，先补齐小学/诊所/公交站再扩大住宅。 [工具:T4: check_service_coverage.py]
- 0 人口 TIA：新开区仍须用 `tia_admission`，`population=0` 走 bootstrap 新增人口 ≤1200，且仍须同时满足 ≤2 个完整街坊、v/c 人工确认且 ≤0.85；首块低密 ≤1 街坊是覆盖 baseline 建议，不是 TIA 免检。 [工具:T4: audit_city_systems.py][工具:T4: check_service_coverage.py]
- 1–5000 人：退出 bootstrap 人口增量规则，回归 10%–15% 上限（10% 起入警戒带需同步扩容，>15% 拒绝），每期同步水电/学校/垃圾并记 `residential_added=N`；`max(1200,20%)`/`max(2400,35%)` 只作事后搬家潮告警。 [工具:T4: audit_city_systems.py]
- 职住与就业：冷启动即预留/同步配置工业、办公与商业就业用地及对外货运联系（联审 04/06/11），避免只画住宅做卧城；商业按 2026 补丁看客流/消费平衡，不盲目扩商业；新增岗位类型与本地教育/技能结构匹配。 [机制: cities2-kb 2026 补丁][论文概念: Zhao et al. 2011]
- 住房底线：首批低密街坊即按小地块 2×2/2×3 格方向排布、不建连片 6×6 格豪宅；地价防火墙、本地就业与小地块同时布局；福利/收容设施用地按人口阶段预留（规划参考，无脚本硬比例）；无家可归处理遵循“供给与就业→福利兜底→恢复被占公园→不拆公园”顺序。 [机制: cities2-kb v1.7][人工接管]
- 人机接力要点：AI 侧只读摘要与脚本并出 ≤20 行提案卡；人类市长确认 `finite/unlimited` 模式与 `unlock_all` 画像（若未锁定）、看面板确认 v/c 与地价/污染源/风向盲区、手操不支持的地形/海岸/拆改、批准 T0 事项；施工只由 `builder-ops` 在单一写锁下执行，复测与恶化回滚槽由 snapshot/carto 支持。 [工具: detect_game_mode.py][工具: work_order_lock.py][人工接管]

### 7.1 冷启动阻断与处置速查

| 输出/阻断码 | 触发条件 | 处置 |
|---|---|---|
| `BOOTSTRAP`（`applicable=false`、`reason=NOT_APPLICABLE`） | 人口 0–5000 且确无需求点 | 按 `baseline_suggestions` 做最小路网/水电气三通/首块低密 ≤1 街坊/首批入住后重跑覆盖；不得视为 100% 覆盖，不得跳过后续 TIA 与设施补齐。 |
| `DATA_MISSING`（`reason=DEMAND_DATA_MISSING`、`ok=false`、`health_ok=false`） | 人口缺失或 >5000 且无需求点 | 不得套 BOOTSTRAP 放行；先补采人口/住宅需求点或人工查面板；`build_allowed` 保持阻断。 |
| `TIA_BOOTSTRAP_INCREMENT_EXCEEDED` | `population <=0` 且新增人口 >1200 | 缩小首期批次至 ≤1200，并仍满足 ≤2 完整街坊与人工确认 v/c≤0.85；不得拆成多单规避分期审查。 |
| `TIA_POPULATION_INCREMENT_ABOVE_10PCT`（warning）/`TIA_POPULATION_INCREMENT_EXCEEDED` | 现有人口 >0，新增人口在 10%–15% 警戒带 / 超过 15% 硬上限 | 10%–15% 须同步扩容学校/水电/垃圾并复测；>15% 拒绝，拆小批次或推迟分区；1–5000 人同样执行。 |
| `TIA_BLOCKS_EXCEEDED`、`TIA_VC_UNCONFIRMED`/`TIA_VC_MISSING`/`TIA_VC_EXCEEDED` | 单次 >2 完整街坊，或 v/c 未人工确认/缺失/超出 0.85 | 缩为 ≤2 完整街坊；由人类从道路面板读数并填 `tia.v_c` 与 `v_c_confirmed`，未确认一律 DENY，`flowPercent` 不替代。 |
| `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE`/专项 `health_ok=false` | full 体检缺块、自报 full 计数不一致或任一专项不健康 | 不出施工放行；补采缺失块/修覆盖或红线后在当前 revision 新 run 全量重扫；旧 revision 产物作废不得接力。 |

## 8. 来源说明与复核状态

- 完整原文入口：`docs/standards/sources.json`（标准/论文来源、SHA-256、页数与 OCR 证据）、`docs/standards/README.md`（本地完整原文与 verify 命令）；本册离线阅读笔记：`docs/standards/reading-notes/05-landuse-housing-tia.md`（GB 50137-2011、GB 50180-2018、GB/T 51328-2018、CJJ/T 141-2010、TD/T 1065-2021、自然资发〔2023〕234号，合计 238/238 units 覆盖；其中 GB 50180、GB/T 51328、TD/T 1065 为 OCR 全文，GB 50180 表 4.0.4/4.0.5 已有人工页面图核对，其余 OCR 串行/缺值表在补图核验前不作数值引用）与 `docs/papers/reading-notes/05-landuse-housing-commuting.md`（5 篇 130/130 页覆盖：#5 为 2021 UCLA ITS 硕士 capstone 报告非期刊论文 DOI 10.17610/T60K66；#24 Zhao et al. 2011 数据 2001；#25 2006；#26 2015；#45 2017）。
- 转换与整理规则：`docs/standards/COLLATION_RULES.md` §7–§8、`docs/standards/CS2_CONVERSION_MAP.md` §1–§4、`docs/standards/TAXONOMY_REVIEW.md`、`docs/manual/INDEX.md`；标准/论文进入本册前均按“原文 → CS2 机制/字段 → 换算/落地动作 → 定性”转换，无法对应字段者标 `excluded_non_cs2` 或 `参考概念`。
- 工具依据：`scripts/audit_city_systems.py`、`scripts/check_service_coverage.py`、`scripts/find_buildable_zone.py`、`scripts/forecast_trends.py`、`scripts/city_growth_check.py`、`scripts/source_contract.py`、`scripts/run_audit.py`、`scripts/validate_snapshot_schema.py`；所有工具常量以当前脚本为准，若不一致立即回写本册。
- 盲区与人工校核：v/c/排队/车道/限速仅能人工读游戏内道路面板并显式确认；风向/污染源不可见时保持 `UNOBSERVABLE_MANUAL_CHECK` 并按保守缓冲处理；地块多边形、逐户入住/租金/利润、企业租金/利润/投诉、地价栅格来源标注、经济模式/全解锁、道路端点弦线几何均不得猜测或按 0 报正常。
### 8.1 待独立红队五维复核要点

- ① 溯源防幻觉：逐条核对标准条款/表号与阅读笔记、`sources.json` 证据；确认 GB 50180 表 4.0.4/4.0.5“已有核验”与其他 OCR 待补图表格的边界；确认 #5 为 2021 UCLA ITS capstone 报告而非期刊量化论文、#24 年份口径，以及旧版职住比数值区间与误挂比例已移除或改挂正确来源。
- ② 引擎/MCP 能力边界：核对本册机制/字段名与 `scripts/source_contract.py`、`cities2-kb` 机制一致；确认未把非 CS2 工程参数、无字段准确比例写成游戏规则；确认盲区项全部保留 `UNOBSERVABLE_MANUAL_CHECK` 且无按 0 报正常。
- ③ 跨分册冲突压测：检查 05 与 01（路网/街坊）、02（TOD/公交覆盖）、06（地价租金/税补/公司经济）、07（公用负载/冬季备用）、08（学校/覆盖/福利）、09（污染噪声/坡度/生态红线）、10（形态留白/视廊/政策）、11（产业/资源/就业）、12（旅游/酒店/置换）、15（信号/车道/v/c 人工面板）接口是否一致且不重复设相反硬阈值。
- ④ Doc-Code Parity：逐项比对 `audit_city_systems.py`、`check_service_coverage.py`、`find_buildable_zone.py`、`forecast_trends.py`、`city_growth_check.py` 的当前常量、阈值、阻断码与字段名；任何漂移须回写手册并重跑回归。
- ⑤ 轻量模型可执行性：验证 20 行提案卡模板、3.3 判定顺序、7.1 阻断码处置、Anti-Patterns 与跨局触发表是否足以在只读摘要下执行且无歧义；确认日常无需通读 `docs/standards/`/`docs/papers/` 原文即可按静态分册与 `cities2-kb` 单次精准查询工作。

### 8.2 复核状态

- 复核状态：本册当前为 **DRAFT / PENDING_REAUDIT**；本次仅重写 `docs/manual/05-zoning-and-housing.md`，未改动其他文件、配置、脚本、台账或 git。待独立 `redteam-auditor` 五维复核（溯源防幻觉、引擎/MCP 能力边界、跨分册冲突压测、Doc-Code Parity、轻量模型可执行性）P0 清零，并按项目流程完成同步与回归后，才可由主控变更审核状态；复核前不得将任何本册规则用于实战放行。

- **数据边界补充（`cs2_inspect`）**：逐实体 `cs2_inspect` 可读取部分租户/住户摘要（`renterCount`/`renters[]`/`employees`），但 list/快照仍无完整入住容量、入住率、总户数/总岗位；需同 revision 实体索引与人工核验，不得据此推断全城入住率/就业或报绿灯。
