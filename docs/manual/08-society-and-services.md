# 08 人力资本、福祉与公共服务（public-services-agent）

> 审核状态：**CS2 适配版（DRAFT / PENDING_REAUDIT）**。本稿只保留 CS2 原版真正模拟、可落到游戏面板/快照字段/`scripts/` 工具的机制；标准/论文只保留核心思想及已登记转换卡（`CS2_CONVERSION_MAP.md` §3–§6）的空间换算与概念。独立 `redteam-auditor` 五维复核 P0 清零前保持 DRAFT；`docs/manual/INDEX.md` 审核状态由主控维护。
> 尺度：**1 格 = 8 m；1 格² = 64 m²；1 hm² = 156.25 格²**；半径格数 = 米 ÷ 8。加载纪律：每次只加载本册 + `INDEX.md`，日常建城不主动检索 `docs/standards/` 与 `docs/papers/` 原文档案库。
> 标签：`[机制]` = 游戏真实机制/字段；`[工具/T4]` = 本仓脚本常量/阈值；`[标准参考]` / `[概念参考]` = 经转换卡的概念或空间换算，非游戏硬判据；`[人工接管]` = 需人工看面板/截图/审批；`UNOBSERVABLE_MANUAL_CHECK` = 无快照字段，必须人工查面板/截图，禁止按 0 或绿灯上报。
> 主责边界：本册主责**教育/科研、医疗/殡葬、福祉/幸福度、15 分钟公共服务覆盖、公园休闲容量、人口结构**。**公共安全/犯罪处置/消防/应急/避难归 13**（本册只保留低福祉→犯罪→福利兜底联动接口与敏感受体清单）；**邮政/电信/给排水/电力/垃圾清运处理归 07**；**旅游/酒店/景点/旅游吸引力/Park Adventures 归 12**（本册只保留居民日常公共公园覆盖、公园福祉与休闲容量）；污染/噪声/蓝绿/灾害风险归 09；税费/预算/贷款归 06；大尺度形态/地标审批/平台性能归 10。

## 0. 核心思想

