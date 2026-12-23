# 08 人力资本、福祉与公共服务（public-services-agent）

> 状态：**DRAFT / 五维复核及离线回归通过，待实机验收**。2026-12-20 的封板记录适用于当时版本，本轮修订按 `AGENTS.md` §7 重新验收。
> 尺度：**1 格 = 8 m；1 格² = 64 m²；1 hm² = 156.25 格²**；半径格数 = 米 ÷ 8。加载纪律：每次只加载本册 + `INDEX.md`，日常建城不主动检索 `docs/standards/` 与 `docs/papers/` 原文档案库。
> 标签：`[机制]` = 游戏真实机制/字段；`[工具/T4]` = 本仓脚本常量/阈值；`[标准参考]` / `[概念参考]` = 经转换卡的概念或空间换算，非游戏硬判据；`[人工接管]` = 需人工看面板/截图/审批；`UNOBSERVABLE_MANUAL_CHECK` = 无快照字段，必须人工查面板/截图，禁止按 0 或绿灯上报。
> 主责边界：本册主责**教育/科研、医疗/殡葬、福祉/幸福度、15 分钟公共服务覆盖、公园休闲容量、人口结构**。**公共安全/犯罪处置/消防/应急/避难归 13**（本册只保留低福祉→犯罪→福利兜底联动接口与敏感受体清单）；**邮政/电信/给排水/电力/垃圾清运处理归 07**；**旅游/酒店/景点/旅游吸引力/Park Adventures 归 12**（本册只保留居民日常公共公园覆盖、公园福祉与休闲容量）；污染/噪声/蓝绿/灾害风险归 09；税费/预算/贷款归 06；大尺度形态/地标审批/平台性能归 10。
> 版本依据：本机 Steam Build 26983845（1.7.0f1）本地百科、[1.7.0f1 更新公告](https://store.steampowered.com/news/app/949230/view/704412002724873322)和当前锁定 CS2MCP 源码。免费更新与付费内容分别适用，当前存档未进行实机验收。

## 0. 核心思想

- **人力资本是长链条**：教育路径（小学→高中→学院/大学）决定市民可胜任岗位与收入；高学历岗位需要完整教育链与足够受教育人口支撑；教育与高学历就业/医学研究（如已解锁科研类医疗设施）联动，单建大学或单建办公都不能自动匹配。[机制: cities2-kb:Education; 05 分册]
- **福祉是犯罪与宜居的上游**：医疗/健康、休闲/公园、福利兜底与降噪/邮政等共同影响居民福祉；低福祉叠加失业会提高犯罪概率，犯罪的次生成本又反噬福祉与地价，必须从上游补福祉而不是只靠加警察局。[机制: cities2-kb:Crime; Happiness; 13 分册]
- **公平不只看平均值**：服务可达要分“地理覆盖—容量与机会—社会经济可负担”三层；还要看中心/外围、边缘/低洼/工业交界与弱势片区，学校/医院/福利设施等敏感受体优先；几何覆盖只是底线，不是教育公平或医疗可达的全部。[论文: #49 Nanjing Education Equity 2018; #57 Shanghai Flooding EMS Equity 2025][概念参考]
- **15 分钟生活圈 = 服务簇完整度 + 多中心性**：15 分钟城市强调步行/骑行/公交 15 分钟可达基本需求（混合使用、服务邻近、紧凑步行友好、公交、绿地公共空间、本地就业、社会包容）；首要空间条件是**多中心性**与设施—住宅均衡，不是统一米数阈值。项目工具半径 300/500/1000 m = 37.5/62.5/125 格是落地代理，实际可达还要看 `pathways`/路网/屏障连通。[论文: #44 15-Minute Cities Review 2023][工具: check_service_coverage.py]
- **主客共享与公共性**：公园/休闲设施首先是居民日常休憩、社交、健康与福祉的公共基础设施，同时构成城市吸引力与旅游基础；不得为游客、商业、TOD 加密或地标建设挤压居民日常公园、学校、诊所与公共空间（项目口径）。两本公园标准只支持其中的公益性：服务设施保证公益性，不建单纯以盈利为目的的建筑。旅游/酒店/景点本体规则归 12。[标准参考: GB 55014-2021 2.3.5; GB 51192-2016 3.5.2]
- **生命周期与人口结构**：城市要同时看年龄结构与出生/死亡流量；老龄化与死亡潮要求提前布置医疗、可达的公园/休闲和殡葬容量，并用分期开发平滑年龄队列；学校干预设 6 个月冷却期，防止短期学位波动导致反复扩校/撤并。[工具: audit_city_systems.py / forecast_trends.py]
- **蓝绿空间是公共健康基础设施（参考概念）**：绿地/蓝水通过降温、净化、降噪、体力活动、社交与心理恢复促进健康；优先可步行到达、蓝绿共址、高密缺绿片区。证据多为观察性/中低质量，不把死亡率/疾病风险数值写成游戏公式；绿视率/自然声的心理缓冲也不能替代物理噪声退界。[论文: #19 Green/Blue Space & Health 2025; #52 Noise Restoration 2026][概念参考；空间落地归 09]

## 1. CS2 实际机制与字段

### 1.1 教育与科研（education / audit / forecast）

- **机制**：市民沿教育路径（小学→高中→学院/大学）就学，教育水平影响岗位层级、家庭收入与教育偏好；岗位有学历要求，高学历岗位需要对应受教育人口；高校与高学历就业需求需同步评估。[机制: cities2-kb:Education; Education Paths; Education Levels]
- **快照/面板**：分学段容量与在读数为 `UNOBSERVABLE_MANUAL_CHECK`（`education_capacity_enrollment`）。直接读取教育面板，记录当前身份与游戏日期。`audit_city_systems.py` 对带 `education` 的兼容诊断输入可计算分学段饱和度，结果统一标 `MANUAL_SUPPLIED_UNVERIFIED`。源码对齐快照校验会以 `UNKNOWN_TOP_LEVEL_FIELD` 拒绝额外的 `education` 顶层字段。[工具: source_contract.py / validate_snapshot_schema.py / audit_city_systems.py]
- **候选桥读数（对过表后）**：预计就读需求（在读加预期申请）超过学位为 high；小学没有任何有效学位且需求满 100 人为 critical。医疗、教育、消防、警务、公园按游戏自己的覆盖值判断，覆盖住宅楼低于 50% 为 high，医疗或教育在满 100 栋住宅时覆盖为 0 是 critical。患病人数超过床位、等待灵车的遗体达到全城楼数 1%（至少 5 具）为 high。直线半径的 `service_coverage` 检查照旧独立执行。[工具: city_facts.py]
- **工具判定**：`saturation = students / capacity`；`elementary`/`high_school` >100% → `EDUCATION_CAPACITY_OVERFLOW` **critical**，`college`/`university` >100% → high；任一学段 >85% → `EDUCATION_SATURATION_WARN` **medium 黄灯**；`college`/`university` 且容量>0、学生>0 时 <30% → `EDUCATION_UNDERUSED` 建议（检查入学链路/学费/交通，小学/高中不套用）；容量≤0 且有学生按极端超容量处理（触发 critical/high），容量与学生同时缺失不得按 0% 绿灯，须人工面板/补采。[工具: audit_city_systems.py]
- **前馈与冷却**：`forecast_trends.py DEFAULT_TH` 含 `elementary_saturation_pct` limit=100（above）；`COOLDOWN_DEFAULTS` 中 `school=6` 个月（影响 `elementary_saturation_pct`）；冷却期内输出 `status=IN_COOLDOWN`、`rollback_blocked=true`，除 T1 存亡红线外不得因短期波动反向扩校/撤并。学校干预进入时序后按 6 个月冷却复核。[工具: forecast_trends.py]
- **科研与高教**：学院/大学与办公/高科技等高学历岗位同步；大学/学院利用率低先查学费/交通/入学链路与就业匹配，不盲目扩大学；医学研究/疾病控制类研究建筑（如已解锁）可提升市民健康，但 CS2 无科研产出/论文/专利字段，不伪造科研 KPI。[机制: cities2-kb:Disease Control & Research][人工接管]

### 1.2 医疗与殡葬（healthcare / deathcare）

- **医疗机制**：诊所与医院治疗自行前往或救护车转运的患者，各自有患者容量与救护车数量限制，可升级扩容；市民前往医疗点距离过远会延长康复时间并提高死亡风险；百科明确建议把医疗设施建在中心、贴近市民、道路可达易达位置；建筑面板可看设施运行状况，人口增长后需补建。[机制: cities2-kb:Healthcare; Medical Clinics & Hospitals]
- **殡葬机制**：每位市民最终会死亡，殡葬服务负责接运与安置；墓园是类似公园的场地，市民会前往探访，并提升**附近居民福祉**；火葬场占地较小、无需大块墓地；灵车把遗体运往墓园或火葬场。[机制: cities2-kb:Deathcare]
- **覆盖口径**：生活圈层 `check_service_coverage.py RULES_M`：clinic 300 m=37.5 格、hospital 1000 m=125 格；市政/应急宽覆盖层 `audit_city_systems.py SCHOOL_RADIUS`：healthcare 1500 m=187.5 格、clinic 800 m=100 格（均核住宅；学校/医院非住宅受体仅核 fire/healthcare，clinic 800 仅住宅）。两层口径并行不互替；fire 1500、police 1500（均 187.5 格）、garbage 1200 m=150 格同属 `SCHOOL_RADIUS` 工具 T4，但分别归 13/13/07 主责。[工具: check_service_coverage.py / audit_city_systems.py]
- **容量与盲区**：`services` 仅市政聚合，不含医疗/教育/休闲覆盖、床位、排队或建筑容量；`service_actual_coverage_capacity` 为 blind；实际容量/候诊/救护车/床位须人工查医疗与服务面板；CS2 无“养老机构/护理院”独立服务建筑字段，老龄化压力下不要把护理院/养老院伪造成现有设施。[工具: source_contract.py][人工接管]
- **殡葬数据**：CS2 无殡葬覆盖率/床位/火化能力快照字段；`births_deaths_counts` 为 blind（`labor_market.ageStructure` 仅给各年龄段人数为 source_direct），死亡潮与殡葬容量须人工查人口/殡葬面板，缺口标 `UNOBSERVABLE_MANUAL_CHECK`。[工具: source_contract.py][人工接管]

### 1.3 福祉/幸福度、福利兜底与犯罪联动（wellbeing / happiness / welfare / crime）

- **机制**：城市 Happiness 面板列出市民喜欢/不喜欢的福祉因子；`wellbeing_factor_breakdown` 为 blind，`city_overview.averageHappiness/averageHealth` 可 source_direct；Welfare Office 是真实服务建筑，提升周边街区福祉、帮助较困难市民（Citizen Wealth 热力图可定位经济困难片区，降低税费亦有帮助但归 06 财政）；Parks & Recreation 建筑提升城市吸引力与市民福祉，同时促进旅游（吸引力/旅游运营细节归 12）。[机制: cities2-kb:Happiness; Citizen Wealth; Service buildings§Welfare Office; Parks & Recreation]
- **犯罪生成**：百科明确“整体福祉偏低与失业会提高市民成为罪犯的概率”；CS2 内犯罪/警察/监狱链路、CPTED 与消防应急归 13。本册只维护上游接口：`statistics_crime_rate`（CrimeRate）为 source_direct，缺失时 `UNOBSERVABLE_MANUAL_CHECK` 人工查治安面板，不得按 0% 报安全；`audit_city_systems.py` 在 `crime_rate >= 40` 且 `non_crime_well_score > 0`（不计犯罪因子）时输出 `LOW_WELLBEING_CRIME_LINK`（high）。它只表示两者同时出现，按 13 §3.5 分别核福祉缺口、就业和警力调度，08 只补已证实短缺的福利、休闲、邮政或降噪服务。[工具: audit_city_systems.py / source_contract.py][机制: cities2-kb:Crime]
- **幸福度因子与分诊**：`audit_city_systems.py` 在显式兼容输入中从 `wellbeing`/`happiness_factors`（兼容 `services.happiness_factors`）读取因子并仅累加负值因子取绝对值。Health 因子键：`healthcare, health, pollution, sickness, water, sewage, medical`（污染/给排水/医疗/疾病）；Well-being 因子键：`noise, mail, post, leisure, entertainment, welfare, wellbeing, parks, recreation, crime, traffic`（噪声/邮政/休闲/福利/犯罪/交通）。`diagnosis.root_cause` 输出 `health|wellbeing|mixed|none`，若 source-aligned 无因子数据则输出 `UNOBSERVABLE_MANUAL_CHECK`（`manual_check`）并映射人工面板；`mapped_agents`：health/mixed → `utilities-grid-agent`，wellbeing/mixed → `active-parking-agent`、`public-services-agent`、`eco-resilience-agent`。实际容量/因子缺失时不得用 0 分或“健康”填报。[工具: audit_city_systems.py]
- **成长体检排序**：`city_growth_check.py` 在显式兼容输入中读取 `services.happiness_factors`，对福祉因子 `< -0.3` 输出 P1 服务亏缺优先排序（Mail→邮局、Healthcare→诊所、Education→学校、Entertainment/Leisure→公园、Crime→警局、FireSafety/Fire→消防、Garbage→环卫）；这是低成本优先排序提示，不替代分诊与 15 分钟覆盖体检；其中邮政/垃圾/消防/警局动作移交 07/13，08 只领教育/医疗/公园/休闲/福利。[工具: city_growth_check.py]

### 1.4 快照字段与使用边界速查

| 数据/字段 | 所属 | 可读性/口径 | 本册用法 |
|---|---|---|---|
| `education` 分学段容量/学生、`education_capacity_enrollment` | 教育 | blind；手填仅 `MANUAL_SUPPLIED_UNVERIFIED` 诊断 | 饱和度/扩容前馈；正式出件须人工查教育面板并绑定身份与日期 |
| `services` | 市政/服务 | 仅电力/水/污水/垃圾等聚合；**不含**教育/医疗/休闲覆盖/容量 | 不伪报覆盖或 100%；覆盖用设施坐标 + 工具 T4/人工面板 |
| `leisure`（可选输入 `venues/attractions/parks`） | 休闲/公园 | `leisure_venue_capacity_visitors` blind；无数据 `leisure_status=UNOBSERVABLE` | 有容量/访客数据时算使用率 >90%/<10% 代理，否则人工查休闲/旅游面板 |
| `labor` / `statistics` | 人口/治安 | `labor_market`（失业、无家可归、年龄结构、分学历岗位）source_direct；`statistics_crime_rate` source_direct；`BirthRate`/`DeathRate` 是当前值与序列候选，计数口径仍为 blind | 从人口面板核单位、统计期和出生死亡数后评估死亡潮；治安指标另看 |
| `gridmaps` / `zoning` / `buildings` | 空间/设施 | 地价/污染/噪声栅格；分区占用；建筑 prefab 与坐标；设施/受体分类 derived | 设施覆盖、公园/学校/医院受体、地价/租金监测；无实地容量/质量/客流 |
| `service_budgets` / `budget` | 财政 | 服务预算百分比/效率/维护费、城市收支 | 与 06 联审教育/医疗/公园 OPEX；不在 08 设税率规则 |

## 2. 标准/论文转换表

| 来源（标准/论文/条款） | 核心概念/原文指标 | CS2 机制/字段 | 换算/落地动作 | 定性 |
|---|---|---|---|---|
| GB 50180-2018 3.0.4、3.0.5、附录 B、附录 C | 日常服务按人口和步行距离分级配置，新建居住区与配套同步建设、同期投入使用，旧区改造补缺口 | `RULES_M`、`zoning`、`buildings`、`demand` | 用项目覆盖筛查、步行网络及教育/医疗面板核验片区服务，每新增住宅片区同步核查小学、基层医疗、公园、地面公交的供给 | 概念参考+工具 T4 |
| GB/T 51328-2018 4.0.3、8.1.3、9.2.2 | 依托公交走廊和客运枢纽布局高强度开发，客运枢纽鼓励立体综合开发；公交车站服务区按 300 m 和 500 m 半径计算 | `transit_stops`、`transit_lines`、`RULES_M`、`pathways` | 脚本按 300/500 m 检查地面公交候选站，轨道和枢纽半径见专项表。运营、换乘与频次移交 02 | 概念参考+工具 T4 |
| CJJ/T 85-2017；GB 51192-2016；GB 55014-2021 | 公园按主导功能分级分类与公益性；防护绿地/附属绿地/区域生态保育绿地不计入居民日常公园；公园容量匹配、基址无污染/地灾/洪泛风险、不占湿地水系行洪通道；绿道串联公园与慢行；公园是否设应急避险功能，由城市综合防灾要求、公园安全条件和资源保护价值决定（GB 51192-2016 3.1.7） | `buildings` 公园资产与坐标、`check_service_coverage.py RULES_M` 几何筛查、`pathways`、游戏公园与休闲面板 | 公共公园层级落地为小游园 300 m/社区公园 500 m/区级与 15 分钟公园 1000 m（工具 T4）；防护带/工业附属绿地/生态保育区不当公园、不做高客流景点；公园占地只作 §4.3 的分档参考，宽度/绿地率/人均指标/设施配比/工程构造全排除 | 概念参考+工具 T4 |
| 论文 #44 Lima & Costa 2023（15 分钟城市综述） | 15 分钟=步行/骑行/公交 15 分钟可达基本需求；多中心性为首要条件，混合使用、紧凑步行友好、公交、绿地公共领域、本地就业；不是统一距离阈值 | `check_service_coverage.py` 必查服务集、`zoning` 混合、`transit_stops`/`transit_lines`、`roads`/`pathways`、`buildings` | 以“服务簇完整度（教育+医疗+公园+公交+日常商业/休闲+就业混合）”检查片区，检验到各类服务的实际出入口和连通路径，避免单中心睡城与大型设施边界真空 | 概念参考（论文统计/工具排除） |
| 论文 #49 Xu/Song/Liu 2018 Sustainability（南京公办小学学区，2008–2018，DOI `10.3390/su10072305`） | 社会—空间可达性=地理可达+机会可得+经济可负担，三者方向可以相反：中心城区离学校近，但学位机会比外围差且差距扩大；外围的地理与机会可达在改善，教育质量没有明显提高；2008 年外围配校曾落后于住宅 | `RULES_M` 的 `primary_school` / `middle_school`（高中兼容键）、`elementary_saturation_pct` 等、`land_value_index`、`high_rent_pct`、`labor_market` | 中心高密区与外围新区都分别核覆盖和学位饱和，新增住宅同步配校，不预设哪一侧缺学位；地价/租金高的片区同样保障基础教育可达；无学区房/房价收入比/学校质量字段不伪造 | 概念参考+工具 T4（单城市） |
| 论文 #40 Zhang 等 2023（深圳适老室外空间）和 #41 Dong/Sun/Fu 2025（北京社区公园） | 仅保留空间通达与布局审查，研究假设、行为分类和评分见 §5 档案 | `buildings` 资产及坐标、道路和步道几何、1.7 场所面板访客数及容量 | 核入口是否接入连续步行路线，截图记录可放置资产及动线 | 视觉审查+面板 |
| 论文 #02 Jiang 等 2026（西安城市活力多尺度） | 第三场所密度、混合使用、小街区、公交/轨道可达与公共空间组合催化活力；大型设施/铁路/高速/封闭地块形成边界真空；密度/路网密度存在非线性倒 U | `zoning`、`transit_stops`、`roads`/`road_graph`、`services`、`park`/休闲资产 | 片区审查增“第三场所/休闲节点是否邻近居住与公交”；大设施/封闭街区周边用支路/慢行缝合；吸收“密度并非越高越好、避免过境交通伤害活力”；不移植 q 值/回归系数/百分比阈值 | 概念参考 |
| 论文 #57 Zhou 等 2025（上海洪涝养老急救公平） | 空间公平看分布而非平均；常态中心急救可达优于郊区，洪水使低洼/郊区养老机构急救可达显著恶化；灾时路网连通性可能从有利转为脆弱 | `RULES_M` clinic 300/hospital 1000、`SCHOOL_RADIUS` healthcare 1500/clinic 800、`road_graph` 割点/割边、游戏医疗面板 | 老龄压力高与边缘/低洼/工业交界片区优先查医疗覆盖+人工容量；学校/医院双通道与生命线冗余是项目规则（09/13），不出自本文；不移植响应分钟、Gini/区位熵/GWR、情景统计值；CS2 无养老机构独立服务建筑 | 概念参考+工具 T4 |
| 论文 #19 Wang 等 2025（蓝绿空间与健康伞形综述）；#52 Jin 等 2026（交通噪声恢复） | 绿地/蓝水是公共健康基础设施：降温/净化/降噪/体力活动/社交/心理恢复；蓝绿共址、可步行、优先高密缺绿；快速路邻居住区高绿视率+自然声是心理缓冲，不能替代物理降噪 | `buildings` 公园/休闲/医疗资产、游戏场所和医疗信息面板、`zoning`/`gridmaps` 蓝绿/污染/噪声、`pathways`；09 `NOISE_BUFFER` | 蓝绿共址、可步行、高密缺绿片区优先补公共公园/蓝绿节点；快速路邻居住区先按 09 工具 T4 退界，再配连续绿带；论文 #52 只支持绿视与自然声的心理缓冲，退界和安静场地是项目做法；NDVI/OR/HR/GRADE、dB(A)/GVI/HRV/EDA 等全部排除 | 概念参考（健康结局/声景数值排除） |
| 论文 #29 Erturk 等 2024（伦敦光照与犯罪）；GB 3096-2008；GB 51080-2015；GB 51143-2015；GB/T 50337-2018；GB 50137-2011/自然资发〔2023〕234 号 | 光照/CPTED 归 13 作定性安全审查；消防/避难/环卫/用地分类与公共设施用地分类作为敏感受体、危险源缓冲与用地分类联审背景；本册不重复各专项工程规则 | `statistics_crime_rate`、福祉因子、`LOW_WELLBEING_CRIME_LINK`、受体分类、`SCHOOL_RADIUS`/`POLLUTION_BUFFER`/`NOISE_BUFFER`、`zoning` | 08 只保留低福祉→犯罪→福利兜底接口；学校/医院/福利设施作为敏感受体交 07/09/13 核缓冲与生命线；GB 51080/51143 的消防/避难工程数值、GB/T 50337 环卫半径、GB 3096 dB(A)、用地分类代码与配建指标全部仅概念/排除 | 概念参考（归口 07/09/13；工程/统计数值排除） |
| 义务教育法（2018修正）第15、22条；基本医疗卫生与健康促进法第30、35、37条；殡葬管理条例（国务院令第824号）第16、17、22条；城市公园管理办法（住建部令第59号）第6、10条 | 学校随适龄人口数量与分布调整，新居民区需配的学校同步建设；常见病在基层看，医院主治急危重症；殡葬设施按人口与供需布点并避开禁区；公园分类分级、差别养护 | 教育/医疗/殡葬/公园面板、`labor_market.ageStructure`、`zoning`、`service_budgets` | 落到 §3.1 配校与撤并、§3.2 两级补点与墓园选址、§4.3 公园名录；行政程序与罚则不用 | 概念参考（流程） |
| GB/T 51346-2019 4.3.4、4.4.7；建标 163-2013 第8、15条；建科规〔2020〕7号附件；完整居住社区建设指南（2021）；WHO/EURO:2016-3352 4.4；UN-Habitat 城市监测框架（2022）1.2.1、1.2.2、3.2.1 | 公园按规模分级定半径；基层医疗按服务人口设点；0.5 万–1.2 万人为一个完整社区；绿地与服务的可达距离 | `check_service_coverage.py`、`buildings` 坐标与占地、`transit_stops`、街道与步道 | 只用于留地、分档和人工抽查（§4.1–§4.3），`RULES_M` 与 90/70 分档不变 | 标准参考 |
| McGrail 2012 Int J Health Geogr；Wang 2022 PLoS ONE；Chambers 2020 BMC Med；Beuchert 2018 Econ Educ Rev（用 2016 年 IZA 工作稿）；Czembrowski 2019 PLoS ONE | 供需比要随供给密度调整服务范围；上海设施可达由中心向外围递减；急诊点撤并对一般人群死亡风险证据不足，对急性心梗有升高证据；丹麦撤校后学生短期成绩下降；斯德哥尔摩多功能绿地与房价关联更强 | 医疗/教育面板容量、`check_service_coverage.py` 坐标、`gridmaps.landValue` | 落到 §3.1、§3.2、§4.2、§4.3 的诊断与施工次序；分钟数、弹性和系数不作游戏参数 | 论文发现（各为单地或综述，不推因果到游戏） |

## 3. 教育/医疗/殡葬/福祉规则

### 3.1 教育漏斗与教育公平三查

- **饱和度规则**：`elementary_saturation_pct`/各学段饱和度 >85% 黄灯预警、>100% 红灯；小学/高中 >100% 为 critical 优先处理，学院/大学 >100% 为 high；容量≤0 且有学生按极端超容量；数据缺失不得按 0%。小学优先于高中与高教；学院/大学利用率 <30% 先查学费/交通/入学链路，不盲目扩校。[工具: audit_city_systems.py / forecast_trends.py]
- **前置与同步**：先配设施后划住宅；每新增住宅片区同步核查小学、基层医疗、公园和地面公交服务，方案写明由哪所学校承接，需要新校的与住宅列入同一期；依据片区覆盖和面板容量确定缺口，扩容先补薄弱片区；学校优先靠支路或次干路，避免主干路出入口，并配安全过街（过街与慢行审查归 03/15）；学校干预写入时序后冷却 6 个月，冷却期内 `IN_COOLDOWN` 不反向调整，T1 红线除外。[工具: audit_city_systems.py / forecast_trends.py][标准参考: 义务教育法第15、22条，只管小学与初中]
- **教育公平三查**：①**地理覆盖**：小学和高中分别用 500 m 与 1000 m 识别几何盲区（工具 T4），另核步行路径；②**容量与机会**：各学段按片区分别核饱和度，中心高密更新区与外围新区同等对待，新增住宅与学位同步；离学校近不代表学位够用，不按区位预设哪一侧缺容量；③**社会经济可负担**：地价/租金高或可负担性差的片区仍保障基础教育可达，监测 `land_value_index`/`high_rent_pct` 与学位饱和度；CS2 无学区房/房价收入比/学校质量分层字段，不伪造“名校/普通校”评分。[论文: #49][工具: T4]
- **学校扩、停、撤的次序**：学位不足先扩现有学校；学位有余先停附属建筑或降预算，少做整校关闭。确需撤校，先让接收学校扩容并接通步行与公交，再关旧校。丹麦 2010–2011 年学校调整中，被关学校的学生短期阅读成绩下降，扩建的接收学校影响接近零，负面影响随时间减弱；游戏没有成绩字段，只借用施工次序。[论文: Beuchert 2018 Econ Educ Rev，2016 年工作稿]
- **学校与大型公建落位自查**：新建高中/学院/大学、大医院和大型场馆，方案附相邻路口清单和建前、建后同时段的排队观察；接在已堵路口上的先改接入。这是提案自查，不新增 TIA 适用类型。[标准参考: CJJ/T 141-2010 5.0.3，单独报建的学校及配建车位达 100 个的场馆、医疗项目须做交通影响评价]
- **高教与就业联动**：学院/大学与办公/高科技等高学历岗位同步评估；大学/学院利用率低先查学费/交通/入学链路与岗位匹配；教育投入周期较长，纳入分期规划提前量，不把“先建办公后补学校”当默认路径。[机制: cities2-kb:Education; 工具: audit_city_systems.py]
- **数据与证据**：教育容量/在读为 blind，手填字段仅 `MANUAL_SUPPLIED_UNVERIFIED` 诊断；正式提案前由人类查教育面板回传各学段容量/在读与游戏日期，主控按 `save_id/run_id/synthetic/revision` 绑定后判饱和度；未核验时保持 `UNOBSERVABLE_MANUAL_CHECK`，不得以其他指标绿灯替代。[人工接管]

### 3.2 医疗与殡葬规则

- **医疗覆盖双层**：生活圈 `RULES_M` clinic 300 m=37.5 格、hospital 1000 m=125 格；市政/应急宽覆盖 `SCHOOL_RADIUS` healthcare 1500 m=187.5 格、clinic 800 m=100 格；两层半径并行不互替（前者管步行生活圈，后者管应急宽覆盖初筛）。诊所放在住区相对中心、交通便利且安静处，远离污染源、易燃易爆场所和高压线（建标 163-2013 第15条，标准参考）；医院靠近主次干路便于救护车到达（项目口径，百科要求居中、贴近居民、道路易达）；缓冲按 09 工具 T4 与受体检查。[工具: check_service_coverage.py / audit_city_systems.py][机制: cities2-kb:Medical Clinics & Hospitals]
- **容量与分诊**：医疗设施位置/距离影响康复与死亡风险，必须“覆盖 + 容量”双证据；几何覆盖通过不等于床位/候诊/救护车足够（`service_actual_coverage_capacity` blind），须人工查医疗面板。Health 负分中污染/给排水/水污染源头归 07/09 先治，医疗扩容/布局归 08；不得用加公园/商业掩盖 Health 负分。[机制: cities2-kb:Healthcare][工具: audit_city_systems.py]
- **医疗按两级补**：片区常见病缺口先补诊所；重症多、救护车不足或全城患者容量紧张时再扩医院。扩建前并列人口、在治人数、患者容量和救护车占用，不用一座大医院代替分散的诊所。游戏没有首诊和转诊制度，这只是布点次序；脚本把诊所与医院合并计入 `clinic` 覆盖，须另看面板容量。[标准参考: 基本医疗卫生与健康促进法第30、35、37条]
- **撤并或搬迁医院**：先按片区列出就医路程变化，不只看全城平均；路程增加最多的片区先补诊所或救护车，新院开通、道路通畅后再拆旧院。游戏内以百科为准：就医路远会延长康复并提高死亡可能。现实综述（12 项研究，美、英及其他欧洲国家）对一般急诊人群没有得出风险上升的充分证据，只有急性心梗研究显示风险上升，且研究质量偏低，不能当作搬远无害的依据。[机制: cities2-kb:Medical Clinics & Hospitals][论文: Chambers 2020 BMC Med]
- **老龄与医疗公平**：游戏老年组占比 >18% 触发 `AGING_PRESSURE`；老龄压力高、边缘/低洼/工业交界片区优先检查诊所/医院覆盖与容量；论文 #57 只研究上海养老机构在洪涝时的急救可达，支持优先查低洼和外围片区。学校/医院双通道与生命线冗余是项目规则（灾害/避难与通道工程归 09/13，08 只提供受体点与需求）。[工具: audit_city_systems.py][论文: #57][项目口径]
- **殡葬（Deathcare）**：墓园为公园式场地、市民探访并提升附近福祉，火葬场占地较小；老龄化/死亡潮时应预留并扩容医疗与殡葬容量，避免集中死亡潮挤兑。用地紧或缺口大时先建火葬场，墓园按需分期；灵车要能从次干路进出，并覆盖老龄片区。现实条例对耕地林地、水源水库河堤旁、城市公园、景区、铁路公路主干线两侧的禁设要求作标准参考：墓园优先避开农林专业区、取水点缓冲圈、滨水和干线首排，避不开的在提案卡写明；条例未给距离，不自行补米数；文物保护区游戏没有对应数据。游戏墓园会提升附近福祉，可以靠近住区；火葬场位置另看污染图层与洪涝风险（09/13）。[机制: cities2-kb:Deathcare][标准参考: 殡葬管理条例第16、17、22条，2026-03-30 起施行]
- **老龄化/死亡潮触发**：`labor_market.ageStructure.seniors` 来自游戏 `SeniorCount`。用游戏年龄组总数计算老年组占比，超过 18% 触发 `AGING_PRESSURE`（medium）。游戏年龄分组与现实年龄分组各有口径。统计接口的 `BirthRate`/`DeathRate` 可供观察，只有单位和统计周期一致且已核实的出生、死亡人数才能比较。死亡人数 >出生人数×1.2 为 `DEATH_WAVE_RISK` 判据，老年组占比 >18% 时为 high，否则为 medium。当前计数口径待证时保持 `UNOBSERVABLE_MANUAL_CHECK`，查人口和殡葬面板并保留证据。 [工具: audit_city_systems.py][人工接管]

### 3.3 福祉分诊与低福祉→犯罪→福利兜底

| 症状/因子 | 归类 | 脚本映射/归口 | 首选处置 |
|---|---|---|---|
| 污染、医疗、疾病、给排水（water/sewage）负分 | Health | `utilities-grid-agent`（07）；医疗容量由 08 复核 | 先治污染源与给排水，补医疗覆盖/容量；禁止加公园掩盖 |
| 噪声、邮政、休闲、娱乐、福利、公园、犯罪、交通负分 | Well-being | `active-parking` / `public-services` / `eco-resilience` | 降噪/控交通（03/09/15）、补邮政（07）、补 Welfare Office/休闲/公园/福利（08） |
| Health 与 Well-being 同时为负 | mixed | 先 07/09 治 Health 红线，再补福祉 | 先治健康红线，再补公园/休闲/福利/邮政 |
| source-aligned 无福祉因子数据 | manual_check | 输出 `UNOBSERVABLE_MANUAL_CHECK` | 人工查幸福度/城市服务面板，不得当 none/健康 |
| `crime_rate >= 40` 且福祉得分为负 | 低福祉犯罪链路 | `LOW_WELLBEING_CRIME_LINK` high；警力/治安归 13 | 按 13 §3.5 分别核非犯罪福祉缺口与警力调度；08 只补已证实的缺口，不凭这条告警直接加福利办公室或警察局 |

- **Welfare Office/福利院兜底**：Welfare Office 提升周边街区福祉；无家可归/低收入/福祉负分集中片区应优先布设并纳入片区服务清单，与诊所、公交、邮政/清运邻近（邮政/清运归 07）；CS2 无“福利院床位/入住率”字段，不能宣称已兜底，也不设人口配建密度。[机制: cities2-kb:Happiness; Service buildings§Welfare Office][人工接管]
- **犯罪率数据纪律**：`statistics_crime_rate`/`CrimeRate` 缺失按 `UNOBSERVABLE_MANUAL_CHECK` 查治安面板；无低福祉证据时不得单凭犯罪率拆改建成区（属 T0）；13 负责警察覆盖、犯罪响应、CPTED/消防/应急与避难；08 在触发链路时先核福祉上游，只补已证实的缺口。[工具: source_contract.py][机制: 本手册 13]

### 3.4 人口结构与生命周期

- **版本变化**：1.7.0f1 修复超过预期寿命仍可迁入而触发死亡潮的问题。当前存档若仍出现死亡压力，应区分老龄队列、医疗/殡葬瓶颈和污染，不直接延用旧版缺陷归因。

- **观测**：`labor_market`（失业、无家可归、分学历岗位、年龄结构 children/teens/adults/seniors）与 `statistics_crime_rate` 为 source_direct；`BirthRate`/`DeathRate` 是统计接口的当前值和序列候选。实际计数及周期须人工查人口面板，记录出生、死亡、迁入迁出与游戏年龄结构。[工具: source_contract.py]
- **生命周期响应**：游戏老年组占比 >18% 或同周期死亡人数 >出生人数×1.2 时同步审查医疗容量、公园/休闲可达性、殡葬容量与可负担住房/福利（05/06/09/13 联动）；分期开发平滑年龄队列，避免一次性高密扩区或集中老龄死亡潮。设施布局由 02/03 按实际接驳、站点和步行网络复核。[机制: cities2-kb:Traffic; 03 分册][工具: audit_city_systems.py]

## 4. 15 分钟覆盖与公园休闲容量

### 4.1 服务半径表（工具 T4，1 格 = 8 m）

| 覆盖项 | 项目半径 m | 格数 | 使用条件 |
|---|---:|---:|---|
| `primary_school` 小学（Elementary School） | 500 | 62.5 | 正式 full 默认 |
| `middle_school` 高中（High School，报告兼容键） | 1000 | 125 | 正式 full 默认 |
| `clinic` 基层医疗 | 300 | 37.5 | 正式 full 默认，识别的诊所或医院都可纳入代理 |
| `small_park` 公园与日常休闲空间 | 300 | 37.5 | 正式 full 默认，识别到的各级公园可纳入代理 |
| `bus_stop` / `bus_stop_500` 地面公交候选站 | 300 / 500 | 37.5 / 62.5 | 正式 full 默认分别统计，包括识别的公交/电车站点。当前开线与班次请查交通面板 |
| `kindergarten` 自定义幼儿园 | 300 | 37.5 | 仅有相应自定义资产且专项明确选用时计算 |
| `hospital` 医院 | 1000 | 125 | 独立 CLI 专项，使用对应设施类型 |
| `community_park` 社区公园 | 500 | 62.5 | 独立 CLI 专项 |
| `district_park` 区级公园 | 1000 | 125 | 独立 CLI 专项 |
| `bus_hub` 公交枢纽 / `metro` 轨道站 | 1000 / 800 | 125 / 100 | 独立 CLI 专项 |
| `SCHOOL_RADIUS` 应急初筛 | 医疗、消防与警察 1500；诊所 800；垃圾 1200 | 187.5 / 100 / 150 | `audit_city_systems.py` 可选站点输入，消防和警察归 13，垃圾清运归 07 |

- `planning_radius_proxy` 衡量建筑和站点到需求点的几何覆盖。学校学位、医院床位、路线可走性和公交运营状态另行查看教育、医疗、交通面板和街道网络。专项 `--required` 选择指定设施分档，正式 full 执行项目默认集合。
- **半径来源**：`primary_school` 500 m、`clinic` 300 m 分别对应 GB 50180-2018 附录 C 的小学和社区卫生服务站；卫生服务中心和门诊部一级是 1000 m。该标准不含高中，`middle_school`（高中）1000 m 是借用初中半径的项目值。`clinic` 判红而诊所规模较大时，先看 1000 m 对照和面板容量再决定加建；对照结果不能用来放行。[标准参考: GB 50180-2018 表C.0.1、表C.0.2]
- **沿路步行抽查**：直线覆盖判绿后，在每个片区挑最远的几处住宅，沿街道和步道量实际距离：诊所、日常商业、公园按 400 m（50 格），公交站 500 m（62.5 格），轨道站 1000 m（125 格）；小学的国际参考也是 400 m，但脚本直线半径是 500 m，直线距离已超过 400 m 的住宅不按此线判，只查有没有绕行和危险过街。直线达标而沿路超出的，先补过街和步道，再考虑加设施。沿路距离只能人工量，脚本判定不变。[标准参考: UN-Habitat 城市监测框架 2022 1.2.1、1.2.2、3.2.1]

### 4.2 覆盖判定、补点与状态口径（check_service_coverage.py）

- **分档**：单项服务覆盖率 ≥90% → `ok`（绿）；≥70% 且 <90% → `warn`（黄）；<70% → `critical`（红）；设施数为 0 → `missing_service`（红灯，不得算作“有覆盖”）；`health_ok = not critical_services`，任一 `critical`/`missing_service` 使 `health_ok=false` 并阻断 `build_allowed`（配合 `run_audit.py` 全量门禁）。[工具: check_service_coverage.py / run_audit.py]
- **盲区聚合与补点**：默认 200 m 网格聚合未覆盖需求点（可 `--grid-m` 覆盖），输出质心坐标按 8 m 对齐；需求点来自 `demand_points`，缺省时从 `buildings` 取（住宅关键词 `residential/house/apartment` 或 `demand` 未置 false）；先报告完全缺失的服务。对已有设施的服务按未覆盖需求点数排序补点；某簇未覆盖需求点 ≥ `max(2, int(需求点总数×10%))` 标 high，默认最多 12 条建议（`--max-suggestions` 可调）；半径可用 `--rule KEY=M` 覆盖，单项诊断 CLI 可用 `--required` 调整必查表；正式 full 走默认集合。身份字段 `--save-id/--run-id/--synthetic/--revision` 必须完整。[工具: check_service_coverage.py]
- **四类状态严格区分**：
  - **BOOTSTRAP**：无需求点且已核实人口为 0→ `status=BOOTSTRAP`、`applicable=false`、`reason=NOT_APPLICABLE`，输出最小路网/供电与给排水/首块低密住宅/首批入住重检的基线建议；**绝不得视为 100% 覆盖或住宅扩量绿灯**。[工具: check_service_coverage.py]
  - **DATA_MISSING**：无需求点但人口缺失或大于 0（含 1–5000 人） → `status=DATA_MISSING`、`reason=DEMAND_DATA_MISSING`、`health_ok=false` 阻断 `build_allowed`；须人工查服务/建筑面板或补采后重跑，不得套用 BOOTSTRAP。[工具: check_service_coverage.py]
  - **missing_service**：有需求点但某服务设施数为 0 → 红灯并生成补点建议；不得用 BOOTSTRAP 免除补建。[工具: check_service_coverage.py]
  - **输入不全/无法计算**：源码对齐输入先通过快照架构和坐标校验，再复核 prefab 与站点类型分类。独立覆盖脚本会跳过无有效坐标的条目，不单独保证返回 `DATA_MISSING`。发现丢坐标或漏清单时须补采，禁止据剩余样本当成全区覆盖证据。[工具: source_contract.py]
- **几何不等于容量**：状态按需求点计数覆盖率判定，加权覆盖率单独展示。两者均为几何代理，不能证明学位/床位/接纳能力/排队/可达时间；`service_actual_coverage_capacity` 与 `building_occupancy_households` 为 blind，提案卡须同时写“几何覆盖 + 人工容量证据状态”；每新增住宅片区同步核查小学、基层医疗、公园和地面公交的步行可达与面板容量。[工具: source_contract.py][人工接管]
- **片区服务绑定**：每个已建成片区列出教育、医疗、公园/休闲、Welfare Office 等 08 侧设施与服务清单（无站点即列缺口），补点坐标按 8 m 对齐；消防、警局、环卫/回收、养护、邮政/电信等站点清单由 13/07 维护，共用片区口径但不重复计分。[工具: check_service_coverage.py][项目口径]
- **分圈层报告**：覆盖率除全城值外，按中心区、边缘区、外围新城分开报，并列出外围最远的片区。外围低密片区先保诊所、小公园和公交接驳；远郊新城先把人口和基本服务集中在一处，再向外铺开。上海 230 个街镇的横断面数据中，人口密度和房价越高的街镇到设施越近，三个远郊新城人口集聚不足；这是相关关系，且只算到最近一处设施，不含容量。[论文: Wang 2022 PLoS ONE]
- **覆盖达标仍拥挤时做供需比**：①每处设施的面板容量 ÷ 服务半径内人口；②每个片区把够得着的各设施比值相加，最低的片区先补容量。密集城区用短半径，城郊用长半径，两者分开排名。片区人口须人工估计并注明来源，脚本不做这项计算。[论文: McGrail 2012 Int J Health Geogr，澳大利亚维多利亚州，缺真实就医行为验证]

**新区按人口留地（标准参考）**：只决定留地与分期，不推算游戏设施数量，建成后按覆盖和面板容量增减；每个社区入住达到规模前先补齐第一行，再开下一个社区（项目口径）。幼儿园、托育和养老站没有原版独立服务，不列缺口。

| 目标人口 | 步行范围 | 留地与检查项 | 出处 |
|---|---|---|---|
| 0.5 万–1.2 万人，一个社区 | 300–500 m（37.5–62.5 格） | 诊所、日常商业、公交站、连续步道；社区游园至少一处，不小于 4000 m²（62.5 格²，约 8×8 格）；单个资产不够大时，可把几块公园紧挨着放成连续一片（项目做法），分散的小园不能相加；老区用地紧时可用边角地补口袋公园，另留 800 m²（12.5 格²）运动场地 | GB 50180-2018 3.0.4；建科规〔2020〕7号附件第5、6、11、14、15项；完整居住社区建设指南 2.2 |
| 1.5 万–2.5 万人 | 500 m（62.5 格） | 加小学、社区公园、中型运动场地和较集中的商业 | GB 50180-2018 3.0.4、表B.0.1 |
| 5 万–10 万人，几个社区合成 | 800–1000 m（100–125 格） | 加高中（项目借用初中档）、容量较大的医疗、大型运动与文化场馆、较大公园 | GB 50180-2018 3.0.4、表B.0.1；完整居住社区建设指南 |
| 基层医疗点数 | 人口密集区考虑步行 15 分钟 | 每 0.8 万–1 万人留 1 处小型诊所；每 3 万–10 万人有 1 处容量较大的诊疗点，超过 10 万人增设 | 建标 163-2013 第8条、第7条和第9条条文说明 |

### 4.3 公园休闲容量、步行可达与公共空间

- **基础游戏的休闲机制（1.7.0f1）**：居民定期寻找适合闲暇时段的活动，按偏好、场所吸引力和拥挤情况选址，也可在原行程停留于沿路活动点。居民休闲效用同时受体验和距上次休闲的时间影响。不同休闲类型是偏好。单点访客多时，同时查看邻近同类选择、可达路径和商家的库存。
- **面板取证**：休闲建筑及提供休闲的商家（例如餐饮、商店）在建筑信息面板显示当前访客数和容量，并显示面向到访者的 Appeal。城市和建筑的游客吸引度以 Tourist Appeal 单独显示。用 Leisure Appeal 和 Commercial Leisure 图层分别看休闲吸引力与商业休闲分布。当前人数是单时点在场数，比较拥挤需在同类时段多次采样。此类读数不在锁定桥逐设施快照中，缺面板证据时仍为 `UNOBSERVABLE_MANUAL_CHECK`。
- **公园养护（基础游戏）**：Parks & Recreation 在里程碑 2 解锁。官方补丁说明养护水平高于 75% 时保持全效率，低于 80% 时调度养护车。养护影响设施效率，效率会影响 Appeal。养护车沿道路行驶，设施可指定服务分区；先查道路连通、养护车和 No visitors、Too crowded、Low maintenance 提示。1.7.0f1 同时降低公园建筑的犯罪积累，仍需核各设施实际告警。
- **付费内容边界**：Park Adventures 的 Park District、票价、分区经济与管理面板由 12/06 主责。只具备免费更新时，按普通公园、商业休闲与现有服务布局复测。

- **休闲容量代理（有数据时）**：`audit_city_systems.py` 仅在输入提供 `leisure`（`venues`/`attractions`/`parks` 的 `capacity` 与 `visitors`/`visitor_count`）且 capacity>0 时计算使用率：`visitors/capacity > 90%` → `LEISURE_OVERCROWDED`（medium，扩容/分流/晴雨天户外—室内平衡）；`< 10%` → `LEISURE_UNDERUSED`（low，先查步行/公交可达性、吸引力、季节与票价，避免盲目新建同质公园/景点）。source-aligned 快照无休闲数据时 `leisure_status=UNOBSERVABLE_MANUAL_CHECK`，不得按 0 或“不拥挤”报绿；无数据时人工核验。[工具: audit_city_systems.py][人工接管]
- **公共空间步行与视觉审查**：从需求点沿可走的道路与步道核对连续性、过街连接和场所入口。用游戏截图核对已选可放置资产与入口、通行空间的位置；活动道具是否可到访按 1.7 布置工具的连接提示核实。现实适老研究留在 §5 的阅读笔记。
- **公园按占地分档（标准参考）**：游园 0.4–1 hm²（62.5–156 格²）按 300 m（37.5 格）；社区公园 1–5 hm²（156–781 格²）按 500 m（62.5 格），5–10 hm²（781–1563 格²）按 800–1000 m（100–125 格）；综合公园 10 hm² 以上（1563 格² 起）按 1200 m（150 格）起。住区缺近处小园就补小园，不用远处一座大公园顶替。游戏效果由资产数值决定，不随面积线性变化。[标准参考: GB/T 51346-2019 4.4.7]
- **公园两项加查**：①新区总规把全部公园按 500 m（62.5 格）另跑一次覆盖：加 `--rule small_park=500`，不加 `--required`，只看 `small_park` 一项；不要用 `--required community_park`，那样只数识别为社区公园的资产，会误报为零。新区争取 100%，老区低于 80% 列为补点优先项；标准按居住用地面积计，脚本按需求点计，两个百分比不能直接比较。这次结果只作对照，不代替正式 full。②300 m 初筛通过后，再分别只数占地不小于 0.5 hm²（约 78 格²）和 1 hm²（约 156 格²）的公园，只靠零碎小园达标的片区列为补一处较大公园的候选。占地须人工量；WHO 从绿地边界量距离，脚本用坐标点，大公园要用地图复核。正式 full 仍按 300 m 与 90/70 分档。[标准参考: GB/T 51346-2019 4.3.4; WHO/EURO:2016-3352 4.4（指标定义）、4.1（说明健康收益所需距离尚无共识）]
- **公园名录与养护次序**：每座公园记等级、服务片区、访客与容量、维护值。养护车和预算先保访客多、福祉缺口大的公园；冷清的先查入口与接驳。新建大公园的主入口按来客方向和公交站定。社区公园可优先把景观、社交和自然内容放在一处：斯德哥尔摩 2005–2015 年成交数据中，功能最多的绿地与房价关联最强，儿童游戏类为负、运动类不显著；这是单城市相关结果，地价上涨也会推高租金，居民需要的儿童与运动场地不因此省掉。[标准参考: 城市公园管理办法第6、10条][论文: Czembrowski 2019 PLoS ONE]
- **蓝绿健康与噪声边界（参考概念）**：公园/蓝水是公共健康基础设施，优先可步行、蓝绿共址、高密缺绿与污染/热风险高片区；绿地心理恢复不能替代物理噪声退界——快速路/主干路邻居住区按 09 工具 T4 退界/声屏障/隔音布局为先，绿带和安静活动场地为辅（项目做法）；论文 #52 只验证了绿视与自然声的心理恢复作用；不写 NDVI/死亡率/HR/GRADE 或 dB(A)/绿视率数值。[论文: #19/#52 只支持恢复作用][项目口径；落地归 09/10]
- **公园公共性与容量**：公园分级配置优先补居民日常步行可达的覆盖盲区；已承担避险功能的公园保留相应场地，不被旅游商业/地标挤占，哪座公园承担由防灾要求、安全条件和资源保护价值决定，交 13 定（GB 51192-2016 3.1.7、GB 55014-2021 2.2.5）；公园基址避开污染、地灾、洪泛/行洪通道与危险水体；防护绿地/工业附属绿地/生态保育区不计入日常公园覆盖，也不承受高客流旅游设施（旅游运营归 12）。[标准参考: CJJ/T 85 / GB 51192 / GB 55014][概念参考]

### 4.4 盲区与 UNOBSERVABLE_MANUAL_CHECK 口径

| 指标/字段 | 分类 | 缺失时影响 | 人工查面板/补证 |
|---|---|---|---|
| `education_capacity_enrollment`（各学段容量/在读/饱和度） | blind | 无法官方核验学位饱和度；手填仅 `MANUAL_SUPPLIED_UNVERIFIED` 诊断 | 教育面板各学段容量/在读人数/游戏日期 |
| `births_deaths_counts`（出生/死亡计数） | blind | 统计接口可查同名候选读数；缺单位或统计期时，仍无法把读数作为可比人数 | 人口面板出生/死亡/迁入迁出/年龄结构 |
| `wellbeing_factor_breakdown`（健康/福祉因子明细） | blind | Health vs Well-being 无法分诊 | 幸福度面板负面因子明细/城市服务面板 |
| `leisure_venue_capacity_visitors`（休闲场馆容量/访客数/使用率） | blind | 缺逐设施数据时无法计算项目 >90%/<10% 代理 | 公园/休闲/旅游场馆面板容量与访客/日期 |
| `service_actual_coverage_capacity`（实际服务覆盖/床位/学位/接纳） | blind | 几何覆盖≠实际容量/排队/可达 | 医疗/教育/休闲/服务面板实际容量与拥挤 |
| `building_occupancy_households`（建筑入住率/户数/岗位总数） | blind | 无法直读入住/需求分布 | 建筑/分区入住面板与住宅需求 |
| `transit_daily_riders_capacity`（日客流/满载/班次） | blind | 无法判断公交满载/冷门线/接驳效率 | 公交线路面板客流/满载/班次/游戏日期 |
| `labor_market` / `statistics_crime_rate` | source_direct | 可直读失业、无家可归、年龄结构、分学历岗位、犯罪率（须校验 schema/时效） | — |
| `facility_classification` / `service_distance_coverage` | derived | 由建筑/站点坐标 + 规则半径推算；prefab 误分类或坐标缺失须复核 | 地图/截图核对设施位置与类型 |

- **统一纪律**：任一 blind 字段缺实测即输出 `status=UNOBSERVABLE_MANUAL_CHECK` + `manual_check_hint`（面板名/截图/游戏日期），不得按 0、0% 或“正常”填报；`run_audit.py` 未清理的 UNOBSERVABLE 阻断项使 `build_allowed=false`。人工清障仅对当次 `save_id/run_id/synthetic/revision` 有效，换档/改地形/新 revision 后重扫重验，旧读数作废。[工具: run_audit.py / source_contract.py]

### 4.5 服务故障诊断与验收次序

| 初见信号 | 区分证据 | 优先动作与复测 |
|---|---|---|
| 几何覆盖红灯或设施明明近却用不上 | 请求 `audit_service_coverage.json` 的设施类型、需求点数量、未覆盖点簇与 `coverage_basis`；用道路/步道、过街与实际入口确认是否可达。`coverage_pct` 与 `weighted_coverage_pct` 分别说明计点和权重口径 | 先复核 prefab 误分、被阻断的入口与死路，再补过街/慢行或优化接驳；步行改善后重跑同批需求点覆盖，并看原受影响建筑是否可用 |
| 小学/高中拥挤或办公岗位招不到人 | 小学 `primary_school` 与高中 `middle_school` 是几何代理。教育面板的容量、在读和游戏日期逐学段比对，并与 `labor.jobs.freeByEducation` 交叉。空学位和相应岗位空缺并存时先查教育路径和可达 | 有空位先改接入与阶段衔接；容量确实不足才扩建现有设施或另址。学校按项目冷却复测覆盖、在读/容量和对应教育层级的岗位变化 |
| 较多居民生病但医院容量看似够 | 本机 `medicalclinicsandhospitals` 区分能自行就医的居民与需救护车接送的重症。分别查在治人数和患者容量、救护车、到达路径及幸福度 Health 负项。集中在取水区的新增病例优先交叉 07/09 | 先止污染或修道路服务车通行，再考虑扩大患者容量/车队。复测原受体的健康告警以及用车与床位压力，避免只看城市平均健康 |
| 场馆空闲、超员或闲暇负面 | 同时取 1.7 设施面板的当前访客、容量、Visitor Appeal、养护及入口，查询 Leisure Appeal/Commercial Leisure；商业场所另查供货。Visitor Appeal 面向场所访客，Tourist Appeal 用于游客吸引度 | 先修入口、校验供应和养护，再作分流、增加活动或新建设施。复测相同游戏时段的访客数与容量，多次采样确认，不把单时点占用写成日客流 |

- 向 03/05 交步行缺口与人口增量，向 07/09 交 Health 症状受体与公用风险，向 12 交拥挤场所与时段。新建方案须列实际服务缺口、可用资产与容量证据；无法核验面板时保持待人工。[Paradox：City Services](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/city-services-districts-policies) · [1.7 免费休闲更新](https://www.paradoxinteractive.com/games/cities-skylines-ii/news/park-adventures-free-update)

## 5. 离线来源与适用边界

- 规划复核使用游戏设施坐标、步行网络与面板实读。现实适老研究的行为分类、设施设计尺度和评价指标保留在以下档案。
- 现实设施定额、工程参数、统计模型与样本数据保存在 [公共服务研究笔记](../papers/reading-notes/08-services-safety-waste.md) 和 [转换卡](../standards/CS2_CONVERSION_MAP.md)。

## 6. 提案卡字段与跨局联动

### 6.1 20 行提案卡必填字段（public-services-agent）

- `[依据]` 本册条款 + 证据块（`services`、`education` 人工读数、`labor_market`、`statistics_crime_rate`、`leisure` 可选输入、`buildings`/受体坐标、`roads`/`transit_stops`、`gridmaps`）+ 工具输出（`check_service_coverage.py`、`audit_city_systems.py`、`forecast_trends.py`/`city_growth_check.py`）；盲区注明 `UNOBSERVABLE_MANUAL_CHECK`。[工具: T4]
- `[模式与身份]` 写当前模式 `finite/unlimited` 来源（`logs/save-profile.json`/`detect_game_mode.py`）与 `save_id/run_id/synthetic/revision`；模式未知先暂停询问人类看选项/难度面板，不出建设放行结论。[人工接管]
- `[覆盖与状态]` 列出必查服务覆盖率/设施数/需求点数、缺失服务、盲区簇坐标（8 m 对齐）与补点优先级；明确区分 `BOOTSTRAP`、`DATA_MISSING`、`missing_service`、几何代理 ok/warn/critical；不得把不同状态混写为“100%”。[工具: check_service_coverage.py]
- `[教育]` 各学段容量/在读/饱和度及来源（`MANUAL_SUPPLIED_UNVERIFIED` 手填或人工面板读数、游戏日期）、小学优先处置、新增住宅同步配校、学校 6 个月冷却状态；未核验时不得放行高密住宅扩量。[工具: audit_city_systems.py / forecast_trends.py]
- `[医疗与殡葬]` 生活圈 clinic/hospital 覆盖 + 应急宽覆盖 healthcare/clinic 初筛、人工容量/排队状态、游戏老年组占比/同口径出生死亡/死亡潮触发（`AGING_PRESSURE`/`DEATH_WAVE_RISK`）、医疗/殡葬容量缺口与预留用地；无数据列人工面板核验。[工具: T4][人工接管]
- `[分诊与犯罪链路]` `diagnosis.root_cause=health|wellbeing|mixed|none|UNOBSERVABLE_MANUAL_CHECK`、因子分/映射局；mixed 先 Health；`LOW_WELLBEING_CRIME_LINK` 时按 13 §3.5 分别写明非犯罪福祉缺口、就业和警力调度的证据，只列已证实的缺口；犯罪率缺失标人工核验。[工具: audit_city_systems.py]
- `[休闲与公共空间]` 记录场馆面板访客数与容量、实际入口与步道连接，附已选可放置资产的视觉证据。缺访客数或容量证据时标 `UNOBSERVABLE_MANUAL_CHECK`。[工具: audit_city_systems.py][人工接管]
- `[预算与联动]` 设施 OPEX/CAPEX 与服务预算约束交 06 复核；联动 02/03/05/07/09/10/12/13 的触发项、移交稀疏摘要（坐标/缺口/盲区状态）与回滚槽、复测 KPI（覆盖率、学位饱和度、诊断、福祉因子）。[工具: city_growth_check.py][人工接管]
- `[缺口与审批]` 列明 `UNOBSERVABLE/DATA_MISSING` 字段、人工查面板名、需人类市长审批的 T0 项（拆改建成区/主干路/滨水留白/水坝海岸/地形平整/新片区总规）与重大/跨册需 `redteam-auditor` 压测项；卡片≤20 行，超限退回。[人工接管]

### 6.2 跨局联动矩阵（08 ↔ 02/03/05/07/09/10/12/13）

| 触发条件（08 侧） | 联动对象 | 移交数据与先手动作 | 溯源 |
|---|---|---|---|
| 学位饱和度 >85%/>100%、新增住宅片区或人口增量、老龄化/死亡潮 | 05 landuse-housing-agent | 移交各学段饱和度（人工核验状态）、覆盖盲区、年龄结构；落实 TIA（单次高密≤2 完整街坊、新增人口≤10%–15%、0 人口 bootstrap≤1200、v/c 人工确认≤0.85 或完成路口通畅核实）、分期开发与学位同步 | 工具: audit_city_systems.py / 本手册 |
| 15 分钟教育/医疗/公园覆盖 <70% 或缺失服务、新增住宅片区 | 05（+02/03 按缺口） | 移交缺失服务与最重盲区簇（8 m 对齐）；每新增住宅片区同步核查小学、基层医疗、公园和地面公交服务；保护 15/5 分钟公园与小游园不被挤占 | 工具: check_service_coverage.py |
| 公交站 300/500 m、公交枢纽 1000 m、地铁 800 m 覆盖缺口、冷门线/满载/接驳 | 02 transit-rail-agent | 移交需求点覆盖缺口与未覆盖簇；低票价/加密班次/满载 >90% 先加车；票价干预冷却 2 个月；线路调整按 02 换乘≤1 标准；轨道归独立专项核验，注明实际有无轨道服务 | 工具: check_service_coverage.py / forecast_trends.py |
| 学校/医院主干路冲突、过街/慢行、噪声/停车、P+R、公园步行可达与入口连通 | 03 active-parking-agent | 移交设施/受体坐标与敏感点；优先过街/慢行连续/停车拦截/公交接驳；噪声退界按 09 工具 T4 复核，具体道路/停车动作按 03 | 工具: audit_city_systems.py / 本手册 03 |
| Health 负分（污染/医疗/给排水）、垃圾积压/二次污染、水/电负载与生命线；邮政/电信 | 07 utilities-grid-agent | 移交健康因子负分、垃圾/市政负载与受体清单；Health 红线先治污染源/给排水/医疗扩容；垃圾溢流未解除前不得启用高级工业污染治理或扩高密；邮政/清运设施布点归 07 | 工具: audit_city_systems.py |
| 噪声/污染缓冲、蓝绿骨架/通风、灾害风险/低洼、防灾绿地/避难开敞空间、敏感受体避让 | 09 eco-resilience-agent | 移交学校/医院/住宅/公园受体点与几何保真状态；按 09 工具 T4 缓冲/避难/通道复核；曲线端点几何标 `ENDPOINTS_ONLY` 须人工截图；蓝绿健康/噪声包络归 09/10 | 工具: audit_city_systems.py / 论文: #57 / 本手册 09 |
| 大型公园/文化地标/公共建筑/滨水项目、形态增益、福祉政策与留白 | 10 urban-design-perf-agent + 人类市长 | 先读 aesthetic_redlines、给 2 个备选方案；T0 未批只出方案；大型公建/地标不得挤占 15 分钟公园/小游园/学校/诊所与视线通廊 | 人工接管 / 工具: audit_city_systems.py |
| 公园/休闲容量压力、主客共享冲突、场馆使用率 >90%/<10%、景点/酒店/游客外溢 | 12 tourism-leisure-agent | 移交公共公园覆盖、休闲使用率（若有数据）、游客/商业对公园与住房影响的观测；居民日常公园/学校/诊所优先，不为游客/商业/TOD 挤占公共绿地与设施；旅游本体规则归 12 | 工具: audit_city_systems.py / 本手册 12 |
| `LOW_WELLBEING_CRIME_LINK`、犯罪率缺失、治安/消防/应急/避难覆盖与敏感设施 | 13 public-safety-agent | 08 按 13 §3.5 核非犯罪福祉缺口，只补已证实短缺的福利、休闲、邮政或降噪服务；同时移交学校/医院敏感受体；警察/消防/应急/避难响应与 CPTED/照明归 13，08 不重复计分 | 工具: audit_city_systems.py / 本手册 13 |

> 06 负责税费/预算/补贴/贷款及教育/医疗/公园 OPEX 约束；01/15 负责路网几何与交通组织；11/14 负责产业就业/航空水运接口；跨册冲突按 T0→T5 仲裁，T1 健康/生命线优先于福祉与景观优化，T0 人类审批优先一切效率建议。

## 7. Anti-Patterns

| 严禁 | 连锁后果 | 正确替代 |
|---|---|---|
| 用加公园/商业/娱乐掩盖污染、医疗、给排水 Health 负分 | Health 红线拖延、疾病/医院挤兑 | 先由 07/09 治污染源/给排水，再由 08 补医疗覆盖/容量；不得用福祉设施刷分 |
| 0 人口白纸把服务覆盖率报 100% 或绿灯放行住宅扩量 | 首批居民入住即无学校/诊所/公交，后续被动补建 | 走 `BOOTSTRAP/NOT_APPLICABLE` 基线建议，首批需求点出现后重跑覆盖 |
| 有需求点但设施/数据缺失时套用 BOOTSTRAP 或按 0/100 填报 | 漏判缺设施或掩盖盲区 | 标 `DATA_MISSING`/`missing_service` + `UNOBSERVABLE_MANUAL_CHECK`，人工查面板/补采后重判 |
| 用未核验的 education 手填字段当 source_direct 绿灯 | 学位幻觉，错过扩容周期 | 标 `MANUAL_SUPPLIED_UNVERIFIED`，人工查教育面板回传容量/在读并绑定身份 revision |
| 先划高密住宅后补小学/高中；凭区位预设某一侧学位够用，只给另一侧扩容 | 学位 >100% critical；中心高密区和外围新区都可能超载 | 每新增住宅片区同步核查基本服务；小学优先；教育公平三查（覆盖/容量机会/可负担）；中心与外围分别按实测饱和度扩容 |
| 把 500 m 几何覆盖当作教育公平或把几何覆盖当实际床位/学位容量 | 服务挤兑但报表全绿，中心或外围的学位缺口被掩盖 | 几何覆盖 + 人工容量双证据；学位饱和度、地价/租金可负担与人工面板同时核验 |
| 犯罪率 ≥40% 只加警察局或忽略低福祉根因 | 低福祉—犯罪循环持续，无家可归/公园占用反复 | 按 13 §3.5 分别核非犯罪福祉缺口、就业与警力调度，只补已证实的缺口；治安处置交 13 |
| 冷却期内因短期学位波动反复扩校/撤并 | 政策震荡、预算与土地浪费 | 学校干预冷却 6 个月，`IN_COOLDOWN` 不反向调整，T1 红线除外 |
| 游戏老年组占比 >18% 或同周期死亡人数 >出生人数×1.2 仍不补医疗/殡葬/基本服务继续扩高密 | 死亡潮与医疗/殡葬挤兑 | 核医疗、殡葬容量及公园步行可达性并处理实际缺口，分期开发平滑年龄队列，新增住宅走 TIA |
| 把公园/休闲当纯旅游配套，为 TOD/旅游/地标挤占 15 分钟公园、小游园、学校、诊所 | 居民日常公共空间与福祉被侵蚀，主客冲突 | 居民公共公园/学校/诊所优先；大型公园/地标走 T0 审批；公共绿地/开敞空间保护（含应急避难功能） |
| 只凭公园绿化外观判步行可达或场所有余量 | 可能漏掉入口阻断与场馆拥挤 | 沿道路、步道及过街连接核入口连续性，通过截图查看可放置资产的布置，并用场所面板核当前访客数与容量 |
| 仅以一次实读的项目 >90%/<10% 代理决定兴建或关闭场馆 | 拥挤与空置并存、资源浪费 | >90% 扩容/分流/晴雨天平衡；<10% 先查步行/公交可达性/季节/票价；先对比同类时段的场馆面板、游戏拥挤提示与覆盖情况 |
| 把 15 分钟城市等同于“1000 m 直线半径”或只看单一设施覆盖 | 忽视多中心、混合功能、路网/屏障与真实步行可达 | 检查服务簇完整度 + 多中心混合 + `pathways`/路网连通；半径仅工具 T4 参考 |
| 把绿视率/自然声心理恢复当作物理降噪，或只靠树带减噪 | 噪声暴露与健康风险持续 | 先按 09 工具 T4 物理退界/声屏障/隔音布局，再配连续绿带/安静活动场地；不写 dB(A)/绿视率阈值 |
| 伪造学区房/学校质量、床位/火化能力、休闲容量、Gini/响应分钟等字段；或把 07/12/13 主责内容在 08 重复计分 | 虚假数据/重复计分/责任真空，误导审批 | 标 `UNOBSERVABLE_MANUAL_CHECK` 或归口 07/09/12/13；只保留上游接口、受体清单与概念 |

## 8. 冷启动（0–5000 人）

- **边界区分**：`check_service_coverage.py` 仅在确认现有人口为 0 且无需求点时返回 `BOOTSTRAP`。已有人口（含 1–5000 人）但需求点为空时，返回 `DATA_MISSING` 并阻断，先补采需求。高密住宅 TIA 独立按 05 核街坊、预计入住人数和逐路口证据（v/c 或路口通畅核实）。 [工具: check_service_coverage.py / audit_city_systems.py]
- **启动顺序**：先锁定模式与身份（`finite/unlimited` 查看 `logs/save-profile.json`/`detect_game_mode.py`；无法确认时人工看选项/难度面板）；做基线体检与全量契约校验。零人口零需求点时只输出覆盖基线，仍按 07 核电、水、污水门禁。预留小学、基层医疗、公园、地面公交站用地。 [工具: run_audit.py / check_service_coverage.py][人工接管]
- **P0 0 人口白纸**：服务覆盖 BOOTSTRAP，记录最小路网/水电气三通/首块低密住宅/首批入住重检建议；预留 4 类基本设施用地；不先建高密住宅或高维护费大学/大医院/地标。[工具: T4]
- **P1 首批入住至约 1200 人**：首批需求点出现后重跑覆盖，缺失服务红灯优先补小学/诊所/小游园/公交站；每新增住宅片区同步核查基本服务；做 Health vs Well-being 分诊，Health 先治 Pollution/给排水/医疗；不得把有需求点缺设施当 BOOTSTRAP，不得用公园掩盖 Health 负分。[工具: check_service_coverage.py / audit_city_systems.py]
- **P2 约 1200–5000 人**：学位饱和度 >85% 黄灯、>100% 红灯，小学容量优先；覆盖目标 ≥90% 绿；先报缺失服务，再按未覆盖需求点数选择补点；教育容量与福祉/犯罪/休闲/出生死亡缺实测一律人工查面板；不因 RCI 高或人口目标放宽学位/覆盖红线，不先建办公后补学校，不把几何覆盖当实际容量。[工具: audit_city_systems.py][人工接管]

### 8.1 人机手操接力（不对人类提脚本名）

- **触发暂停**：模式未知、关键字段 `UNOBSERVABLE`、桥接离线、属 T0 人类审批（拆建成区/改主干路立交/动滨水天际线或留白/水坝海岸/地形平整/新片区总规）或 CS2MCP 不支持的复杂操作。[人工接管]
- **接力原则**：人类市长只需用自然语言说明目标或报读面板数值/截图，不需输入脚本名或技术参数；主控内部完成工具映射、权限校验与提案卡生成，不把操作成本转嫁给用户。[人工接管]
- **人类操作清单（08 侧）**：① 游戏内『选项/难度』确认 `finite/unlimited`；② 教育面板各学段容量/在读；③ 幸福度因子明细与城市服务负面因子；④ 医疗/教育/休闲/公园实际容量/排队/使用状态；⑤ 人口面板出生/死亡/年龄结构；⑥ 休闲/旅游场馆容量与访客；⑦ 曲线道路噪声几何或不支持操作截图留证。[人工接管]
- **回传格式与放行**：按同一存档身份记录面板、适用范围、游戏内日期、读数和单位或截图、证据引用及通过/异常结论。原始快照保持原生字段，仅对已有同口径通过证据的对应项作 CLI 确认并重跑体检。异常走健康阻断或暂停派工；看不到读数时继续报盲区。体检摘要中的确认标记须与附件一起核对，T0 另行批准。[工具: run_audit.py][人工接管]

## 9. 来源与复核记录

- **阅读程度口径**：按 `docs/standards/READING_LEDGER.json` 登记。全读=有关章节全部读过；选读=只读了部分章节，本册只引用读过的部分。
- **标准与指南**：全读——GB 50180-2018、GB/T 51346-2019、GB 55014-2021、CJJ/T 85-2017、CJJ/T 141-2010、建标 163-2013、建科规〔2020〕7号附件、完整居住社区建设指南（2021）、GB 50137-2011、自然资发〔2023〕234 号、GB 3096-2008、GB 51080-2015、GB/T 50337-2018；选读——GB/T 51328-2018、GB 51192-2016、GB 51143-2015（2021 年版）、WHO/EURO:2016-3352、UN-Habitat 城市监测框架（2022）。其中 GB 50137、GB 3096、GB 51080、GB/T 50337、GB 51143 在本册只作接口，数值归 05/07/09/13。
- **法规（全读）**：义务教育法（2018 修正）、基本医疗卫生与健康促进法（2019）、殡葬管理条例（国务院令第824号，2025 修订）、城市公园管理办法（住建部令第59号，2024）。
- **论文**：全读——McGrail 2012、Wang 2022、Chambers 2020、Beuchert 2018（2016 年 IZA 工作稿）、Czembrowski 2019；选读——#02 Jiang 2026、#19 Wang 2025、#29 Erturk 2024、#40 Zhang 2023、#41 Dong 2025、#44 Lima & Costa 2023、#49 Xu 2018、#52 Jin 2026、#57 Zhou 2025。#54、#59 两篇固废论文没有支撑本册任何条款，不列为本册来源；转换表把它们归口 07。
- **笔记位置**：`docs/papers/reading-notes/08-services-safety-waste.md`、`04-transit-active-tod.md`、`07-ecology-climate-energy.md` 与 `2026-12-*.md`；`docs/standards/reading-notes/05-landuse-housing-tia.md`、`07-09-13-municipal-eco-safety.md`、`11-12-14-industry-tourism-transport.md` 与 `2026-12-*.md`；转换卡见 `docs/standards/CS2_CONVERSION_MAP.md`。
- **机制/工具真源**：`cities2-kb`（Education、Healthcare、Deathcare、Parks & Recreation、Happiness、Crime、Citizen Wealth、Welfare Office、Population 等百科机制）；`scripts/check_service_coverage.py`（`RULES_M`、`REQUIRED_DEFAULT`、90/70 分档、200 m 盲区网格/8 m 对齐/12 条默认建议）；`scripts/audit_city_systems.py`（教育饱和度/`MANUAL_SUPPLIED_UNVERIFIED`、`AGING_PRESSURE`、`DEATH_WAVE_RISK`、`SCHOOL_RADIUS`、Health/Wellbeing 因子键与 `diagnosis`、`LEISURE_OVERCROWDED/LEISURE_UNDERUSED`、`LOW_WELLBEING_CRIME_LINK`）；`scripts/forecast_trends.py`（`DEFAULT_TH`、`COOLDOWN_DEFAULTS school=6`、`IN_COOLDOWN/rollback_blocked`）；`scripts/source_contract.py`（blind/derived/source_direct 契约与面板提示）；`docs/standards/CS2_CONVERSION_MAP.md`、`docs/standards/COLLATION_RULES.md`、`docs/standards/TAXONOMY_REVIEW.md`。
- **封板记录**：2026-12-20 封板为 `AUDITED`，只对应当时版本；设施容量与效果随游戏版本变化，以当前面板实测为准。
- **数据边界补充（`cs2_inspect`）**：逐实体 `cs2_inspect` 可读取部分租户/住户摘要（`renterCount`/`renters[]`/`employees`），但 list/快照仍无完整入住容量、入住率、总户数/总岗位；需同 revision 实体索引与人工核验，不得据此推断全城入住率/就业或报绿灯。
