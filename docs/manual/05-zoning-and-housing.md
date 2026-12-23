# 05 用地、住房与增长时序（landuse-housing-agent）

> 状态：**DRAFT / 五维复核及离线回归通过，待实机验收**。本机 Steam build `26983845`，对应 [1.7.0f1 官方补丁](https://store.steampowered.com/news/app/949230/view/704412002724873322)。2026-12-20 的封板适用当时版本。
> 目标：以 CS2 真实模拟的区划、需求、地价/租金、住房阶梯、生活圈设施覆盖、TIA 与增长时序为核心，服务职住平衡、可负担小地块、防无家可归与分期平滑人口。
> 前置：先锁定 `finite`/`unlimited` 经济模式并绑定 `save_id`/`run_id`/`synthetic`/`revision`；模式画像按 `save_id`+`synthetic` 跨 revision 复用，current 审计/地图/时序/决策必须同 revision，旧 revision 产物失效。 [工具: detect_game_mode.py][工具: run_audit.py]
> 空间尺：1 格 = 8 m；1 格² = 64 m²；1 hm² = 156.25 格²；半径格数 = 米 ÷ 8；最大可生长地块 6×6 格。
> 定性标签：`[原版]` 本机百科或官方补丁确认；`[源码直读]` 锁定响应；`[工具 T4]` 项目脚本口径；`[项目政策]` 审批或运营门禁；`[人工接管]` 面板、截图或人类处理；`[标准参考]` 标准、法规和指南的数值或要求，不替换脚本常量；`[论文发现]` 只说原文样本，不作游戏参数。
> 标准原文入口：`docs/standards/sources.json`（原文清单与 SHA-256）、`docs/standards/README.md`；转换卡见 `docs/standards/CS2_CONVERSION_MAP.md`；阅读笔记见 `docs/standards/reading-notes/` 的 `05-landuse-housing-tia.md`、`2026-12-reread-land-social.md`、`2026-12-landuse-design.md` 和 `docs/papers/reading-notes/` 的 `05-landuse-housing-commuting.md`、`2026-12-landuse-design.md`；每份原文读到什么程度以 `docs/standards/READING_LEDGER.json` 为准。

## 0. 核心思想与概念框架

### 0.1 分区、需求与设施联动

- 分区新增前核可达道路、需求、建筑与服务。入住后以 `traffic`、`landValue`、`demand` 和设施范围的同身份观测比较，按项目规则分期、留基线与回滚。
- 当需求、地价和服务条件变化时复核地块用途和下一批建设规模。全城流量与地价栅格不能证明逐户通勤、租金或需求成因。
- 先核候选地、真实访问和可用市政，再进入各自项目审批；规划方案需同时记录现有基线与再测依据。
- 可达性覆盖口径警示：`check_service_coverage.py` 的直线服务半径属于地点聚合可达性，可能跨过高速、铁路、水体等不可步行屏障；覆盖成图必须叠加真实步行路径/屏障人工截图或 2D 复核。 [工具: check_service_coverage.py][人工接管]

### 0.2 职住平衡、就业优先与零售互补

- 职住兼顾实际道路与公交接入、可承担的住宅供给及岗位结构。用 `labor` 的就业、空缺岗位和教育维度描述结构变化。
- 新增就业与住宅时看 `labor` 和 `demand` 各自口径；地价与交通仅用于比较区域变化。锁定快照无逐户职住 OD 和收入负担分布。
- 社区商业需有实际顾客与货物接入。联查建筑通知、路口与配送道路，避免因 `traffic.flowPercent` 变化就归因于购物或就业。 [本机百科: Commercial Zones]
- **日常零售就近布置**：新住区分区时，沿步行路径在住宅 300–500 m（37.5–62.5 格）内留小块低密商业，不全部集中到一个中心；能否长出仍看 `demand.commercial` 与实际建筑。对应的现实服务半径是社区小超市不宜大于 300 m，商场、菜市场不宜大于 500 m。 [标准参考: GB 50180-2018 附录 C 表 C.0.1、C.0.2]
- **1.7 商业需求**：大城市住户支出过度转向办公产品导致商业需求下滑的问题已修正，商店顾客分配更均匀；商业休闲场所面板新增访客人数与容量。分区仍查 `commercial`、出入口和设施承载，不能从面板总需求反推单店访客。 [官方补丁 Gameplay]

### 0.3 TOD、可负担住房与小地块

- 站区优先沿实际可达站口安排混合用地与公共服务。项目专项 `metro=800 m` 仅筛地铁设施点到需求点的平面距离；外部案例圈层留档。 [工具 T4: check_service_coverage.py]
- 用地混合先查实际就业和服务接续，比较地价和租金风险；增加小地块或社区商业属于项目候选方案。需要财政调整走 06。
- **站区混合自检**：站区和中心片区成形后，用 `cs2_zoning.byZone` 和 2D 图查三件事：有没有岗位和商业，住宅有没有至少两档密度（项目口径），有没有连片只做一种用途的街坊。缺哪样，下一批先补哪样；工业不因追求混合插进住区。原文的混合比例按建筑面积计，游戏没有这个字段，不引用。 [标准参考: UN-Habitat 2014 可持续街区五原则 第 3–5 条]
- 小地块供给：优先留出较小、较可负担的住宅地块，比较用地配置前后实际长成的住宅和住区租金。快照没有单户地块几何，图上落地结果须人工核验。 [机制: cities2-kb Economy 2.0][人工接管]
- 核社区商业的实际装卸、停车、顾客步行到达与过街，留出人行和应急通道。具体路网操作走 01、03、04、15。

### 0.4 住房阶梯与无家可归

- 原版住宅分低、中、高密，混合住宅容纳商业与住宅，商业和办公各含低/高密，工业没有密度分级。住宅供给试点按实际长出的资产、可用分区格和租金观察评估。 [本机百科: Zone Densities]
- `cs2_labor` 直读 `homelessCitizens`/`homelessnessRate`。1.7 建筑信息面板新增公园能否充当 Homeless Shelter 的标签；按具体资产和服务状态人工核验。人数变化不能仅归因于某个公园或单项措施。 [官方补丁 UI；源码: cs2_labor]
- 结合住宅供给、岗位和 Welfare Office 等实际可用资产评估。保持可达公园和原有服务，是否提供收容看建筑信息面板；区划改动前后以对应劳动力和建筑证据留痕。
- **租金负担提前看**：`rent_burden_pct` 是 `city_growth_check.py` 的人工输入，快照不提供；没有人工核实的数值就标 `UNOBSERVABLE_MANUAL_CHECK`，不得留空（脚本会按 0 算成正常），改看 `homelessnessRate` 和高租金通知的变化。有可信数值且接近 32% 时，提前备好供给方案；告警仍按 `city_growth_check.py` 的 35%。依据是美国 386 个社区 2011–2017 年的统计：租金中位数超过收入中位数 32% 后，预期无家可归率上升明显变陡。这是关联，不是因果，同一负担水平下各地差异很大。 [论文发现: Glynn 2021 Ann Appl Stat，预印本][工具 T4: city_growth_check.py]

### 0.5 紧凑连片与增长时序

- 分区扩张先检查与既有道路和公交的真实联系、可用市政余量及保留走廊；以增量试点复测来决定是否继续，勿仅凭人口密度或半径地图判承载。
- 新区与高密住宅走 System 2 慢深思并须人类市长 T0 审批；TIA 通过不等于自动获施工权，T1 安全/生命线红线与 T0 审批始终优先。 [工具: audit_city_systems.py][人工接管]
- **分期顺序**：每期按“路网与水电污水 → 学校、诊所、公园 → 较可负担的住宅 → 其他开发”安排，第一期就要有较便宜的住宅；选址先用现有路网和市政还有余量的地段。 [标准参考: 城乡规划法 第二十九、三十、三十四条；先后次序为项目口径]
- **两路供给**：需求急时先开接得上现有道路和市政的边缘平地，站区与内城加密分小批推进；总规同时给两路留地。外扩须连片，并过坡度、生态和市政核验。没有外扩备用地、只靠加密时，把地价和高租金列为首要复测项。美国 306 个都市区的估计中，新增住房套数对价格的弹性在市中心接近 0，到市中心与城市边缘的中点升到约 0.5；法国城市的估计显示，新增人口只靠加密容纳时，长期房价涨幅约为可外扩时的两倍。 [论文发现: Baum-Snow 2024 J Polit Econ，预印本；Duranton 2020 J Econ Perspect，工作稿]
- **扩张效率**：至少隔一批开发，取同存档两次快照，算 `byZone` 的 `occupied` 合计增长率 ÷ ln（本期人口 ÷ 上期人口）。大于 1 说明用地涨得比人快，先填已有空格再开新区；小于 1 时查拥堵和学位，不直接当好事；人口没有增长时不算。占用格不含道路和服务建筑，只作比较，不设红绿灯。 [标准参考: UN-Habitat 2022 城市监测框架 3.4.2]
- **街距与内芯**：一般住区的道路间距宜 150–250 m（约 19–31 格），不应超过 300 m（37.5 格）；高密混合中心区可参考约 111 m（约 14 格）的示意街网。最大可生长地块为 6×6 格，分区每侧按 6 格深估，两路之间超出约 12 格的内芯长不出分区建筑，规划时给它定为走得到的绿地或设施，否则缩小间距。路口加密交 01/15 核车流。 [标准参考: GB 50180-2018 6.0.2；UN-Habitat 2014 五原则 第 1 条]
- **工业与住区不混划**：有干扰的工业和物流仓储不放进住区和学校、医院集中区；污染重或存放危险品的另留隔离。游戏没有这套分类，按污染与噪声图层实读判断，缓冲格数归 09。 [标准参考: 自然资发〔2023〕234号 代码 100102–100103、110102–110103]
- **选址次序与老片区更新**：工业定点时避开未来住宅的上风向；风向由人读面板，未知时按 09 处理。已受污染的老片区，撤走污染源后还要补学校、公园和交通，不指望只治污就回升。英格兰 70 个大都市区的历史数据里，旧烟囱下风向街区低技能劳动者占比偏高，到 2011 年仍看得出；延续时间不套用到游戏。 [论文发现: Heblich 2021 J Polit Econ]

## 1. CS2 实际机制与字段

| 领域 | CS2 实际机制/字段（快照/工具） | 适用边界与盲区 |
|---|---|---|
| 区划 zoning | `cs2_zoning` 直读 `scope`、`zonableCells`、`zonedCells`、`byZone{<zone>:{cells,occupied,empty}}` | 聚合格数无单地块边界；游戏 `Road Zones` 可按道路一侧取消或恢复格网，单项启停效果要通过实际格网视图核对。 [本机百科: Road Zones；锁定 `RequestHandlers.Perception.cs`] |
| 需求 demand | `cs2_demand` 直读 `residential.householdDemand`、`residential.buildingDemand.{lowDensity,mediumDensity,highDensity}`、`residential.factors` 和 `commercial`、`industrial`、`office`、`storage` | 原生 `buildingDemand` 为 0–255 内部刻度，非待建户数或规模。1.7 商业调整后，店铺访客与容量须看相应面板。 [源码: `RequestHandlers.cs` 的需求响应；官方补丁] |
| 地价与租金 | `cs2_gridmap(layer=landValue)` 数值栅格及地价信息视图；本机百科确认有用的公共服务可提高附近地价，高地价意味着更高成本 | 栅格不提供来源贡献和逐户租金。1.7 修复地图地价与信息视图平均地价不一致；`land_value_index`、`high_rent_pct` 是时序输入，引用时写明采法。 [本机百科: Land Value；官方补丁] |
| 住房与劳动力 | `cs2_labor`：`employed`、`unemploymentRate`、`homelessCitizens`、`homelessnessRate`、`jobs{total,free,totalByEducation,freeByEducation}`、`ageStructure{...}`；`buildings`/`cs2_buildings_near` 可看建筑等级与类型，住房阶梯与高密/中密/低密分区对应。 [机制: cities2-kb][工具: source_contract.py] | 建筑逐户入住率、户数、容量、逐户租金/利润为盲区 `building_occupancy_households`，标 `UNOBSERVABLE_MANUAL_CHECK`；租金负担与投诉面板走 06/人工核验。 |
| 建筑等级与租金 | 原版分区建筑等级为 1–5；租金用于建筑维护，剩余用于改善与升级，等级影响功能和租金 | 无逐栋升级概率、剩余现金或可验证的固定等级锁定条件。看具体建筑面板、部分租户与职工摘要；实际容量和占用率另核。 [本机百科: Building Levels；锁定 `cs2_inspect`] |
| 公共服务与生活圈 | `check_service_coverage.py` 用建筑 prefab 与交通站点位置做平面半径筛查。默认筛小学、高中、邻近医疗、公园和地面公交；`middle_school` 是高中在报告中的兼容键名。脚本 critical/missing_service 会影响 full 体检的 `build_allowed` | 同时检查实际步行接续、学位/床位等承载和线路运行。幼儿园、医院、公园分级与地铁按确有适用证据的专项查看；`services` 不提供实际覆盖范围。已核实人口为 0 且无需求点才是 `BOOTSTRAP/NOT_APPLICABLE`。 |
| 选址与地形工具 | `find_buildable_zone.py` 输出 `terrain_grades`、`candidates`、`terrace_candidates`；逐格坡度 ≤6% 核心平地、6%–12% 仅低密顺坡台地（`density_cap=low_density_only`、最短边 ≥320 m）、>12% 生态禁建；筛除水深 >0.05 m 的水域。现实标准是住宅场地自然坡度大于 8.0% 时采用台地式布局（标准参考: GB 55038-2025 3.2.4）；脚本从 6% 起就只给低密台地，以脚本为准。短边米数用本次地形采样间距换算。原生污染栅格只报候选范围内热点，污染源、保留走廊及其他禁建范围按 09 与同 revision 地图叠核。 [工具:T4: find_buildable_zone.py] | 缺 `grid.elevation` 直接报错不得按 0 放行；不得按候选地平均坡度放行；默认 `top_k=5` 候选边界/质心供提案卡；地形平整/水坝/海岸 `[人工接管]` 且改造后递增 revision 全量重扫。 |
| TIA 施工前判定 | `snapshot-analyst` 按 `docs/tia-admission.md` 执行 `audit_city_systems.py --tia-only`，输入工单与方案身份、逐路口观察，含高密住宅时另附 `housing`。适用的零散工单取得 `admission=ALLOW` 后提交审批；总规先批准、先修路，高密分区等步骤再凭回执施工。 [工具:T4: audit_city_systems.py] | 高密住宅、地标、枢纽、商业加密须经 TIA；行业标准 CJJ/T 141-2010 5.0.2 要求达到启动阈值的项目进行交通影响评价，5.0.3 的分档按现实建筑面积等指标，游戏没有对应字段，本项目改按方案类型触发。低密单街坊仍须过地形、服务、污染噪声红线。既无 v/c 又没有路口通畅核实即 `DENY`。 |
| 时序预测与冷却 | `forecast_trends.py` 默认阈值：`elementary_saturation_pct≥100`、`power_reserve_pct≤20`、`water_reserve_pct≤20`、`garbage_load_pct≥95`、`land_value_index≥150`、`high_rent_pct≥35` 触发前馈；`cash≤0` 为有限模式的时序 T1 红线；冷却 `tax_fare=2`、`transit_grade=3`、`school=6` 月，期内受影响指标标 `IN_COOLDOWN`、`rollback_blocked=true`，T1 红线以 `T1_REDLINE_OVERRIDE` 立即处置。 [工具:T4: forecast_trends.py] | 冷却按月计是项目防震荡 T4，不是国标评价年限；时序指标缺失不得按 0 判正常；经济模式画像按 save_id+synthetic 跨 revision 持久，但 current 审计/时序必须同 revision。 |
| 增长体检与居住风险 | `city_growth_check.py`：`rent_burden ≥35%` 或高租金投诉 `≥5` 判高租金风险（建议增加中小户型/小地块供给、避免过早大片高密豪宅）；水/电等公用负载 ≥80% 扩容线、≥85% 高风险、≥95% 临界（临界时解决前不新增住宅/工业分区）；搬家潮按 §3.2 复核同存档的人口证据。 [工具:T4: city_growth_check.py][工具:T4: audit_city_systems.py] | 高租金投诉与租金负担两套输入口径并存，不得混改成同一阈值；`city_growth_check` 的 utility 负载为数据输入，缺失不得报 0 正常；搬家潮告警仅事后监测，不是 TIA 准入绿灯。 |
| 证据门禁与 identity | 仅 `run_audit.py --profile full` 且 19 个 `FULL_REQUIRED_BLOCKS` 齐全、列表计数一致可输出施工放行语义 `build_allowed`；缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE`；任一专项 `health_ok=false` 阻断 build；独立 CLI 必须显式传 `--save-id/--run-id/--synthetic/--revision`。 [工具: validate_snapshot_schema.py][工具: run_audit.py] | `service_coverage` 人口缺失或大于 0 且无需求点判 `DATA_MISSING`、`ok=false`、`health_ok=false` 阻断，不得套 BOOTSTRAP；`allow-legacy` 仅诊断，不作正式审计/施工依据；economy_mode/unlock_all 不在 `/state`，须人工确认画像。 |

- **站点与地块接入**：1.7.0f1 阻止站位与现有道路/步道连接冲突，并阻止新建筑、道路、步道接到现有站点所挡的位置。沿街分区调整后核格网、真正生成的建筑、其接入以及站点停靠路径。 [官方补丁]
- **分区边界与表面**：道路靠地图边界误生分区格及缺 DLC 时区划信息视图报错已修复；地块可用性、道路两侧格网和已购范围仍需实景确认。分区地块升级可能重置玩家编辑的地块自有地表，外观不能充当用地、绿地或慢行连接证据。 [官方补丁 Bug fixes、Visual]
- **公园与商业休闲**：1.7.0f1 原版 Parks & Recreation 解锁提前到里程碑 2。公园实体、访客容量、休闲吸引力、游客吸引力与服务几何覆盖应分别核；Park Districts 是扩展能力，确认存档可用后方可作为分区接口。 [官方补丁；本机百科: Leisure、Park Districts]

### 1.1 数据分层速查（直接可观测 / 脚本派生 / 盲区）

| 层级 | 本册涉及项 | 使用规则 |
|---|---|---|
| 直接可观测（source_direct） | `cs2_zoning` 格数/占用；`cs2_demand` 分项需求；`cs2_gridmap` 地价、污染和噪声栅格；`cs2_labor` 就业、失业、无家可归和年龄结构；`cs2_traffic` 流畅度、流量和瓶颈；建筑及站点资产和坐标 | 保留源字段和观测时段，使用同身份证据。 |
| 脚本派生（indirect） | `check_service_coverage.py` 覆盖率/盲区网格/`health_ok`；`audit_city_systems.py` 的 `tia_admission`/学校饱和度/电力水垃圾负载；`city_growth_check.py` 高租金与公用负载分级；`forecast_trends.py` 前馈击穿与冷却；`find_buildable_zone.py` `terrain_grades`/候选 | 必须引用脚本输出及同次身份（`save_id`/`run_id`/`synthetic`/`revision`）；派生指标缺失或不可判定时标盲区，不按 0 或默认绿灯。 |
| 盲区（blind） | v/c、排队米数与延误、车道数与限速、风向/污染源类型位置、分区多边形/单户地块几何、逐户入住率/户数/容量/租金/利润、企业租金/利润/投诉、地价来源标注、经济模式/全解锁、曲线道路几何 `ENDPOINTS_ONLY` | 统一输出 `status:"UNOBSERVABLE_MANUAL_CHECK"` + `manual_check_hint`；由人类查看对应游戏面板或 2D/截图确认并留证；在确认前 TIA 相关缺项一律 DENY。候选桥对过表后，风向、污染源、入住、企业与租金、模式和道路曲线可由读数回答，以真值表 §2.4 为准。 |
| 不可作精确计算的现场量 | 平均通勤分钟、VMT/VHT、置换人数、居民个体步行路径、单企业承受租金阈值 | 仅以交通压力代理（`traffic`）、覆盖/屏障人工复核、租金/投诉/无家可归信号与提案卡定性检查项表达，不伪造数值或模型输出。 |

## 2. 核验依据与来源索引

- 本机百科 `roadzones`、`zonedensities`、`commercialzones`、`landvalue`、`buildinglevels`、`leisure` 与 `parkdistricts`。原版和扩展影响见本册 §1。
- 分区、生活圈与交通影响的外部资料见 [用地与 TIA 阅读笔记](../standards/reading-notes/05-landuse-housing-tia.md) 和 [用地和住房论文](../papers/reading-notes/05-landuse-housing-commuting.md)。外部税制与旅游住房研究见 [转换卡 §6.2](../standards/CS2_CONVERSION_MAP.md)。游戏可观察酒店和住宿供给，当前版本没有可调的独立短租资产、住宅转短租入口或租期设置。
- **判定层级**：地块面积、服务半径、商业和道路标准的外部数字保留在档案。项目几何覆盖、TIA、坡度与时序输入按已锁工具，不能替代原版实际容量或表征。

### 2.1 读表与引用规则

- 原文条款只证明“思想/概念出处”，不自动等于 CS2 硬规则：表格“定性”列为“参考概念”或“概念参考”的内容只能进入提案卡定性检查、联审触发或规划说明；只有“工具 T4”项可进入 `audit_city_systems.py`/`check_service_coverage.py`/`find_buildable_zone.py`/`forecast_trends.py`/`city_growth_check.py` 的硬判定。
- 原文用词为“不宜大于/宜/不应大于”的间距/半径/规模，在手册中必须按转换卡定性标注；本册只有 `check_service_coverage.py RULES_M` 的覆盖半径、`audit_city_systems.py` 的 TIA 常量与阈值、`find_buildable_zone.py` 的坡度/过滤阈值、`forecast_trends.py`/`city_growth_check.py` 的阈值属于工具 T4 硬口径，不得把工具阈值回写成国标条文。
- 涉及扫描表格与 HTML 内嵌图表的证据定位见 §2 指向的阅读笔记；游戏内几何与承载验收不依赖未核图表。
- 任何新增/修订标准、论文、脚本常量或手册条款，必须先更新阅读笔记与 `CS2_CONVERSION_MAP.md` 转换卡，再由独立 `redteam-auditor` 五维复核；变更未重新复核前不得恢复施工放行（须重新五维审计并封板）。

## 3. TIA 与增长时序

### 3.1 TIA 施工前硬门禁（工具 T4，非国标原文）

- 权威常量来自 `scripts/audit_city_systems.py`：`TIA_DEFAULT_MAX_BLOCKS=2`、`TIA_DEFAULT_WARN_PCT=0.10`、`TIA_DEFAULT_HARD_PCT=0.15`、`TIA_DEFAULT_BOOTSTRAP_MAX_POP=1200`、`TIA_DEFAULT_MAX_VC=0.85`。该组常量是项目工具 T4 施工前判定，不得写成 CJJ/T 141-2010 或 GB 50180-2018 的条文。 [工具:T4: audit_city_systems.py]
- 方案证据按 [施工前 TIA 准入](../tia-admission.md) 独立提交。高密住宅填写 `housing.blocks`、`housing.population`、`housing.population_increment` 和人口证据。现有人口取同次 `city_overview.population`。新增人口为同存档、同轮次、同 revision 和同方案经人工核实的预计新增入住人数，提交估算依据和引用。住宅套数、可容纳户数及异档台账均不能直接作为新增人数。全部适用方案都填写受影响路口清单与逐点观察。缺失或非法即 `DENY`。 [工具:T4: audit_city_systems.py]
- 条件一（街坊）：`blocks ≤2` 个完整街坊；缺失/非法/超限分别判 `TIA_BLOCKS_MISSING`/`TIA_BLOCKS_INVALID`/`TIA_BLOCKS_EXCEEDED`；完整街坊以支路/边界围合的整块可开发街坊人工/2D 确认，不得把碎片或跨路地块凑算。清点参照：一个居住街坊约 2–4 hm²（约 312–625 格²，方形约 18×18 至 25×25 格），道路围合块明显更大时交市长确认按几个街坊计（标准参考: GB 50180-2018 2.0.5）。 [工具:T4: audit_city_systems.py]
- 条件二（人口增量）：现有人口 >0 时，`新增人口 ≤现有人口 10%` 为常规；`>10%` 且 `≤15%` 记 warning（警戒带 `TIA_POPULATION_INCREMENT_ABOVE_10PCT`）并要求同步扩容学校/水电/垃圾；`>15%` 判 `TIA_POPULATION_INCREMENT_EXCEEDED`；缺失、非正数等分别判 `TIA_POPULATION_UNKNOWN`/`TIA_POPULATION_INVALID`/`TIA_INCREMENT_MISSING`/`TIA_INCREMENT_NONPOSITIVE`。 [工具:T4: audit_city_systems.py]
- 条件三（v/c 人工确认）：逐个受影响路口提交 `observations`，人工核实的 v/c 均须在 `[0, 0.85]` 内。填最差进口道的值，不填全路口平均；任一进口的排队清不掉，数值达标也不按通过报（标准参考: CJJ/T 141-2010 附录 B 表 B.0.1 及其条文说明，延误与饱和度不一致时以延误为准）。路口范围除出入口和相邻路口外，把附近已知瓶颈（`traffic.bottlenecks`、堵塞图标处）一并列入；地标、枢纽等大项目再向外扩到下一条主干路（标准参考: CJJ/T 141-2010 6.1.4；外扩一档为项目口径）。游戏不提供 v/c，拿不到可信证据时按 `docs/tia-admission.md` 的路口通畅核实办：路口本体和相连道路路口端显示指数 ≥50、驶入方向 ≥25（低于 50 须逐进口看排队），无堵塞图标和锁死，有车路口间隔至少 1 游戏日取两次样，市长逐路口签字，开通后复测。它只说明当前不堵。两种证据都没有则记 `UNOBSERVABLE_MANUAL_CHECK` 并维持 `DENY`。`flowPercent` 用于交通状态诊断。 [工具 T4: audit_city_systems.py][人工接管]
- 0 人口 bootstrap：仅 `population = 0` 走固定上限 `TIA_DEFAULT_BOOTSTRAP_MAX_POP=1200`（>1200 判 `TIA_BOOTSTRAP_INCREMENT_EXCEEDED`），不机械套 10%–15%=0；但**仍强制 ≤2 完整街坊和逐路口证据**，不是免检；负数人口先判非法。 [工具:T4: audit_city_systems.py]
- 1–5000 人阶段不套 bootstrap：现有人口 1–5000 仍执行 10%–15% 分期上限（进入警戒带需同步扩容）；不得把 1200 当整段冷启动期免检额度。 [工具:T4: audit_city_systems.py]
- 合并评价：同一时期开工、出入口相近或共用的多张工单，可以合在一起看对路口的影响，受影响路口取并集，每张工单都提交并集内全部路口的证据。v/c 仍填人工核实的现状值，不自行推算建成后的数值；拿不到就做路口通畅核实，并在提案里写明几张工单的影响会叠加。前一张建成后先复测这些路口，再放行下一张。每张工单的街坊数和人口上限仍分别按 TIA 门禁算；明显是把一个片区拆成几单来避开上限的，报市长定。 [标准参考: CJJ/T 141-2010 5.0.6，原文为“可”合并；取证与先后次序为项目口径]
- 适用的零散工单取得同工单、同方案和同存档版本的 `ALLOW` 回执后提交审批；总规先批准，落高密等步骤前再取回执。`DENY` 时按原因调整批次、用地或设施再评估；`NOT_APPLICABLE` 仅限不触发的方案。新片区总规、高密开发、滨水、拆改仍须人类市长 T0 审批。 [工具:T4: audit_city_systems.py][人工接管]
- **项目复评**：调整出入口、公交、慢行、停车或批次后，应在同一方案身份与存档版本复验受影响路口。开通后每批各测一次，先看本批分区格是否大部分已长成建筑；长成不足时只记阶段值，下一批放行前再测。现实标准以使用功能基本实现的年份为评价年，例如住宅入住率约 70%，并要求分期项目逐期评价（标准参考: CJJ/T 141-2010 6.2.2 条文说明、6.2.4）；`occupied` 是占用格，不等于入住率，不设门槛。外部交通影响评价条文见 §2 的档案链接。

### 3.2 搬家潮告警、冷却与盲区纪律

- **事后搬家潮监测**：按施工批次对照人工留证的同存档实际入住人口与基线人口，项目预警为达到 `max(1200, 20% × 基线人口)`，危机为达到 `max(2400, 35% × 基线人口)`。达到预警先缩小下一批并复核学校、诊所、公交，达到危机则暂停批量高密开发并核水电、学校和垃圾能力。`logs/city-log.md` 仍按工单记录 `residential_added=N`，须注明单位及批次；历史套数、未知单位记录或其他存档的记录无法证明实际入住人数。缺可比人口与迁入证据时标 `UNOBSERVABLE_MANUAL_CHECK`。施工前人口、街坊和路口准入独立按 §3.1 判定。 [工具:T4: audit_city_systems.py][人工接管]
- **分期开发**：施工前按 §3.1 核高密方案人口条件。施工后以同存档、同批次的人口与服务承载证据决定下一批规模。`PHASED_ZONING_SUGGESTION` 仅在旧格式诊断中出现，正式体检按 §3.2 走人工批次复核。 [工具 T4: audit_city_systems.py]
- 干预冷却（防震荡）：`forecast_trends.py` 默认 `tax_fare` 2 月（影响 cash、land_value_index、high_rent_pct）、`transit_grade` 3 月（影响 land_value_index、high_rent_pct）、`school` 6 月（影响 elementary_saturation_pct）；冷却期内受影响指标标 `IN_COOLDOWN`、`rollback_blocked=true`，禁止因短期阵痛反向微调或误判回滚；T1 存亡红线（cash/电力/水/垃圾/污染等）输出 `T1_REDLINE_OVERRIDE` 立即处置。 [工具:T4: forecast_trends.py]
- 前馈优先：时序击穿阈值 `land_value_index≥150`、`high_rent_pct≥35%`、`elementary_saturation_pct≥100%`、`power_reserve_pct≤20%`、`water_reserve_pct≤20%`、`garbage_load_pct≥95%`、有限模式的 `cash≤0` 优先响应；`city_growth_check.py` 的高租金风险（`rent_burden ≥35%` 或投诉 `≥5`）与公用负载 ≥80%/≥85%/≥95% 用于决定是否先扩容再分区。 [工具:T4: forecast_trends.py][工具:T4: city_growth_check.py]
- 盲区纪律：`[当前盲区/人工盯面板]` 项统一输出 `status:"UNOBSERVABLE_MANUAL_CHECK"` 并附 `manual_check_hint`，严禁按 `0` 报正常/绿灯。本册涉及盲区至少包括：v/c/排队米数/车道数/限速（`cs2_traffic` 只有 `flowPercent`、volume、bottlenecks；`flowPercent` 只表征交通流畅状态，不换算 v/c）；风向/污染源类型与位置；分区多边形/单户地块几何；逐户入住率/户数/容量/租金/利润；企业租金/利润/投诉；地价网格来源标注；经济模式/全解锁；道路曲线几何 `ENDPOINTS_ONLY` 时不得弦线绿灯、须人工截图确认 `road_centerline_geometry`。 [工具: source_contract.py][人工接管]

### 3.3 施工前判定顺序与留痕（缺一步即停）

1. 身份与模式：确认 `save_id`/`run_id`/`synthetic`/`revision` 完整且 current 审计同 revision；确认 `finite`/`unlimited` 画像已锁定；模式未知不出分区建议。 [工具: detect_game_mode.py][工具: run_audit.py]
2. 选址过滤：snapshot-analyst 采数并跑 `find_buildable_zone.py` 与 full 体检；05 只读摘要，仅用 `candidates`（≤6% 核心平地）或经 T0 批准的 `terrace_candidates`（低密顺坡、最短边 ≥320 m、z_layer/保留走廊复核）；缺 elevation 报错不绿灯；地形平整/海岸/水坝由人类手操。 [工具: find_buildable_zone.py][人工接管]
3. 覆盖与红线：先看 `check_service_coverage.py` 盲区/`health_ok` 与 09 污染/噪声/水/生态红线；`BOOTSTRAP` 仅在已核实人口为 0 且无需求点时返回 NOT_APPLICABLE，不是 100% 覆盖；盲区未清不得扩大住宅；T1 红线未清零不进入施工项。 [工具: check_service_coverage.py][工具: audit_city_systems.py]
4. TIA：按 3.1 确定方案类型与范围，由 `snapshot-analyst` 生成 `--tia-only` 回执。适用的零散工单 `ALLOW` 才能提交审批，总规在落高密等步骤前取得即可；`DENY` 按违反项调整并重跑。 [工具: audit_city_systems.py]
5. 人工盲区留证：按 [施工前 TIA 准入](../tia-admission.md) 提交受影响路口的 v/c 和可核来源，或市长签字的路口通畅核实。确认地价、租金、污染源及风向等盲区；道路只有端点时须人工截图并单独确认 `road_centerline_geometry`。 [人工接管][工具: source_contract.py]
6. T0 审批与派单：05 出 ≤20 行提案卡并给 2 个备选（若涉重大项）；人类市长批准新片区总规、任何高密住宅、滨水/绿地/拆改/台地改造与美学红线；主控按 T0–T5 仲裁；未批只出方案图/报告。 [人工接管]
7. 施工留痕：批准后由 `builder-ops` 取得含 revision 的工单锁、确认暂停及滚动基准档。支持预演的步骤须记录预演实际覆盖范围；必须预演但工具不支持时转人工接管。无预演参数的步骤仅在批准工单明确允许该步免预演时执行。先路后楼，Phase A 回读真实道路与路肩，Phase B 再挂建筑与划区。状态不明立即停工，满两次失败熔断；退出时释放锁。 [工具: work_order_lock.py][人工接管]
8. 复测与回滚：snapshot 复跑覆盖/系统/路网/时序脚本，carto 出 2D 图并刷新驾驶舱；记录 `logs/city-log.md`（含 `residential_added=N`）与 `logs/spatial-registry.json`；若服务盲区未清、TIA 不再 ALLOW 或搬家潮红灯，则拆小批次/调整配套，恶化时回滚对应基准槽。 [工具: run_audit.py][人工接管]

### 3.4 需求信号、实际住房供给与租金压力

- **分开读入户意愿、建造信号和已占用空间。** 锁定 `cs2_demand` 把 `residential.householdDemand`、各密度的 `buildingDemand` 与 `factors` 分列；其中 `buildingDemand` 是内部刻度、`factors` 是带符号的原始贡献，`commercial.companyDemand` 可超过建筑需求量程。指标仅在模拟运行时刷新，不能将同一暂停存档的读回变化解释为新需求。核 `cs2_zoning.byZone.{cells,occupied,empty}` 以及实际建筑资产、临路和市政。占用格不等于入住户数；`cs2_inspect` 的租户摘要也不提供全楼容量或逐户租金账单。 [锁定 `RequestHandlers.cs`、`RequestHandlers.Perception.cs`]
- **区分需求错配和建不出来。** 若已有同密度空地，但逐点核实没有 Road Zones 格网、真实入口或基础市政，先修建造条件，不能把空地当现货。若已有同密度、可建且已长成的供给，仍无新增入住或该密度因素回落，比较 `householdDemand`、其他密度和 `labor.jobs.freeByEducation`；就业错配或户型需求变化比新增更多同类分区更值得先验证。官方 Economy 2.0 将住宅密度需求与家庭规模和财力联系起来，具体游客/商业需求另看 1.7 改动与当前店铺顾客、供给端。 [Paradox Economy 2.0 Part 1](https://www.paradoxinteractive.com/games/cities-skylines-ii/news/dev-diary-economy-part-one)
- **高租金先分情形再处理。** 需求高而同档可建空格少，补分区和接路；同档空格充足、房子也在长，问题多在收入和岗位，转 06/11；需求低、房子空着，不再加住宅。分法借自美国都市区按房价与最低可盈利建造成本之比划的三类市场，游戏没有建造成本字段，这里属类比。 [论文发现: Glaeser 2018 J Econ Perspect，工作稿]
- **把地价、租金与支付压力拆开。** 本机百科的建筑等级与租金用于维护及升级，地价与已利用服务有关；开发日志也将高租金投诉与家庭收入联系起来。若同区域地价上升但特定建筑没有投诉，不能按地价判断该户已付不起；若地价近似持平而高租金通知、失业或无家可归持续增加，应对照有证据的收入/就业与实际住房供给。按同一区域、密度和建筑阶段对照，投诉只计可核通知及范围；无逐户租金/入住率时写 `UNOBSERVABLE_MANUAL_CHECK`。看治污、建校或修路对地价有没有作用，只比同一片区前后并排除同期其他工程，不拿市中心和郊区横比；美国县级数据里，横截面比较的结果时强时弱，有时方向相反（论文发现: Chay 2004 MIT 工作论文）。现行工具仅可评估已有分类税率，外部住房或短租政策见档案。 [本机百科 Building Levels、Land Value；Paradox Economy 2.0 Part 2](https://www.paradoxinteractive.com/games/cities-skylines-ii/news/dev-diary-economy-part-two)
- **增供试点用内外圈验收。** 新建较大住宅前后，比较 250 m（约 31 格）内与 250–600 m（约 31–75 格）的高租金通知变化；内圈相对没有好转，就不把继续增供当作有效措施。美国 11 个大城市低收入中心片区的市场价大型出租楼建成后，250 m 内租金相对外圈低 5%–7%，是相对趋势少涨，不是绝对下跌；样本放宽到所有收入片区后，效果与零无法区分。 [论文发现: Asquith 2023 Rev Econ Stat，2020 年工作稿]
- **先补后拆。** 拆连片住宅前，同片或邻片已长成的同档住宅宜至少能接住被拆住户的 50%；接不住就先建后拆并缩小批次。拆后高租金通知或 `homelessCitizens` 上升，停下一批。逐户去向和入住率读不到，由市长看面板确认；拆除总量的上限见 10。 [标准参考: 建科〔2021〕63号 第一条（三）（四），原文为就地就近安置率“不宜低于”][人工接管]
- **加密要同时列代价。** 提案写收益，也写租金、车流、污染暴露和设施承载四项。加密后高租金通知、交通瓶颈和居住区污染同时恶化，就暂停下一批，不因人口和税收上升算成功。一篇综述汇总 347 个估计：密度升高伴随工资上升、车行里程减少，也伴随租金和污染浓度上升、车速下降，租户可能净受损；样本以高收入国家为主。 [论文发现: Ahlfeldt 2019 J Urban Econ，录用稿]
- **学校与地价。** 只在确缺学位的片区补学校，方案并列学位缺口、维护费和高租金复测，并在同片预留可负担住宅；学位有富余时不以抬地价为由再建。百科只确认市民用得上的服务会抬高附近地价，没有给幅度；加州学区通过校舍债券后房价约升 6%，作者提醒不能外推到样本以外。 [本机百科: Land Value][论文发现: Cellini 2010 Q J Econ，2009 年工作稿]
- **先修现有供给，再评估分期 TIA。** 修格网、实际连接和基本服务后才评估一小批适配分区；若需高密、地标、枢纽或商业加密，按 §3.1 提交同工单的方案与全部受影响路口，逐点凭证维持 TIA 硬门禁。需求高、具备 DLC 特定资产、几何覆盖通过或地价好转均不能作准入替代。交 01/15 附路口、路向与影响范围，交 08 附住房批次与学位/设施缺口，交 06 附地价、实有供给与财政数据。改造后的复扫须记录游戏时段、分区/建筑实际完成状态、同口径需求因素与住房/商业变化，适用 TIA 回执保持可核。

## 4. 边界与排除清单（seen / excluded_non_cs2，不进入手册规则）

> 下列内容在原文或阅读笔记中见过（seen），但按 `COLLATION_RULES.md` §7–§8 标为 `excluded_non_cs2` 或仅留离线笔记；本手册正文不将其作为规则、硬阈值或伪实测值。

| 来源 | 已读但排除/降级的现实内容 | 本手册处理 |
|---|---|---|
| GB 50137-2011 | 8 大类/35 中类/44 小类完整编码与含义、气候区划指标与统计口径、人均建设用地/人均居住/交通/绿地 m²/人、用地结构百分比、图纸比例与面积精度、现状人均双因子控制表 | 仅保留大类概念映射与紧凑发展思想；全部精确比例/人均值不进入规则 |
| GB 50180-2018 | 日照与间距、容积率、建筑/绿地率、限高、各级公园最小面积、人均绿地、宽度、班级/床位/座位规模、停车配建、附录 A 面积计算等 | 保留分级组织设施、真实步行可达与先设施后住宅的概念；几何筛查按脚本，容量用可核的游戏证据；街坊规模（2.0.5）、道路间距（6.0.2）和零售半径（附录 C）只作标准参考 |
| GB/T 51328-2018 | 设计速度/服务交通量 pcu/h、红线断面与车道宽度、立交用地 hm²、轨道与场站控制边界及用地 m²/标台、枢纽集散面积、出行分担率、通勤分钟/时耗、车速低限、人均 m²/人、路网密度 km/km²、四步法调查与模型公式、评价年限推算 | 仅保留 TOD/公交/慢行/货运隔离/停车配建概念与工具半径换算；全部工程数值与统计口径排除 |
| CJJ/T 141-2010 | T01–T11 中类/小类强制代码字段、附录A报告模板、高峰出行率参考表（人次/户、人次/百 m²等）、信号交叉口延误秒数完整分级表、信号周期上限、无信号/环岛/长路段/交织区 pcu/h 流量与密度阈值、公交剩余容量公式、法定报审/选址阶段行政程序 | 仅保留“新生成+背景叠加、显著影响、改善复评、分类概念、评价范围/分期理念”与工具 T4 硬门禁；0.85 是该行业标准表 B.0.1 的 D/E 级分界，不是放行绿灯；5.0.6 合并评价、6.1.4 纳入瓶颈、6.2.4 逐期评价和 8.0.5 的 70% 载客率作标准参考；其余阈值表与公式全部排除 |
| TD/T 1065-2021 | 国土空间规划成果图件清单与许可行政程序、BIM/CIM/自动化审查/公众参与操作流程、建筑退线/立面/檐口/第五立面/色彩材质具体导则、设计负面清单条文、风景道/滨海慢行道/生态修复景观细部 | 全篇无定量阈值；仅保留高密住宅外部形态、公共空间/慢行、地标先审形态等定性审查语句，不推导任何格数/限高/退界数值 |
| 自然资发〔2023〕234号 | 24 一级/113 二级/140 三级分类完整编码与含义、耕地/园地/林地/草地/湿地/农业设施细分、用海用岛/其他土地细分、三调/三大类/湿地对照附录、地下空间 UG 码与地下管廊/人防分类、审批/出让/确权行政程序、沟渠田坎调查宽度标准 | 仅保留居住分档、社区服务与教育设施归属、工业仓储污染分级、混合利用/地上地下复合、留白用地概念；编码、用海、调查与审批细节全部排除 |
| TOD 住房与商业保护案例 | 现实租赁、土地和援助工具 | 案例证据和适用范围见 [用地和住房论文](../papers/reading-notes/05-landuse-housing-commuting.md)；游戏复核住房和商业供给、地价栅格、实际停车与装卸。 |
| 论文 #24/#25/#26/#45 | #24 FCA 公式与站点可达性阈值、同街道办二值邻近度、通勤分钟回归系数、人口密度分组、OLS/VIF 细节；#25 VMT/VHT 弹性系数、优势百分比、区域最优可达性半径、包容性住房比例与密度奖励、案例城市；#26 四步法/活动链/微模拟/ABM 模型公式与模型清单、20 年不确定性百分比、可达性测度公式；#45 Landsat/ISODATA 遥感流程、NCI/GMI/Moran's I 引力与空间自相关公式、相关系数、方式比例、通勤分钟、35 城排名 | 仅保留各自概念思想（职住就近+可负担+技能匹配；就业可达性优先与零售互补；LUTI 概念闭环与不确定性→分期/回滚；连片紧凑+公交/路网供给）；全部系数、公式、样本比例与排名不进手册/脚本阈值 |
| 旧手册误挂与已移除指标 | 职住比、地价防火墙宽度、小地块比例、福利设施配比，以及把 1200 当作冷启动通用免检 | 按职住和技能匹配、实际地价变化及可负担供给联审；高租金/租金负担以 `city_growth_check.py` 当前输入与阈值为准；1200 仅为零人口高密 TIA 增量上限 |
| 无 CS2 字段的现实物理/工程量 | 工程构造与设备施工细节、声环境 dB(A) 直判、人均用水 L/(人·d)、消防水压/管道埋深/配筋等无字段物理量（分属其他分册的排除项） | 一律 `excluded_non_cs2`，不进入本册正文或硬阈值；只能转成服务覆盖/缓冲距离/人工面板核验概念 |

## 5. 提案卡字段与跨局联动

### 5.1 05 提案卡字段（≤20 行）

- `[依据]` 本分册条款、工具脚本与数据摘要（含 identity：`save_id`/`run_id`/`synthetic`/`revision`）；引用条款与脚本名，不粘贴原始大 JSON。 [工具: run_audit.py]
- `[现状]` 现有人口与需求信号（`demand` 分项、`labor` 就业/教育/失业/无家可归）、TIA 类型与逐路口证据摘要、服务覆盖盲区与 `BOOTSTRAP`/`DATA_MISSING` 状态、小地块/入住/租金/地价信号（缺失标 `UNOBSERVABLE_MANUAL_CHECK`）、片区职住与技能匹配定性判断。 [工具: check_service_coverage.py][工具: audit_city_systems.py][人工接管]
- `[提案]` 候选坐标框/质心（`find_buildable_zone.py` 的 `candidates`/`terrace_candidates`，说明核心平地或低密台地）、分区类型与数量、预期密度和地块配置、公共设施、实施批次及适用 TIA 证据。 [工具: find_buildable_zone.py][人工接管]
- `[冲突仲裁]` 冲突 T 级（T0–T5 裁决及依据）与受影响分册；`[风险/审批]` 列出 T0 人类市长审批项（新片区总规/任何高密住宅/滨水/绿地/拆改/地形平整）、`[人工接管]` 项与 `UNOBSERVABLE_MANUAL_CHECK` 项；未批不出施工单，不自行扩大范围。 [人工接管]
- 提案直接标项目实际用途、批准类别、TIA 适用性和运营设施需求。
- 施工与回执：主控核对适用的 TIA `ALLOW`、同轮 full 体检及 T0 批准后派 `builder-ops`。后者核对相同证据并持 `work-order.lock` 原子施工。builder 回执 ≤15 行须含 `wo_id`、`revision`、分区完成数量/位置、`residential_added=N`、小地块/同步设施实际完成项、失败重试与熔断状态、已更新 `logs/city-log.md`/`logs/spatial-registry.json`；主控据回执复测。 [工具: work_order_lock.py][人工接管]

### 5.2 跨局联动（命中触发条件才唤醒对应局）

| 联动局 | 触发条件 | 05 输出/联审要求 | 溯源 |
|---|---|---|---|
| 01 路网 | 新增住宅/商业/就业分区使人口或岗位增量上升；周边关键交叉口 v/c 接近或超过 0.85；候选地需接主次干路/桥梁/新匝道；TIA 街坊边界与道路围合冲突 | 05 输出坐标框、完整街坊数、新增人口、v/c 人工证据与分期；01 用 `audit_road_hierarchy.py` 复核路网容量/开口/过境剥离；路口证据不齐 TIA DENY，不得开工 | [工具: audit_road_hierarchy.py][人工接管] |
| 02 轨交与公交 | TOD、加密或查出公交/轨道覆盖与接驳缺口 | 05 给住房和设施预留，02 先核站点平面距离、候车和线路运行，再查道路/铁路/水体等步行屏障。加密前多时段看出入口 200–500 m（25–62.5 格）内各线 `usage`，已超 70% 的在提案里并列加车或加线方案供市长比选（标准参考: CJJ/T 141-2010 8.0.4、8.0.5；不进 TIA 判定，不作划区前置条件，运营诊断按 02 册） | [工具: audit_multimodal_transit.py][工具: check_service_coverage.py] |
| 06 经济与财政（含 05 住房联动） | 地价与有源可核的租金告警；`finite` 现金及运营费用承压 | 05 比较同口径地价栅格及住宅、商业供给；如涉及税率，由 06 核对应的住宅、商业、工业或办公大类、完整影响对象及收支。租金和企业利润须另有证据。 | [工具 T4: forecast_trends.py; city_growth_check.py][06 分册] |
| 07 市政生命线 | 任一住宅/工业/商业新增分区；水/电/污水/垃圾负载 ≥80% 扩容、≥85% 高风险、≥95% 临界；冬季备用 <20% 或 40 MW 低压瓶颈未解 | 05 缩小批次/推迟分区并把水电垃圾扩容列入同步清单；07 用 `audit_city_systems.py`/`city_growth_check.py` 确认容量与冗余；07 判临界时 05 不得新增住宅/工业分区 | [工具: audit_city_systems.py][工具: city_growth_check.py] |
| 08 公共服务（含 05 福利兜底联动） | 新增住宅批次带来学位压力（`elementary_saturation_pct≥100%` 前馈触发、学校干预 6 月冷却）；15 分钟小学/诊所/公园/公交盲区；`homelessCitizens`/`homelessnessRate` 上升且高租金/低福祉并存需福利/收容兜底 | 05 分区前预留学校/诊所/公园/公交/福利兜底用地并分期同步；08 用 `check_service_coverage.py`/`audit_city_systems.py` 确认覆盖盲区清零与 capacity；盲区未清或 `health_ok=false` 不得扩大住宅；覆盖 <70% critical、70–90% warn、≥90% ok，BOOTSTRAP 不算 100% 覆盖 | [工具: check_service_coverage.py][工具: forecast_trends.py] |
| 09 生态与韧性 | 候选地涉及坡度 6%–12%/>12%、水域/海岸、污染或噪声缓冲（按 09 工具 `POLLUTION_BUFFER`/`NOISE_BUFFER` 米÷8=格）、取水口/含水层/沃土/渔场、通风廊道、滨水留白、风向未知（保守 1000 m=125 格） | 05 仅用通过过滤的核心平地/低密台地候选，>12% 不划建设用地；09 用 `find_buildable_zone.py`/`audit_city_systems.py` 判污染/噪声/水/生态红线；T1 红线未清零不得进入提案卡施工项 | [工具: find_buildable_zone.py][人工接管] |
| 10 形态政策与性能 | 滨水退界、视线通廊、留白或外部形态有变化；涉及地标、大型公建、高密住宅或重卡与燃油禁行政策 | 05 给符合地形和留白约束的分区方案，10 核天际线、风貌、政策组合与性能。需人类审批的事项按 T0 执行；分类税率与财政影响走 06。 | [工具: run_audit.py][人工接管] |
| 11 产业与资源 | 拟新增/调整工业、办公、仓储或专门化产业（农/林/矿/油/渔）分区；新增就业与本地劳动力教育/技能不匹配；供应链/资源枯竭压力影响就业用地 | 05 给职住平衡/就业优先与可负担住房靠近岗位的联审意见；11 复核产业用地需求、资源/供应链与就业类型；新增工业不得挤占生活圈设施或压穿污染红线，09/10 联审污染与缓冲 | [机制: cities2-kb][工具: run_audit.py] |
| 12 旅游与休闲 | 新增或调整酒店经营用地、景点或休闲设施，或规划其周边住房和商业增量 | 05 对照 `landValue` 栅格与实际住宅、商业供给；12 核酒店位置、访客与容量面板及公交接入。缺容量证据标 `UNOBSERVABLE_MANUAL_CHECK`。 | [工具: cs2_gridmap][人工接管] |
| 15 交通组织与车道 | TIA 受影响路口、车流与瓶颈、客货混行 | 05 给受影响全路口清单及分期；15 核信号、转向、慢行与车道方案，改造后对照 `traffic`、逐路口观察和 TIA 证据复测 | [工具: audit_road_hierarchy.py][人工接管] |

## 6. Anti-Patterns（严禁→连锁后果→正确替代）

| 严禁 | 连锁后果 | 正确替代 | 溯源 |
|---|---|---|---|
| 在 >12% 生态护坡划住宅/商业或削山整平 | 切坡/滑坡/排水破坏与生态红线，T1 安全风险 | 保留生态与排水廊道，改选 ≤6% 核心平地或经批准的 6%–12% 顺坡低密台地 | [工具:T4: find_buildable_zone.py][人工接管] |
| 只看候选地平均坡度或把 6%–12% 台地划高密塔楼 | 局部陡坡失稳、遮挡/排水冲突，台地承载被击穿 | 逐格坡度校验，仅用 `terrace_candidates`（`low_density_only`、最短边 ≥320 m）+ `z_layer` 与保留走廊复核 + T0 审批 | [工具:T4: find_buildable_zone.py][人工接管] |
| 一次高密划区 >2 个完整街坊、新增人口 >15%，或把 1200 当 1–5000 人通用免检 | 搬家潮、学位/水电/垃圾击穿、死亡潮与财政恶化 | 单次 ≤2 街坊、10%–15% 分期；1200 是高密 TIA 的零人口上限，也是独立事后预警公式的最小值；同步扩容并按期复测 | [工具:T4: audit_city_systems.py][人工接管] |
| 用缺失/未确认 v/c 或 `flowPercent` 冒充 v/c 放行 | TIA 假绿灯、路口过饱和溢出，后续拆改代价高 | 逐个路口核实 v/c 并留原始面板证据，或做路口通畅核实；缺证标 `UNOBSERVABLE_MANUAL_CHECK` 且 `DENY`；`flowPercent` 只作预警 | [工具:T4: audit_city_systems.py][人工接管] |
| 把事后 `max(1200,20%)`/`max(2400,35%)` 告警当 TIA 准入绿灯 | 先放行再报警，搬家潮/学位爆满已发生 | 先过 `tia_admission` 三条件（≤2 街坊、≤10%–15%、逐路口证据），事后按同存档、同批次的实际入住人口证据监测，按工单另记 `residential_added=N` | [工具:T4: audit_city_systems.py] |
| 将已核实零人口、无需求点的 `NOT_APPLICABLE/BOOTSTRAP` 当作 100% 覆盖，或人口缺失或大于 0 却无需求点误套 BOOTSTRAP 放行 | 先住人后补学校/诊所，或数据缺失被伪装成白纸放行，服务盲区与福祉恶化 | 仅在已核实人口为 0 且无需求点时才 `BOOTSTRAP/NOT_APPLICABLE`（不伪造 100% 覆盖）；人口缺失或大于 0 却无需求点判 `DATA_MISSING`、`health_ok=false` 阻断，先补采/查面板；首批入住后立即重跑覆盖 | [工具:T4: check_service_coverage.py] |
| 大面积只供同一高价值大地块，或以拆公园处理无家可归 | 可负担住房和公共空间减少 | 按地价、可负担住房的实际供给与就业变化调整地块；保护公共空间，联动福利与接驳 | [机制: cities2-kb Economy 2.0][人工接管] |
| 把隔离带当作地价或污染阻断保证 | 实际地价与出行可达变化未被验证 | 与同口径地价栅格、实际道路接入和公共服务做前后对比；工业缓冲归 09，不凭景观外观放行 | [工具: cs2_gridmap][人工接管] |
| 因为机场或干线噪声带地价低，就把高密或可负担住宅放进去 | 便宜地价可能正是噪声造成的，住户入住后持续受影响 | 先放对噪声不敏感的商业、工业或停车，住宅另选；噪声缓冲按 09。65 个机场噪声估计的汇总显示噪声越高房价越低，样本多在美国 | [论文发现: Wadud 2013 Asian Geogr，录用稿；本机百科 Noise Pollution 只说明噪声来自车辆、部分服务建筑等且会叠加，没有写对地价的影响] |
| 高租金或地价告警出现时继续压缩住宅供给 | 可负担供给不足，无家可归风险上升 | 核告警输入来源，比较地价栅格、住宅分区和实际长成的住宅。必要时分期补供给与服务；财政措施由 06 按相关大类税率及受影响对象评估。 | [工具 T4: city_growth_check.py][工具 T4: forecast_trends.py] |
| 以几何半径替代被高速、铁路或水体阻断的实际可达 | 学校、公园、诊所名义覆盖而实际走不到 | 截图核站口、过街和 `pathways`，复核公园资产、需求和实际服务容量。旧城不足时按承载控制增量 | [标准参考: GB 50180-2018 3.0.4（步行距离分级）、6.0.2（步行系统连续并接公交站）、5.0.1（旧区按设施承载定人口）][人工接管] |
| 只看需求条扩大住宅或商业 | 可能出现缺顾客/补货受阻/服务承载不足 | 联查 `demand` 分项、实际供给、岗位、访客、覆盖与适用的 TIA，分批复测 | [官方 1.7.0f1 商业需求说明][本机百科: Commercial Zones] |
| 把论文/案例报告系数或百分比写成 TIA/脚本阈值，或声称 CS2 直接测 v/c、VMT、通勤分钟 | 伪规则、假绿灯与不可复现结论，误导审批 | 只用本册工具 T4 常量；论文仅作概念参考；盲区输出 `UNOBSERVABLE_MANUAL_CHECK` + 人工面板/2D 证据 | [工具:T4: audit_city_systems.py][人工接管] |

## 7. 冷启动（0–5000 人口）

- 阶段判定：`check_service_coverage.py` 仅在已核实人口为 0 且无需求点时输出 `status=BOOTSTRAP`、`applicable=false`、`reason=NOT_APPLICABLE`（不得视为 100% 覆盖）；若人口缺失或大于 0 且无需求点则输出 `status=DATA_MISSING`、`reason=DEMAND_DATA_MISSING`、`ok=false`、`health_ok=false` 并阻断 `build_allowed`，不得误套 BOOTSTRAP。 [工具:T4: check_service_coverage.py]
- 覆盖工具给出开荒次序：先接路网、水电与污水，核垃圾清运，试种一小块低密住宅；首批入住后用实际建筑与设施位置重跑覆盖。 `baseline_suggestions` 为项目起步参考，施工设计用可用游戏资产和实际容量。
- 零人口高密住宅按 [施工前 TIA 准入](../tia-admission.md) 采用 bootstrap，仍核完整街坊与逐路口证据。低密首期开荒同样要核地形、公共服务和水电，TIA 适用性依方案触发项判断。
- 1–5000 人：高密住宅回到 10% 警戒、15% 硬上限；扩量分期同步补水电、学校、垃圾并记 `residential_added=N`。`max(1200,20%)`/`max(2400,35%)` 只作事后搬家潮告警。 [工具 T4: audit_city_systems.py]
- 冷启动同步留出实际就业设施与对外配送接续，联审 04/06/11。查看当前 `demand`、店铺顾客与货运接入后再扩商业。 [官方补丁；本机百科: Commercial Zones]
- 住房底线：首期低密街坊留出可负担小地块，核实际长出的建筑与租金，接就业、公交与公共服务。无家可归联动就业、供给和福利，保护已在用公园。 [机制: cities2-kb][人工接管]
- 人机接力要点：AI 侧只读摘要与脚本并出 ≤20 行提案卡；人类市长确认 `finite/unlimited` 模式与 `unlock_all` 画像（若未锁定）、看面板确认 v/c 与地价/污染源/风向盲区、手操不支持的地形/海岸/拆改、批准 T0 事项；施工只由 `builder-ops` 在单一写锁下执行，复测与恶化回滚槽由 snapshot/carto 支持。 [工具: detect_game_mode.py][工具: work_order_lock.py][人工接管]

### 7.1 冷启动阻断与处置速查

| 输出/阻断码 | 触发条件 | 处置 |
|---|---|---|
| `BOOTSTRAP`（`applicable=false`、`reason=NOT_APPLICABLE`） | 已核实人口为 0 且无需求点 | 先按开荒建议接入交通和市政，再用首批真实住宅需求重跑几何覆盖；分区或设施方案依适用性继续验证 TIA。 |
| `DATA_MISSING`（`reason=DEMAND_DATA_MISSING`、`ok=false`、`health_ok=false`） | 人口缺失或大于 0 且无需求点 | 不得套 BOOTSTRAP 放行；先补采人口/住宅需求点或人工查面板；`build_allowed` 保持阻断。 |
| `TIA_BOOTSTRAP_INCREMENT_EXCEEDED` | `population = 0` 且新增人口 >1200 | 缩小首期批次至 ≤1200，并仍满足 ≤2 完整街坊与逐路口证据；不得拆成多单规避分期审查。 |
| `TIA_POPULATION_INCREMENT_ABOVE_10PCT`（warning）/`TIA_POPULATION_INCREMENT_EXCEEDED` | 现有人口 >0，新增人口在 10%–15% 警戒带 / 超过 15% 硬上限 | 10%–15% 须同步扩容学校/水电/垃圾并复测；>15% 拒绝，拆小批次或推迟分区；1–5000 人同样执行。 |
| `TIA_BLOCKS_EXCEEDED`、`TIA_VC_UNCONFIRMED`/`TIA_OBSERVATIONS_INCOMPLETE`/`TIA_VC_EXCEEDED` | 单次 >2 完整街坊，或逐路口 v/c 缺少人工证据/超出 0.85（路口通畅核实的错误码见 TIA 准入文档） | 按适用项缩减街坊规模或复核受影响路口。现场证据缺失时保持 `DENY`。 |
| `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE`/专项 `health_ok=false` | full 体检缺块、自报 full 计数不一致或任一专项不健康 | 不出施工放行；补采缺失块/修覆盖或红线后在当前 revision 新 run 全量重扫；旧 revision 产物作废不得接力。 |

## 8. 来源说明与复核状态

- 本册引用的原文和读到的程度（按 `docs/standards/READING_LEDGER.json`；全读指有关章节全读，不含部分文献、附录和图表）：

| 类别 | 全读 | 选读 |
|---|---|---|
| 标准 | GB 50180-2018、GB 50137-2011、CJJ/T 141-2010、GB 55038-2025、TD/T 1065-2021、自然资发〔2023〕234号 | GB/T 51328-2018 |
| 法规与指南 | 城乡规划法（2019 修正）、建科〔2021〕63号、UN-Habitat 可持续街区五原则（2014，讨论稿） | UN-Habitat 城市监测框架（2022） |
| 论文 | Glynn 2021（预印本）、Duranton 2020（工作稿）、Heblich 2021、Chay 2004（工作论文）、Wadud 2013（录用稿） | Glaeser 2018（工作稿）、Baum-Snow 2024（预印本）、Asquith 2023（工作稿）、Ahlfeldt 2019（录用稿）、Cellini 2010（工作稿）；§4 所列 #5（UCLA 2021 学生项目报告）、#24 Zhao 2011、#25（2006 JAPA）、#26（2015 JTLU）、#45（2017 Sustainability） |

- GB 50180-2018、GB/T 51328-2018、TD/T 1065-2021 为 OCR 文本；GB 50180 表 3.0.4、4.0.4 已对照页面图，其他串行或缺值的表不作数值引用。
- 转换规则见 `docs/standards/COLLATION_RULES.md` §7–§8 与 `docs/standards/CS2_CONVERSION_MAP.md`；无法对应字段的标 `excluded_non_cs2` 或 `参考概念`。
- 工具依据：`audit_city_systems.py`、`check_service_coverage.py`、`find_buildable_zone.py`、`forecast_trends.py`、`city_growth_check.py`、`source_contract.py`、`run_audit.py`、`validate_snapshot_schema.py`；常量以当前脚本为准，不一致立即回写本册。
- 盲区人工校核：只引用面板或其他来源实际可核的数据。v/c 缺证又没有路口通畅核实时维持 TIA `DENY`；其余盲区按 §1.1 标记。
- 复核记录：2026-12-20 封板记录适用当时修订版；其后的五维复核与离线回归记录见总索引。
- **数据边界补充（`cs2_inspect`）**：逐实体 `cs2_inspect` 可读取部分租户/住户摘要（`renterCount`/`renters[]`/`employees`），但 list/快照仍无完整入住容量、入住率、总户数/总岗位；需同 revision 实体索引与人工核验，不得据此推断全城入住率/就业或报绿灯。