- **人力资本是长链条**：教育路径（幼儿园→小学→中学→学院/大学）决定市民可胜任岗位与收入；高学历岗位需要完整教育链与足够受教育人口支撑；教育与高学历就业/医学研究（如已解锁科研类医疗设施）联动，单建大学或单建办公都不能自动匹配。[机制: cities2-kb:Education; 05 分册]
- **福祉是犯罪与宜居的上游**：医疗/健康、休闲/公园、福利兜底与降噪/邮政等共同影响居民福祉；低福祉叠加失业会提高犯罪概率，犯罪的次生成本又反噬福祉与地价，必须从上游补福祉而不是只靠加警察局。[机制: cities2-kb:Crime; Happiness; 13 分册]
- **公平不只看平均值**：服务可达要分“地理覆盖—容量与机会—社会经济可负担”三层；还要看中心/外围、边缘/低洼/工业交界与弱势片区，学校/医院/福利设施等敏感受体优先；几何覆盖只是底线，不是教育公平或医疗可达的全部。[论文: #49 Nanjing Education Equity 2018; #57 Shanghai Flooding EMS Equity 2025][概念参考]
- **15 分钟生活圈 = 服务簇完整度 + 多中心性**：15 分钟城市强调步行/骑行/公交 15 分钟可达基本需求（混合使用、服务邻近、紧凑步行友好、公交、绿地公共空间、本地就业、社会包容）；首要空间条件是**多中心性**与设施—住宅均衡，不是统一米数阈值。项目工具半径 300/500/1000 m = 37.5/62.5/125 格是落地代理，实际可达还要看 `pathways`/路网/屏障连通。[论文: #44 15-Minute Cities Review 2023][工具: check_service_coverage.py]
- **主客共享与公共性**：公园/休闲设施首先是居民日常休憩、社交、健康与福祉的公共基础设施，同时构成城市吸引力与旅游基础；不得为游客、商业、TOD 加密或地标建设挤压居民日常公园、学校、诊所与公共空间；旅游/酒店/景点本体规则归 12。[国标: GB 55014-2021; GB 51192-2016][概念参考]
- **生命周期与人口结构**：城市要同时看年龄结构与出生/死亡流量；老龄化与死亡潮要求提前布置医疗、适老公园/休闲与殡葬容量，并用分期开发平滑年龄队列；学校干预设 6 个月冷却期，防止短期学位波动导致反复扩校/撤并。[工具: audit_city_systems.py / forecast_trends.py]
- **蓝绿空间是公共健康基础设施（参考概念）**：绿地/蓝水通过降温、净化、降噪、体力活动、社交与心理恢复促进健康；优先可步行到达、蓝绿共址、高密缺绿片区。证据多为观察性/中低质量，不把死亡率/疾病风险数值写成游戏公式；绿视率/自然声的心理缓冲也不能替代物理噪声退界。[论文: #19 Green/Blue Space & Health 2025; #52 Noise Restoration 2026][概念参考；空间落地归 09]

## 1. CS2 实际机制与字段

### 1.1 教育与科研（education / audit / forecast）

- **机制**：市民沿教育路径（小学→高中→学院/大学）就学，教育水平影响岗位层级、家庭收入与教育偏好；岗位有学历要求，高学历岗位需要对应受教育人口；高校与高学历就业需求需同步评估。[机制: cities2-kb:Education; Education Paths; Education Levels]
- **快照/面板**：`education` 分学段容量/在读数无官方直读字段，属 blind（`education_capacity_enrollment`）；`audit_city_systems.py` 仅在输入提供 `education` 分学段 `capacity/students` 时诊断，并统一标 `provenance/status=MANUAL_SUPPLIED_UNVERIFIED` 且输出 `education_unverified`/`education_status`；source-aligned 快照若出现未登记补充 education 块会被严格允许清单丢弃并标 `MANUAL_SUPPLIED_UNVERIFIED`，不得当 source_direct 绿灯。[工具: source_contract.py / run_audit.py]
- **工具判定**：`saturation = students / capacity`；`elementary`/`high_school` >100% → `EDUCATION_CAPACITY_OVERFLOW` **critical**，`college`/`university` >100% → high；任一学段 >85% → `EDUCATION_SATURATION_WARN` **medium 黄灯**；`college`/`university` 且容量>0、学生>0 时 <30% → `EDUCATION_UNDERUSED` 建议（检查入学链路/学费/交通，小学/中学不套用）；容量≤0 且有学生按极端超容量处理（触发 critical/high），容量与学生同时缺失不得按 0% 绿灯，须人工面板/补采。[工具: audit_city_systems.py]
- **前馈与冷却**：`forecast_trends.py DEFAULT_TH` 含 `elementary_saturation_pct` limit=100（above）；`COOLDOWN_DEFAULTS` 中 `school=6` 个月（影响 `elementary_saturation_pct`）；冷却期内输出 `status=IN_COOLDOWN`、`rollback_blocked=true`，除 T1 存亡红线外不得因短期波动反向扩校/撤并。学校干预进入时序后按 6 个月冷却复核。[工具: forecast_trends.py]
- **科研与高教**：学院/大学与办公/高科技等高学历岗位同步；大学/学院利用率低先查学费/交通/入学链路与就业匹配，不盲目扩大学；医学研究/疾病控制类研究建筑（如已解锁）可提升市民健康，但 CS2 无科研产出/论文/专利字段，不伪造科研 KPI。[机制: cities2-kb:Disease Control & Research][人工接管]

### 1.2 医疗与殡葬（healthcare / deathcare）

- **医疗机制**：诊所与医院治疗自行前往或救护车转运的患者，各自有有限患者容量与救护车数量，可升级扩容；市民前往医疗点距离过远会延长康复时间并提高死亡风险；百科明确建议把医疗设施建在中心、贴近市民、道路可达易达位置；建筑面板可看设施运行状况，人口增长后需补建。[机制: cities2-kb:Healthcare; Medical Clinics & Hospitals]
- **殡葬机制**：每位市民最终会死亡，殡葬服务负责接运与安置；墓园是类似公园的场地，市民会前往探访，并提升**附近居民福祉**；火葬场占地较小、无需大块墓地；灵车把遗体运往墓园或火葬场。[机制: cities2-kb:Deathcare]
- **覆盖口径**：生活圈层 `check_service_coverage.py RULES_M`：clinic 300 m=37.5 格、hospital 1000 m=125 格；市政/应急宽覆盖层 `audit_city_systems.py SCHOOL_RADIUS`：healthcare 1500 m=187.5 格、clinic 800 m=100 格（均核住宅；学校/医院非住宅受体仅核 fire/healthcare，clinic 800 仅住宅）。两层口径并行不互替；fire 1500、police 1500（均 187.5 格）、garbage 1200 m=150 格同属 `SCHOOL_RADIUS` 工具 T4，但分别归 13/13/07 主责。[工具: check_service_coverage.py / audit_city_systems.py]
- **容量与盲区**：`services` 仅市政聚合，不含医疗/教育/休闲覆盖、床位、排队或建筑容量；`service_actual_coverage_capacity` 为 blind；实际容量/候诊/救护车/床位须人工查医疗与服务面板；CS2 无“养老机构/护理院”独立服务建筑字段，老龄化压力下不要把护理院/养老院伪造成现有设施。[工具: source_contract.py][人工接管]
- **殡葬数据**：CS2 无殡葬覆盖率/床位/火化能力快照字段；`births_deaths_counts` 为 blind（`labor_market.ageStructure` 仅给各年龄段人数为 source_direct），死亡潮与殡葬容量须人工查人口/殡葬面板，缺口标 `UNOBSERVABLE_MANUAL_CHECK`。[工具: source_contract.py][人工接管]

### 1.3 福祉/幸福度、福利兜底与犯罪联动（wellbeing / happiness / welfare / crime）

- **机制**：城市 Happiness 面板列出市民喜欢/不喜欢的福祉因子；`wellbeing_factor_breakdown` 为 blind，`city_overview.averageHappiness/averageHealth` 可 source_direct；Welfare Office 是真实服务建筑，提升周边街区福祉、帮助较困难市民（Citizen Wealth 热力图可定位经济困难片区，降低税费亦有帮助但归 06 财政）；Parks & Recreation 建筑提升城市吸引力与市民福祉，同时促进旅游（吸引力/旅游运营细节归 12）。[机制: cities2-kb:Happiness; Citizen Wealth; Service buildings§Welfare Office; Parks & Recreation]
- **犯罪生成**：百科明确“整体福祉偏低与失业会提高市民成为罪犯的概率”；CS2 内犯罪/警察/监狱链路、CPTED 与消防应急归 13。本册只维护上游接口：`statistics_crime_rate`（CrimeRate）为 source_direct，缺失时 `UNOBSERVABLE_MANUAL_CHECK` 人工查治安面板，不得按 0% 报安全；`audit_city_systems.py` 在 `crime_rate >= 40` 且 `well_score > 0` 时输出 `LOW_WELLBEING_CRIME_LINK`（high），处置顺序为**先补福利院/Welfare Office、休闲、邮政并复查噪声，再评估警力**。[工具: audit_city_systems.py / source_contract.py][机制: cities2-kb:Crime]
- **幸福度因子与分诊**：`audit_city_systems.py` 从 `wellbeing`/`happiness_factors`（兼容 `services.happiness_factors`）读取因子并仅累加负值因子取绝对值。Health 因子键：`healthcare, health, pollution, sickness, water, sewage, medical`（污染/给排水/医疗/疾病）；Well-being 因子键：`noise, mail, post, leisure, entertainment, welfare, wellbeing, parks, recreation, crime, traffic`（噪声/邮政/休闲/福利/犯罪/交通）。`diagnosis.root_cause` 输出 `health|wellbeing|mixed|none`，若 source-aligned 无因子数据则输出 `UNOBSERVABLE_MANUAL_CHECK`（`manual_check`）并映射人工面板；`mapped_agents`：health/mixed → `utilities-grid-agent`，wellbeing/mixed → `active-parking-agent`、`public-services-agent`、`eco-resilience-agent`。实际容量/因子缺失时不得用 0 分或“健康”填报。[工具: audit_city_systems.py]
- **成长体检排序**：`city_growth_check.py` 读取 `services.happiness_factors`，对福祉因子 `< -0.3` 输出 P1 服务亏缺优先排序（Mail→邮局、Healthcare→诊所、Education→学校、Entertainment/Leisure→公园、Crime→警局、FireSafety/Fire→消防、Garbage→环卫）；这是低成本优先排序提示，不替代分诊与 15 分钟覆盖体检；其中邮政/垃圾/消防/警局动作移交 07/13，08 只领教育/医疗/公园/休闲/福利。[工具: city_growth_check.py]

### 1.4 快照字段与使用边界速查

| 数据/字段 | 所属 | 可读性/口径 | 本册用法 |
|---|---|---|---|
| `education` 分学段容量/学生、`education_capacity_enrollment` | 教育 | blind；手填仅 `MANUAL_SUPPLIED_UNVERIFIED` 诊断 | 饱和度/扩容前馈；正式出件须人工查教育面板并绑定身份与日期 |
| `services` | 市政/服务 | 仅电力/水/污水/垃圾等聚合；**不含**教育/医疗/休闲覆盖/容量 | 不伪报覆盖或 100%；覆盖用设施坐标 + 工具 T4/人工面板 |
| `leisure`（可选输入 `venues/attractions/parks`） | 休闲/公园 | `leisure_venue_capacity_visitors` blind；无数据 `leisure_status=UNOBSERVABLE` | 有容量/访客数据时算使用率 >90%/<10% 代理，否则人工查休闲/旅游面板 |
| `labor` / `statistics` | 人口/治安 | `labor_market`（失业、无家可归、年龄结构、分学历岗位）source_direct；`statistics_crime_rate` source_direct；出生/死亡计数 blind | 老龄化/死亡潮、犯罪联动；出生/死亡缺数人工查人口面板 |
| `gridmaps` / `zoning` / `buildings` | 空间/设施 | 地价/污染/噪声栅格；分区占用；建筑 prefab 与坐标；设施/受体分类 derived | 设施覆盖、公园/学校/医院受体、地价/租金监测；无实地容量/质量/客流 |
| `service_budgets` / `budget` | 财政 | 服务预算百分比/效率/维护费、城市收支 | 与 06 联审教育/医疗/公园 OPEX；不在 08 设税率规则 |

## 2. 标准/论文转换表

| 来源（标准/论文/条款） | 核心概念/原文指标 | CS2 机制/字段 | 换算/落地动作 | 定性 |
|---|---|---|---|---|
| GB 50180-2018 2.0.2–2.0.5、3.0.5、5.0.1、附录 C | 四级生活圈（15/10/5 分钟+居住街坊）；设施就近配建、与住宅同步建设/同期投用；旧区改建先核承载能力 | `check_service_coverage.py RULES_M`、`services`、`zoning`、`buildings`、`demand` | 15 分钟 800–1000 m=100–125 格仅规划参考；设施半径按工具 T4（300/500/1000 m=37.5/62.5/125 格）；每新增住宅片区同步小学/诊所/小游园/公交站各≥1；不把人均/面积/宽度/千人指标写入硬规则 | 概念参考+空间换算/工具 T4 |
| GB/T 51328-2018 4.0.3、9.1–9.3、9.2.2 | TOD 依托公交走廊/枢纽高强度混合开发；公交站 300/500 m 覆盖、轨道站 800 m 覆盖与接驳 | `transit_stops`/`transit_lines`、`RULES_M`（bus_stop/bus_stop_500/bus_hub/metro）、`pathways` | 300/500/800/1000 m=37.5/62.5/100/125 格（工具 T4）；覆盖 90/70 分档为工具 T4 非国标；TOD 0–400/400–800/800–1000 m=0–50/50–100/100–125 格概念；换乘/频率归 02 | 概念参考+空间换算/工具 T4 |
| CJJ/T 85-2017；GB 51192-2016；GB 55014-2021 | 公园按主导功能分级分类与公益性；防护绿地/附属绿地/区域生态保育绿地不计入居民日常公园；公园容量匹配、基址无污染/地灾/洪泛风险、不占湿地水系行洪通道；绿道串联公园与慢行；大型公园承担防灾避险 | `services` 公园/休闲覆盖、`zoning`/`buildings` 公园资产、`check_service_coverage.py RULES_M`、`pathways` | 公共公园层级落地为小游园 300 m/社区公园 500 m/区级与 15 分钟公园 1000 m（工具 T4）；防护带/工业附属绿地/生态保育区不当公园、不做高客流景点；面积下限/宽度/绿地率/人均指标/设施配比/工程构造全排除 | 概念参考+工具 T4 |
| 论文 #44 Lima & Costa 2023（15 分钟城市综述） | 15 分钟=步行/骑行/公交 15 分钟可达基本需求；多中心性为首要条件，混合使用、紧凑步行友好、公交、绿地公共领域、本地就业；不是统一距离阈值 | `check_service_coverage.py` 必查服务集、`zoning` 混合、`transit_stops`/`transit_lines`、`roads`/`pathways`、`services` | 以“服务簇完整度（教育+医疗+公园+公交+日常商业/休闲+就业混合）”检查片区，不靠单一 1000 m 半径；避免单中心睡城与大型设施边界真空；800–1000 m=100–125 格仅规划参考；GIS/生成式算法不入户 | 概念参考（论文统计/工具排除） |
| 论文 #49 Xu/Song/Liu 2018（南京教育公平） | 社会—空间可达性=地理可达+机会可得+经济可负担；学区/房价/质量会锁定优质教育，造成中心拥挤与外围“有校无容量” | `RULES_M` kindergarten/primary_school/middle_school、`elementary_saturation_pct` 等、`land_value_index`、`high_rent_pct`、`labor_market` | 教育公平三查：①几何覆盖；②学位容量/机会（饱和度、新增住宅同步配校）；③社会经济（地价/租金高片区保障基础教育可达）；中心/外围同步配校，不只扩中心名校；无学区房/房价收入比/学校质量字段不伪造 | 概念参考+工具 T4 |
| 论文 #40 Zhang 等 2023（深圳适老室外空间） | 老年健康行为=休息/休闲/交流/锻炼；面积、空间连通、功能多样性促进行为；绿视率并非越高越好，设施/功能存在兼容与冲突 | 公园/休闲建筑、`services` 公园/福祉覆盖、`pathways`、`check_service_coverage.py` | 适老公园/社区空间审查清单：可停留面积与连通路径；座椅/亭廊/遮阴与硬地供休息休闲；功能多样促进交流；健身设施按行为兼容配置，避免挤占休息/交流；不移植 OR/案例面积/权重 | 概念参考+工具 T4 |
| 论文 #41 Dong/Sun/Fu 2025（北京社区公园适老评价） | 适老公园五维=可达性、安全、舒适、功能多样、社会支持；核心需求=可达、休闲、社交互动、安全；路径连续无障碍权重最高 | 公园覆盖/服务面板、`pathways`/道路可达、福祉因子 | 适老检查：路径连续无障碍、休息节点/靠背座椅/遮阴、层次化社交空间、清晰标识、物理环境安全与应急设施概念；社区公园 500–1000 m 背景与工具 T4 对齐；案例面积/权重/评分不入册 | 概念参考 |
| 论文 #02 Jiang 等 2026（西安城市活力多尺度） | 第三场所密度、混合使用、小街区、公交/轨道可达与公共空间组合催化活力；大型设施/铁路/高速/封闭地块形成边界真空；密度/路网密度存在非线性倒 U | `zoning`、`transit_stops`、`roads`/`road_graph`、`services`、`park`/休闲资产 | 片区审查增“第三场所/休闲节点是否邻近居住与公交”；大设施/封闭街区周边用支路/慢行缝合；吸收“密度并非越高越好、避免过境交通伤害活力”；不移植 q 值/回归系数/百分比阈值 | 概念参考 |
| 论文 #57 Zhou 等 2025（上海洪涝养老急救公平） | 空间公平看分布而非平均；常态中心急救可达优于郊区，洪水使低洼/郊区养老机构急救可达显著恶化；灾时路网连通性可能从有利转为脆弱 | `RULES_M` clinic 300/hospital 1000、`SCHOOL_RADIUS` healthcare 1500/clinic 800、`road_graph` 割点/割边、`services` 医疗 | 老龄压力高与边缘/低洼/工业交界片区优先查医疗覆盖+人工容量；学校/医院等敏感受体优先核双通道/生命线冗余（09/13）；不移植响应分钟、Gini/区位熵/GWR、情景统计值；CS2 无养老机构独立服务建筑 | 概念参考+工具 T4 |
| 论文 #19 Wang 等 2025（蓝绿空间与健康伞形综述）；#52 Jin 等 2026（交通噪声恢复） | 绿地/蓝水是公共健康基础设施：降温/净化/降噪/体力活动/社交/心理恢复；蓝绿共址、可步行、优先高密缺绿；快速路邻居住区高绿视率+自然声是心理缓冲，不能替代物理降噪 | `services` 公园/休闲/医疗覆盖、`zoning`/`gridmaps` 蓝绿/污染/噪声、`pathways`；09 `NOISE_BUFFER` | 蓝绿共址、可步行、高密缺绿片区优先补公共公园/蓝绿节点；快速路邻居住区“物理退界（09 工具 T4）+连续绿带/绿视界面+安静活动场地”三件套概念；NDVI/OR/HR/GRADE、dB(A)/GVI/HRV/EDA 等全部排除 | 概念参考（健康结局/声景数值排除） |
| 论文 #29 Erturk 等 2024（伦敦光照与犯罪）；GB 3096-2008；GB 51080-2015；GB 51143-2015；GB/T 50337-2018；GB 50137-2011/自然资发〔2023〕234 号 | 光照/CPTED 归 13 作定性安全审查；消防/避难/环卫/用地分类与公共设施用地分类作为敏感受体、危险源缓冲与用地分类联审背景；本册不重复各专项工程规则 | `statistics_crime_rate`、福祉因子、`LOW_WELLBEING_CRIME_LINK`、受体分类、`SCHOOL_RADIUS`/`POLLUTION_BUFFER`/`NOISE_BUFFER`、`zoning` | 08 只保留低福祉→犯罪→福利兜底接口；学校/医院/福利设施作为敏感受体交 07/09/13 核缓冲与生命线；GB 51080/51143 的消防/避难工程数值、GB/T 50337 环卫半径、GB 3096 dB(A)、用地分类代码与配建指标全部仅概念/排除 | 概念参考（归口 07/09/13；工程/统计数值排除） |

## 3. 教育/医疗/殡葬/福祉规则

### 3.1 教育漏斗与教育公平三查

- **饱和度规则**：`elementary_saturation_pct`/各学段饱和度 >85% 黄灯预警、>100% 红灯；小学/中学 >100% 为 critical 优先处理，学院/大学 >100% 为 high；容量≤0 且有学生按极端超容量；数据缺失不得按 0%。小学优先于中学/大学；学院/大学利用率 <30% 先查学费/交通/入学链路，不盲目扩校。[工具: audit_city_systems.py / forecast_trends.py]
- **前置与同步**：先配设施后划住宅；每新增 1 个住宅片区同步小学、诊所、小游园、公交站各≥1 处，否则不批住宅扩量；小学/幼儿园不直开城市主干路，优先支路/次干路一侧并配安全过街（过街与慢行审查归 03/15）；学校干预写入时序后冷却 6 个月，冷却期内 `IN_COOLDOWN` 不反向调整，T1 红线除外。[工具: audit_city_systems.py / forecast_trends.py][机制: cities2-kb]
- **教育公平三查**：①**地理覆盖**：幼儿园 300 m/小学 500 m/中学 1000 m（工具 T4）无盲区；②**容量与机会**：各学段饱和度、新增住宅与学位同步、中心与外围/新区同步配校，避免外围“有学校但容量不足”；③**社会经济可负担**：地价/租金高或可负担性差的片区仍保障基础教育可达，监测 `land_value_index`/`high_rent_pct` 与学位饱和度；CS2 无学区房/房价收入比/学校质量分层字段，不伪造“名校/普通校”评分。[论文: #49][工具: T4]
- **高教与就业联动**：学院/大学与办公/高科技等高学历岗位同步评估；大学/学院利用率低先查学费/交通/入学链路与岗位匹配；教育投入周期较长，纳入分期规划提前量，不把“先建办公后补学校”当默认路径。[机制: cities2-kb:Education; 工具: audit_city_systems.py]
- **数据与证据**：教育容量/在读为 blind，手填字段仅 `MANUAL_SUPPLIED_UNVERIFIED` 诊断；正式提案前由人类查教育面板回传各学段容量/在读与游戏日期，主控按 `save_id/run_id/synthetic/revision` 绑定后判饱和度；未核验时保持 `UNOBSERVABLE_MANUAL_CHECK`，不得以其他指标绿灯替代。[人工接管]

### 3.2 医疗与殡葬规则

- **医疗覆盖双层**：生活圈 `RULES_M` clinic 300 m=37.5 格、hospital 1000 m=125 格；市政/应急宽覆盖 `SCHOOL_RADIUS` healthcare 1500 m=187.5 格、clinic 800 m=100 格；两层半径并行不互替（前者管步行生活圈，后者管应急宽覆盖初筛）。医院/诊所宜靠近主次干路、便于救护车与患者到达，避开污染/噪声源缓冲（按 09 工具 T4 与受体检查）。[工具: check_service_coverage.py / audit_city_systems.py][概念参考]
- **容量与分诊**：医疗设施位置/距离影响康复与死亡风险，必须“覆盖 + 容量”双证据；几何覆盖通过不等于床位/候诊/救护车足够（`service_actual_coverage_capacity` blind），须人工查医疗面板。Health 负分中污染/给排水/水污染源头归 07/09 先治，医疗扩容/布局归 08；不得用加公园/商业掩盖 Health 负分。[机制: cities2-kb:Healthcare][工具: audit_city_systems.py]
- **老龄与医疗公平**：65+ 占比 >18% 触发 `AGING_PRESSURE`；老龄压力高、边缘/低洼/工业交界片区优先检查诊所/医院覆盖与容量；学校/医院等敏感设施优先双通道与生命线冗余（灾害/避难与通道工程归 09/13，08 只提供受体点与需求）。[工具: audit_city_systems.py][论文: #57]
- **殡葬（Deathcare）**：墓园为公园式场地、市民探访并提升附近福祉，火葬场占地较小；老龄化/死亡潮时应预留并扩容医疗与殡葬容量，避免集中死亡潮挤兑；殡葬设施选址避开敏感受体、水源上游/主导上风向与洪涝/地灾风险（按 09/13 概念与工具 T4，不写工程距离）。[机制: cities2-kb:Deathcare][概念参考]
- **老龄化/死亡潮触发**：`AGING_PRESSURE`（65+ >18%，medium）；`DEATH_WAVE_RISK`（死亡数 >出生数×1.2，high 若 65+ >18%，否则 medium）；`births_deaths_counts` 为 blind、年龄结构来自 `labor_market.ageStructure`（source_direct）；应对为补养老/适老公园/医疗/殡葬容量、分期开发平滑年龄队列、控制新增高密住宅节奏；不得把墓园/殡葬用地挤占 15 分钟公园或应急避难开敞空间；不得宣称已有殡葬床位/火化能力达标，容量须人工面板核验。[工具: audit_city_systems.py][人工接管]

### 3.3 福祉分诊与低福祉→犯罪→福利兜底

| 症状/因子 | 归类 | 脚本映射/归口 | 首选处置 |
|---|---|---|---|
| 污染、医疗、疾病、给排水（water/sewage）负分 | Health | `utilities-grid-agent`（07）；医疗容量由 08 复核 | 先治污染源与给排水，补医疗覆盖/容量；禁止加公园掩盖 |
| 噪声、邮政、休闲、娱乐、福利、公园、犯罪、交通负分 | Well-being | `active-parking` / `public-services` / `eco-resilience` | 降噪/控交通（03/09/15）、补邮政（07）、补 Welfare Office/休闲/公园/福利（08） |
| Health 与 Well-being 同时为负 | mixed | 先 07/09 治 Health 红线，再补福祉 | 先治健康红线，再补公园/休闲/福利/邮政 |
| source-aligned 无福祉因子数据 | manual_check | 输出 `UNOBSERVABLE_MANUAL_CHECK` | 人工查幸福度/城市服务面板，不得当 none/健康 |
| `crime_rate >= 40` 且福祉得分为负 | 低福祉犯罪链路 | `LOW_WELLBEING_CRIME_LINK` high；警力/治安归 13 | 先补 Welfare Office/福利院、休闲、邮政并复查噪声；再评估警力，不得只加警察局 |

- **Welfare Office/福利院兜底**：Welfare Office 提升周边街区福祉；无家可归/低收入/福祉负分集中片区应优先布设并纳入片区服务清单，与诊所、公交、邮政/清运邻近（邮政/清运归 07）；CS2 无“福利院床位/入住率”字段，不能宣称已兜底；旧稿“每 2–3 万人 1 处福利院”仅现实规划参考密度，无游戏字段、不作脚本阈值。[机制: cities2-kb:Happiness; Service buildings§Welfare Office][人工接管]
- **犯罪率数据纪律**：`statistics_crime_rate`/`CrimeRate` 缺失按 `UNOBSERVABLE_MANUAL_CHECK` 查治安面板；无低福祉证据时不得单凭犯罪率拆改建成区（属 T0）；13 负责警察覆盖、犯罪响应、CPTED/消防/应急与避难；08 只在触发链路时先补福祉上游。[工具: source_contract.py][机制: 本手册 13]

### 3.4 人口结构与生命周期

- **观测**：`labor_market`（失业、无家可归、分学历岗位、年龄结构 children/teens/adults/seniors）与 `statistics_crime_rate` 为 source_direct；出生/死亡计数为 blind，必须人工查人口面板记录出生、死亡、迁入迁出与年龄结构。[工具: source_contract.py]
- **生命周期响应**：老龄化 >18% 或死亡 >出生×1.2 时同步审查医疗容量、适老公园/休闲、殡葬容量与可负担住房/福利（05/06/09/13 联动）；分期开发平滑年龄队列，避免一次性高密扩区或集中老龄死亡潮；65+ 出行更重舒适、成人重时间、青少年重金钱（CS2 路径选择定性机制），设施布局与 02/03 接驳需同时兼顾。[机制: cities2-kb:Traffic; 03 分册][工具: audit_city_systems.py]

## 4. 15 分钟覆盖与公园休闲容量

### 4.1 服务半径表（工具 T4；1 格 = 8 m）

| 服务/设施 | 工具半径 m | 格数 | 口径/备注 |
|---|---:|---:|---|
| kindergarten 幼儿园 | 300 | 37.5 | `check_service_coverage.py RULES_M`（必查默认） |
| primary_school 小学 | 500 | 62.5 | `RULES_M`（必查默认）；GB 50180 附录 C 为“不宜大于”参考 |
| middle_school 中学/初中 | 1000 | 125 | `RULES_M`（必查默认） |
| clinic 诊所/社区卫生服务站 | 300 | 37.5 | `RULES_M`（生活圈）；勿与 `SCHOOL_RADIUS` clinic 800 混用 |
| hospital 医院 | 1000 | 125 | `RULES_M`（生活圈） |
| small_park/park 小游园 | 300 | 37.5 | `RULES_M`（工具 T4 对齐生活圈） |
| community_park 社区公园 | 500 | 62.5 | `RULES_M`（工具 T4 对齐生活圈） |
| district_park/large_park/park_15min 区级/15 分钟公园 | 1000 | 125 | `RULES_M`（必查默认 district_park） |
| bus_stop 公交站（300 m） | 300 | 37.5 | `RULES_M`（必查默认） |
| bus_stop_500 公交站（500 m） | 500 | 62.5 | `RULES_M`（独立必查项，与 300 m 分别统计） |
| bus_hub 公交枢纽 | 1000 | 125 | `RULES_M` 可选规则；不在 `REQUIRED_DEFAULT` 默认必查清单 |
| metro 地铁/轨道站 | 800 | 100 | `RULES_M`（默认必查）；无轨交城市不得伪造，需主控确认后用 `--required` 显式裁剪并注明不适用 |
| 应急宽覆盖 fire / police / healthcare | 1500 | 187.5 | `audit_city_systems.py SCHOOL_RADIUS`；fire/police 归 13，08 只用 healthcare 核医疗应急初筛 |
| 应急宽覆盖 clinic | 800 | 100 | `SCHOOL_RADIUS`；与生活圈 clinic 300 m 并行不互替 |
| 应急宽覆盖 garbage | 1200 | 150 | `SCHOOL_RADIUS`；垃圾清运/处理归 07，08 不重复计分 |

- **半径来源声明**：300/500/1000 m 生活圈半径与学校/公园/公交半径是项目 `RULES_M` 工具 T4（对齐 GB 50180 生活圈/附录 C 概念与 GB/T 51328 公交覆盖概念），不是论文或全部国标原文；公园半径是工具 T4 对齐生活圈，不是 GB 50180 对公园的原文服务半径硬性规定。实际步行可达还取决于 `pathways`/路网连通、被快速路/铁路/封闭街区截断与路口过街（03/15/01 联动），不得用直线半径代替连通性核验。[工具: T4][人工接管]

### 4.2 覆盖判定、补点与状态口径（check_service_coverage.py）

- **分档**：单项服务覆盖率 ≥90% → `ok`（绿）；70%–90% → `warn`（黄）；<70% → `critical`（红）；设施数为 0 → `missing_service`（红灯，不得算作“有覆盖”）；`health_ok = not critical_services`，任一 `critical`/`missing_service` 使 `health_ok=false` 并阻断 `build_allowed`（配合 `run_audit.py` 全量门禁）。[工具: check_service_coverage.py / run_audit.py]
- **盲区聚合与补点**：默认 200 m 网格聚合未覆盖需求点（可 `--grid-m` 覆盖），输出质心坐标按 8 m 对齐；需求点来自 `demand_points`，缺省时从 `buildings` 取（住宅关键词 `residential/house/apartment` 或 `demand` 未置 false）；补点优先级为**缺失服务 > 未覆盖需求点最多的盲区簇 > 覆盖最低簇**；某簇未覆盖需求点 ≥ `max(2, 需求点总数×10%)` 标 high，默认最多 12 条建议（`--max-suggestions` 可调）；半径可用 `--rule KEY=M` 覆盖，必查表可用 `--required` 裁剪；身份字段 `--save-id/--synthetic/--revision` 必须完整。[工具: check_service_coverage.py]
- **四类状态严格区分**：
  - **BOOTSTRAP**：无需求点且人口 0–5000（且确无需求点）→ `status=BOOTSTRAP`、`applicable=false`、`reason=NOT_APPLICABLE`，输出最小路网/水电气三通/首块低密住宅/首批入住重检的基线建议；**绝不得视为 100% 覆盖或住宅扩量绿灯**。[工具: check_service_coverage.py]
  - **DATA_MISSING**：无需求点但人口缺失或 >5000 → `status=DATA_MISSING`、`reason=DEMAND_DATA_MISSING`、`health_ok=false` 阻断 `build_allowed`；须人工查服务/建筑面板或补采后重跑，不得套用 BOOTSTRAP。[工具: check_service_coverage.py]
  - **missing_service**：有需求点但某服务设施数为 0 → 红灯并生成补点建议；不得用 BOOTSTRAP 免除补建。[工具: check_service_coverage.py]
  - **输入不全/无法计算**：有需求点但设施/需求点坐标或清单缺失 → `DATA_MISSING` + `UNOBSERVABLE_MANUAL_CHECK`，不得输出伪覆盖率或绿灯。[工具: source_contract.py]
- **几何不等于容量**：覆盖率是 derived 代理，不证明学位/床位/接纳能力/排队/可达时间；`service_actual_coverage_capacity` 与 `building_occupancy_households` 为 blind，提案卡须同时写“几何覆盖 + 人工容量证据状态”；每新增 1 个住宅片区须同步小学/诊所/小游园/公交站各≥1，否则不批住宅扩量。[工具: source_contract.py][人工接管]
- **片区服务绑定**：每个已建成片区列出教育、医疗、公园/休闲、Welfare Office 等 08 侧设施与服务清单（无站点即列缺口），补点坐标按 8 m 对齐；消防、警局、环卫/回收、养护、邮政/电信等站点清单由 13/07 维护，共用片区口径但不重复计分。[工具: check_service_coverage.py][概念参考]

### 4.3 公园休闲容量、适老与蓝绿健康

- **休闲容量代理（有数据时）**：`audit_city_systems.py` 仅在输入提供 `leisure`（`venues`/`attractions`/`parks` 的 `capacity` 与 `visitors`/`visitor_count`）且 capacity>0 时计算使用率：`visitors/capacity > 90%` → `LEISURE_OVERCROWDED`（medium，扩容/分流/晴雨天户外—室内平衡）；`< 10%` → `LEISURE_UNDERUSED`（low，先查步行/公交可达性、吸引力、季节与票价，避免盲目新建同质公园/景点）。source-aligned 快照无休闲数据时 `leisure_status=UNOBSERVABLE_MANUAL_CHECK`，不得按 0 或“不拥挤”报绿；旧稿户外/室内百分比参考口径无脚本/国标依据已删除；无数据时人工核验。[工具: audit_city_systems.py][人工接管]
- **适老公园/社区空间清单（概念，非评分脚本）**：#40/#41 提示老年四类健康行为（休息/休闲/交流/锻炼）与五维核心需求（可达/安全/舒适/功能多样/社交）；审查要点包括：路径连续无障碍与缓坡/清晰标识、靠背座椅与遮阴亭廊/休息节点、硬质集会与棋牌等休闲硬地、层次化社交空间、按体能差异配置健身设施且不挤占休息/交流、水边/高差/儿童区安全；不把“绿化越多越好”或“适老评分权重/OR/案例公园面积”当阈值。[论文: #40/#41][概念参考]
- **蓝绿健康与噪声边界（参考概念）**：公园/蓝水是公共健康基础设施，优先可步行、蓝绿共址、高密缺绿与污染/热风险高片区；绿地心理恢复不能替代物理噪声退界——快速路/主干路邻居住区按 09 工具 T4 退界/声屏障/隔音布局为先，绿带/绿视界面/安静活动场地为辅助三件套；不写 NDVI/死亡率/HR/GRADE 或 dB(A)/绿视率数值。[论文: #19/#52][概念参考；落地归 09/10]
- **公园公共性与容量**：公园分级配置优先补居民日常 5/10/15 分钟覆盖盲区；大型公园/广场/体育场馆预留应急避难与公共活动功能，不被旅游商业/地标项目挤占；公园基址避开污染、地灾、洪泛/行洪通道与危险水体；防护绿地/工业附属绿地/生态保育区不计入日常公园覆盖，也不承受高客流旅游设施（旅游运营归 12）。[标准参考: CJJ/T 85 / GB 51192 / GB 55014][概念参考]

### 4.4 盲区与 UNOBSERVABLE_MANUAL_CHECK 口径

| 指标/字段 | 分类 | 缺失时影响 | 人工查面板/补证 |
|---|---|---|---|
| `education_capacity_enrollment`（各学段容量/在读/饱和度） | blind | 无法官方核验学位饱和度；手填仅 `MANUAL_SUPPLIED_UNVERIFIED` 诊断 | 教育面板各学段容量/在读人数/游戏日期 |
| `births_deaths_counts`（出生/死亡计数） | blind | 死亡潮/生命周期流量只知年龄结构不知流量 | 人口面板出生/死亡/迁入迁出/年龄结构 |
| `wellbeing_factor_breakdown`（健康/福祉因子明细） | blind | Health vs Well-being 无法分诊 | 幸福度面板负面因子明细/城市服务面板 |
| `leisure_venue_capacity_visitors`（休闲场馆容量/游客/使用率） | blind | 无法判断 >90% 拥挤或 <10% 空置 | 公园/休闲/旅游场馆面板容量与访客/日期 |
| `service_actual_coverage_capacity`（实际服务覆盖/床位/学位/接纳） | blind | 几何覆盖≠实际容量/排队/可达 | 医疗/教育/休闲/服务面板实际容量与拥挤 |
| `building_occupancy_households`（建筑入住率/户数/岗位总数） | blind | 无法直读入住/需求分布 | 建筑/分区入住面板与住宅需求 |
| `transit_daily_riders_capacity`（日客流/满载/班次） | blind | 无法判断公交满载/冷门线/接驳效率 | 公交线路面板客流/满载/班次/游戏日期 |
| `labor_market` / `statistics_crime_rate` | source_direct | 可直读失业、无家可归、年龄结构、分学历岗位、犯罪率（须校验 schema/时效） | — |
| `facility_classification` / `service_distance_coverage` | derived | 由建筑/站点坐标 + 规则半径推算；prefab 误分类或坐标缺失须复核 | 地图/截图核对设施位置与类型 |

- **统一纪律**：任一 blind 字段缺实测即输出 `status=UNOBSERVABLE_MANUAL_CHECK` + `manual_check_hint`（面板名/截图/游戏日期），不得按 0、0% 或“正常”填报；`run_audit.py` 未清理的 UNOBSERVABLE 阻断项使 `build_allowed=false`。人工清障仅对当次 `save_id/run_id/synthetic/revision` 有效，换档/改地形/新 revision 后重扫重验，旧读数作废。[工具: run_audit.py / source_contract.py]

## 5. excluded_non_cs2 清单

以下内容不得写成 CS2 规则、硬阈值或方案达标依据（仅离线阅读笔记/规划背景保留）：
- **道路/慢行工程尺寸**：人行道/自行车道/车道宽度、道路红线、缘石半径、安全岛、车道断面、限速工程标定、过街设施间距/配时等（归 01/03/15 概念或排除）。
- **公园/绿地统计与工程指标**：人均绿地/人均公园绿地 m²、公园最小规模/最小宽度、绿地率/绿化占地比例（65%/35%/体育场地占比/旧区 70% 等）、公园设施配比/厕所/座椅/垃圾箱/停车位、土方/坡度/护栏/水深/水质/结构/电气/植物规格与养护年限。
- **教育与设施配建比率**：每万人学校数（1.5–2.5 万人/小学、0.5–1.2 万人/幼儿园、5–10 万人/中学等未核验配建密度）、班额/用地/建筑面积/千人指标、学校质量排名/学区房/房价收入比/教师流动/集团化办学/校车政策。
- **医疗/急救/福祉/殡葬工程指标**：床位/医护配比、急救响应分钟（8/12/15/30 min）、Gini/区位熵/GWR/SPSS 模型、养老院/护理院独立服务建筑字段、福利院床位/入住率、墓园面积/墓穴密度/火化能力/排放；旧稿 2–3 万人 1 处福利院为规划参考密度，无游戏字段/不作脚本阈值。
- **15 分钟/休闲/适老评分**：15 分钟城市统一米数阈值/GIS/参数化/生成式算法、LUDI/问卷/访谈/游客统计、公园案例面积、AHP/熵权/TOPSIS 权重、适老评分/OR 值、旧稿户外/室内百分比参考口径（已删除、不再作规则）；旅游承载力/游客感知/酒店/景点统计归 12。
- **蓝绿健康与噪声工程数值**：NDVI/OR/HR/GRADE/死亡率%、30% 树冠覆盖/HWDD/°C/径流/土壤水、dB(A) 限值/67/58/75、绿视率 60%/15%、HRV/EDA/SAI/PRS、自然声/声景/生理评分等（绿蓝空间落地与噪声工具归 09/10）。
- **犯罪/安全与应急工程**：#29 的犯罪比值比/4.8%/1.59、犯罪类型分解、街灯照明弹性、CPTED 评分；消防站 5 min/7 km²/15 km²、消防供水/消防车道净宽净高/坡度、避难场所容量/人均面积/通道宽度/结构设防/储水/标识等归 13/09；08 只保留低福祉→犯罪→福利兜底接口。
- **市政/旅游/财政越界**：邮政/电信/给排水/电力/垃圾处理覆盖、工程距离与容量阈值归 07/09；旅游/酒店/景点/星级/游客承载与 Park Adventures 归 12；税率/补贴/贷款/土地财政规则归 06；08 只做公共政策概念与受体/服务接口联审。

## 6. 提案卡字段与跨局联动

### 6.1 20 行提案卡必填字段（public-services-agent）

- `[依据]` 本册条款 + 证据块（`services`、`education` 人工读数、`labor_market`、`statistics_crime_rate`、`leisure` 可选输入、`buildings`/受体坐标、`roads`/`transit_stops`、`gridmaps`）+ 工具输出（`check_service_coverage.py`、`audit_city_systems.py`、`forecast_trends.py`/`city_growth_check.py`）；盲区注明 `UNOBSERVABLE_MANUAL_CHECK`。[工具: T4]
- `[模式与身份]` 写当前模式 `finite/unlimited` 来源（`logs/save-profile.json`/`detect_game_mode.py`）与 `save_id/run_id/synthetic/revision`；模式未知先暂停询问人类看选项/难度面板，不出建设放行结论。[人工接管]
- `[覆盖与状态]` 列出必查服务覆盖率/设施数/需求点数、缺失服务、盲区簇坐标（8 m 对齐）与补点优先级；明确区分 `BOOTSTRAP`、`DATA_MISSING`、`missing_service`、实测 ok/warn/critical；不得把不同状态混写为“100%”。[工具: check_service_coverage.py]
- `[教育]` 各学段容量/在读/饱和度及来源（`MANUAL_SUPPLIED_UNVERIFIED` 手填或人工面板读数、游戏日期）、小学优先处置、新增住宅同步配校、学校 6 个月冷却状态；未核验时不得放行高密住宅扩量。[工具: audit_city_systems.py / forecast_trends.py]
- `[医疗与殡葬]` 生活圈 clinic/hospital 覆盖 + 应急宽覆盖 healthcare/clinic 初筛、人工容量/排队状态、65+ 占比/出生死亡/死亡潮触发（`AGING_PRESSURE`/`DEATH_WAVE_RISK`）、医疗/殡葬容量缺口与预留用地；无数据列人工面板核验。[工具: T4][人工接管]
- `[分诊与犯罪链路]` `diagnosis.root_cause=health|wellbeing|mixed|none|UNOBSERVABLE_MANUAL_CHECK`、因子分/映射局；mixed 先 Health；`LOW_WELLBEING_CRIME_LINK` 时写明先补 Welfare Office/福利、休闲、邮政并复查噪声，再评估警力；犯罪率缺失标人工核验。[工具: audit_city_systems.py]
- `[休闲与适老]` 休闲场馆容量/访客/使用率（有数据时 >90%/<10% 代理，否则 UNOBSERVABLE）、晴雨天户外/室内平衡概念、适老公园/路径/遮阴/社交/安全审查项、公园公共性保护（不被旅游/商业挤压）；不写评分权重/面积阈值。[工具: audit_city_systems.py][论文: #40/#41][概念参考]
- `[预算与联动]` 设施 OPEX/CAPEX 与服务预算约束交 06 复核；联动 02/03/05/07/09/10/12/13 的触发项、移交稀疏摘要（坐标/缺口/盲区状态）与回滚槽、复测 KPI（覆盖率、学位饱和度、诊断、福祉因子）。[工具: city_growth_check.py][人工接管]
- `[缺口与审批]` 列明 `UNOBSERVABLE/DATA_MISSING` 字段、人工查面板名、需人类市长审批的 T0 项（拆改建成区/主干路/滨水留白/水坝海岸/地形平整/新片区总规）与重大/跨册需 `redteam-auditor` 压测项；卡片≤20 行，超限退回。[人工接管]

### 6.2 跨局联动矩阵（08 ↔ 02/03/05/07/09/10/12/13）

| 触发条件（08 侧） | 联动对象 | 移交数据与先手动作 | 溯源 |
|---|---|---|---|
| 学位饱和度 >85%/>100%、新增住宅片区或人口增量、老龄化/死亡潮 | 05 landuse-housing-agent | 移交各学段饱和度（人工核验状态）、覆盖盲区、年龄结构；落实 TIA（单次高密≤2 完整街坊、新增人口≤10%–15%、0 人口 bootstrap≤1200、v/c 人工确认≤0.85）、分期开发与学位同步 | 工具: audit_city_systems.py / 本手册 |
| 15 分钟教育/医疗/公园覆盖 <70% 或缺失服务、新增住宅片区 | 05（+02/03 按缺口） | 移交缺失服务与最重盲区簇（8 m 对齐）；每新增住宅片区同步小学/诊所/小游园/公交站各≥1；保护 15/5 分钟公园与小游园不被挤占 | 工具: check_service_coverage.py |
| 公交站 300/500 m、公交枢纽 1000 m、地铁 800 m 覆盖缺口、冷门线/满载/接驳 | 02 transit-rail-agent | 移交需求点覆盖缺口与未覆盖簇；低票价/加密班次/满载 >90% 先加车；票价干预冷却 2 个月；线路调整按 02 换乘≤1 标准；无轨交城市显式裁剪 metro 并注明不适用 | 工具: check_service_coverage.py / forecast_trends.py |
| 学校/医院主干路冲突、过街/慢行、噪声/停车、P+R、公园步行可达、适老路径 | 03 active-parking-agent | 移交设施/受体坐标与敏感点；优先过街/慢行连续/停车拦截/公交接驳；噪声退界按 09 工具 T4 复核，具体道路/停车动作按 03 | 工具: audit_city_systems.py / 本手册 03 |
| Health 负分（污染/医疗/给排水）、垃圾积压/二次污染、水/电负载与生命线；邮政/电信 | 07 utilities-grid-agent | 移交健康因子负分、垃圾/市政负载与受体清单；Health 红线先治污染源/给排水/医疗扩容；垃圾溢流未解除前不得启用高级工业污染治理或扩高密；邮政/清运设施布点归 07 | 工具: audit_city_systems.py |
| 噪声/污染缓冲、蓝绿骨架/通风、灾害风险/低洼、防灾绿地/避难开敞空间、敏感受体避让 | 09 eco-resilience-agent | 移交学校/医院/住宅/公园受体点与几何保真状态；按 09 工具 T4 缓冲/避难/通道复核；曲线端点几何标 `ENDPOINTS_ONLY` 须人工截图；蓝绿健康/噪声包络归 09/10 | 工具: audit_city_systems.py / 论文: #57 / 本手册 09 |
| 大型公园/文化地标/公共建筑/滨水项目、形态增益、福祉政策与留白 | 10 urban-design-perf-agent + 人类市长 | 先读 aesthetic_redlines、给 2 个备选方案；T0 未批只出方案；大型公建/地标不得挤占 15 分钟公园/小游园/学校/诊所与视线通廊 | 人工接管 / 工具: audit_city_systems.py |
| 公园/休闲容量压力、主客共享冲突、场馆使用率 >90%/<10%、景点/酒店/游客外溢 | 12 tourism-leisure-agent | 移交公共公园覆盖、休闲使用率（若有数据）、游客/商业对公园与住房影响的观测；居民日常公园/学校/诊所优先，不为游客/商业/TOD 挤占公共绿地与设施；旅游本体规则归 12 | 工具: audit_city_systems.py / 本手册 12 |
| `LOW_WELLBEING_CRIME_LINK`、犯罪率缺失、治安/消防/应急/避难覆盖与敏感设施 | 13 public-safety-agent | 08 先补 Welfare Office/福利院、休闲、邮政并复查噪声；同时移交学校/医院敏感受体；警察/消防/应急/避难响应与 CPTED/照明归 13，08 不重复计分 | 工具: audit_city_systems.py / 本手册 13 |

> 06 负责税费/预算/补贴/贷款及教育/医疗/公园 OPEX 约束；01/15 负责路网几何与交通组织；11/14 负责产业就业/航空水运接口；跨册冲突按 T0→T5 仲裁，T1 健康/生命线优先于福祉与景观优化，T0 人类审批优先一切效率建议。

## 7. Anti-Patterns

| 严禁 | 连锁后果 | 正确替代 |
|---|---|---|
| 用加公园/商业/娱乐掩盖污染、医疗、给排水 Health 负分 | Health 红线拖延、疾病/医院挤兑 | 先由 07/09 治污染源/给排水，再由 08 补医疗覆盖/容量；不得用福祉设施刷分 |
| 0 人口白纸把服务覆盖率报 100% 或绿灯放行住宅扩量 | 首批居民入住即无学校/诊所/公交，后续被动补建 | 走 `BOOTSTRAP/NOT_APPLICABLE` 基线建议，首批需求点出现后重跑覆盖 |
| 有需求点但设施/数据缺失时套用 BOOTSTRAP 或按 0/100 填报 | 漏判缺设施或掩盖盲区 | 标 `DATA_MISSING`/`missing_service` + `UNOBSERVABLE_MANUAL_CHECK`，人工查面板/补采后重判 |
| 用未核验的 education 手填字段当 source_direct 绿灯 | 学位幻觉，错过扩容周期 | 标 `MANUAL_SUPPLIED_UNVERIFIED`，人工查教育面板回传容量/在读并绑定身份 revision |
| 先划高密住宅后补小学/中学；只扩中心名校忽视外围容量 | 学位 >100% critical，外围“有校无容量”，教育机会/公平恶化 | 每新增住宅片区同步 4 设施各≥1；小学优先；教育公平三查（覆盖/容量机会/可负担）；外围同步配校 |
| 把 500 m 几何覆盖当作教育公平或把几何覆盖当实际床位/学位容量 | 服务挤兑但报表全绿，中心拥挤/外围不足被掩盖 | 几何覆盖 + 人工容量双证据；学位饱和度、地价/租金可负担与人工面板同时核验 |
| 犯罪率 ≥40% 只加警察局或忽略低福祉根因 | 低福祉—犯罪循环持续，无家可归/公园占用反复 | 先补 Welfare Office/福利、休闲、邮政并复查噪声，再评估警力；治安处置交 13 |
| 冷却期内因短期学位波动反复扩校/撤并 | 政策震荡、预算与土地浪费 | 学校干预冷却 6 个月，`IN_COOLDOWN` 不反向调整，T1 红线除外 |
| 老龄 >18% 或死亡 >出生×1.2 仍不补医疗/殡葬/适老设施继续扩高密 | 死亡潮与医疗/殡葬挤兑 | 补养老/医疗/适老公园/殡葬容量与预留用地，分期开发平滑年龄队列，新增住宅走 TIA |
| 把公园/休闲当纯旅游配套，为 TOD/旅游/地标挤占 15 分钟公园、小游园、学校、诊所 | 居民日常公共空间与福祉被侵蚀，主客冲突 | 居民公共公园/学校/诊所优先；大型公园/地标走 T0 审批；公共绿地/开敞空间保护（含应急避难功能） |
| 公园只按绿化量评估，忽略适老可用性/安全/社交与行为兼容；“绿化越多越好” | 有绿但无可用空间、设施冲突、老人/儿童不安全 | 按适老清单核连续无障碍路径、座椅遮阴、休息/交流/锻炼兼容、水边/高差/儿童安全；概念定性审查不设评分阈值 |
| 休闲场馆 >90% 仍盲目新建同质景点，或 <10% 不查可达性/公交/票价 | 拥挤与空置并存、资源浪费 | >90% 扩容/分流/晴雨天平衡；<10% 先查步行/公交可达性/季节/票价；数据缺失标人工面板 |
| 把 15 分钟城市等同于“1000 m 直线半径”或只看单一设施覆盖 | 忽视多中心、混合功能、路网/屏障与真实步行可达 | 检查服务簇完整度 + 多中心混合 + `pathways`/路网连通；半径仅工具 T4 参考 |
| 把绿视率/自然声心理恢复当作物理降噪，或只靠树带减噪 | 噪声暴露与健康风险持续 | 先按 09 工具 T4 物理退界/声屏障/隔音布局，再配连续绿带/安静活动场地；不写 dB(A)/绿视率阈值 |
| 伪造学区房/学校质量、床位/火化能力、休闲容量、Gini/响应分钟等字段；或把 07/12/13 主责内容在 08 重复计分 | 虚假数据/重复计分/责任真空，误导审批 | 标 `UNOBSERVABLE_MANUAL_CHECK` 或归口 07/09/12/13；只保留上游接口、受体清单与概念 |

## 8. 冷启动（0–5000 人）

- **边界区分**：`check_service_coverage.py` 的 `BOOTSTRAP_MAX_POPULATION=5000` 仅用于“无需求点且人口 0–5000 且确无需求点”的服务覆盖豁免判定；不是 TIA 准入门槛。TIA 仍按 05 分册工具 T4：单次 ≤2 完整街坊、新增人口 ≤10%–15%、0 人口 bootstrap ≤1200、v/c 人工确认≤0.85；不得把 5000 以下当成免检扩区。[工具: check_service_coverage.py / audit_city_systems.py]
- **启动顺序**：先锁定模式与身份（`finite/unlimited` 查看 `logs/save-profile.json`/`detect_game_mode.py`；无法确认时人工看选项/难度面板）；做基线体检与全量契约校验；0 人口白纸只输出 `BOOTSTRAP/NOT_APPLICABLE` 基线，不得伪造 100% 覆盖；预留幼儿园/小学/诊所/小游园/公交站用地，不先建高维护费大学/大医院/地标。[工具: run_audit.py / check_service_coverage.py][人工接管]
- **P0 0 人口白纸**：服务覆盖 BOOTSTRAP，记录最小路网/水电气三通/首块低密住宅/首批入住重检建议；预留 4 类基本设施用地；不先建高密住宅或高维护费大学/大医院/地标。[工具: T4]
- **P1 首批入住至约 1200 人**：首批需求点出现后重跑覆盖，缺失服务红灯优先补小学/诊所/小游园/公交站；每新增 1 个住宅片区同步 4 设施各≥1；做 Health vs Well-being 分诊，Health 先治 Pollution/给排水/医疗；不得把有需求点缺设施当 BOOTSTRAP，不得用公园掩盖 Health 负分。[工具: check_service_coverage.py / audit_city_systems.py]
- **P2 约 1200–5000 人**：学位饱和度 >85% 黄灯、>100% 红灯，小学容量优先；覆盖目标 ≥90% 绿；补盲区按“缺失服务 > 覆盖需求点最多簇 > 最低簇”；教育容量与福祉/犯罪/休闲/出生死亡缺实测一律人工查面板；不因 RCI 高或人口目标放宽学位/覆盖红线，不先建办公后补学校，不把几何覆盖当实际容量。[工具: audit_city_systems.py][人工接管]

### 8.1 人机手操接力（不对人类提脚本名）

- **触发暂停**：模式未知、关键字段 `UNOBSERVABLE`、桥接离线、属 T0 人类审批（拆建成区/改主干路立交/动滨水天际线或留白/水坝海岸/地形平整/新片区总规）或 CS2MCP 不支持的复杂操作。[人工接管]
- **接力原则**：人类市长只需用自然语言说明目标或报读面板数值/截图，不需输入脚本名或技术参数；主控内部完成工具映射、权限校验与提案卡生成，不把操作成本转嫁给用户。[人工接管]
- **人类操作清单（08 侧）**：① 游戏内『选项/难度』确认 `finite/unlimited`；② 教育面板各学段容量/在读；③ 幸福度因子明细与城市服务负面因子；④ 医疗/教育/休闲/公园实际容量/排队/使用状态；⑤ 人口面板出生/死亡/年龄结构；⑥ 休闲/旅游场馆容量与访客；⑦ 曲线道路噪声几何或不支持操作截图留证。[人工接管]
- **回传格式与放行**：人类回传“面板名 + 读数/截图 + 游戏内日期 + 是否改动存档”；主控按 `save_id/run_id/synthetic/revision` 绑定。人工补数后只清对应 `UNOBSERVABLE` 项并重跑体检；若仍有未清盲区或 T0 未批，保持 `build_allowed=false`；每次只推进一个可逆小步并复测覆盖率/学位饱和度/福祉诊断 KPI。[工具: run_audit.py][人工接管]

## 9. 来源与待独立复核

- **本册来源（全本阅读笔记已登记、`READING_LEDGER.json` `full_read=complete`、转换卡见 `CS2_CONVERSION_MAP.md` §6）**：`docs/papers/reading-notes/08-services-safety-waste.md`（#02 建成环境与活力、#29 伦敦光照与犯罪、#40 深圳适老室外空间、#41 北京社区公园适老评价、#44 15 分钟城市综述、#49 南京教育公平、#54 固废循环、#57 上海洪涝养老急救公平、#59 垃圾焚烧热化学，9/9 篇通读；其中 #54/#59 主落地 07/09，#29/#57 主落地 13/09，08 只保留接口/公平/福祉概念）；`docs/standards/reading-notes/05-landuse-housing-tia.md`（GB 50180-2018 OCR 43/43 页、GB/T 51328-2018 OCR 62/62 页、GB 50137-2011/自然资发〔2023〕234 号分类、CJJ/T 141-2010 TIA 概念；GB 50180 表 4.0.4/4.0.5 已核验，其余未补图核验表格不引用）；`docs/standards/reading-notes/11-12-14-industry-tourism-transport.md`（CJJ/T 85-2017 34/34 页、GB 51192-2016 92/92 页、GB 55014-2021 23/23 页，只取公园分类/公益/安全/公共性/绿道概念，工程与统计数值排除）；`docs/papers/reading-notes/04-transit-active-tod.md`（#32 多层网络、#55 雅加达 TOD 等 7/7 篇；只取 TOD 站城混合/公交接驳/多中心概念）；`docs/papers/reading-notes/07-ecology-climate-energy.md`（#19 蓝绿健康伞形综述、#52 交通噪声恢复等 8/8 篇；08/09 只保留健康基础设施与物理退界概念，数值排除）；`docs/standards/reading-notes/07-09-13-municipal-eco-safety.md`（GB 3096-2008、GB 51080-2015、GB 51143-2015 2021 版+修订、GB/T 50337-2018 等 15/15 条；仅作敏感受体/07/09/13 接口，工程数值全部排除，GB 51143 图片表 OCR 初稿未视觉复核、表值不引用）。
- **机制/工具真源**：`cities2-kb`（Education、Healthcare、Deathcare、Parks & Recreation、Happiness、Crime、Citizen Wealth、Welfare Office、Population 等百科机制）；`scripts/check_service_coverage.py`（`RULES_M`、`REQUIRED_DEFAULT`、`BOOTSTRAP_MAX_POPULATION=5000`、90/70 分档、200 m 盲区网格/8 m 对齐/12 条默认建议）；`scripts/audit_city_systems.py`（教育饱和度/`MANUAL_SUPPLIED_UNVERIFIED`、`AGING_PRESSURE`、`DEATH_WAVE_RISK`、`SCHOOL_RADIUS`、Health/Wellbeing 因子键与 `diagnosis`、`LEISURE_OVERCROWDED/LEISURE_UNDERUSED`、`LOW_WELLBEING_CRIME_LINK`）；`scripts/forecast_trends.py`（`DEFAULT_TH`、`COOLDOWN_DEFAULTS school=6`、`IN_COOLDOWN/rollback_blocked`）；`scripts/source_contract.py`（blind/derived/source_direct 契约与面板提示）；`docs/standards/CS2_CONVERSION_MAP.md`、`docs/standards/COLLATION_RULES.md`、`docs/standards/TAXONOMY_REVIEW.md`。
- **待独立复核（P0/P1 清零前保持 DRAFT / PENDING_REAUDIT）**：① 范围与归口：确认 08 未重复 13（犯罪/消防/应急/避难工程）、07（邮政/给排水/电力/垃圾）、12（旅游/酒店/景点/Park Adventures）、09（噪声/污染/蓝绿/灾害数值）主责；② 来源与概念边界：确认所有标准/论文统计值、工程细部、案例数值均已排除，未把工具 T4 半径/阈值冒充国标；确认 #44/#49/#40/#41/#57/#19/#52 等只以概念/空间换算进入；③ Doc-Code Parity：确认 `RULES_M`/`SCHOOL_RADIUS`/`DEFAULT_TH`/冷却与分诊/休闲阈值/BOOTSTRAP 口径与当前脚本一致，脚本后续变更须同步回写；④ 台账与转换卡：`READING_LEDGER.json` `full_read=complete`、`CS2_CONVERSION_MAP.md` §3/§6 已登记；`INDEX.md` 状态由主控按流程在独立复核后收口；⑤ 运行时/版本：Welfare Office/墓园/火葬场/教育/医疗/休闲设施容量与效果随版本可能变化，须以当前游戏面板/信息视图实测为准；⑥ 本分册来源与转换卡已登记；`sync_agents.py --check` 与全量 `unittest` 由主控统一执行并留证。

- **数据边界补充（`cs2_inspect`）**：逐实体 `cs2_inspect` 可读取部分租户/住户摘要（`renterCount`/`renters[]`/`employees`），但 list/快照仍无完整入住容量、入住率、总户数/总岗位；需同 revision 实体索引与人工核验，不得据此推断全城入住率/就业或报绿灯。
