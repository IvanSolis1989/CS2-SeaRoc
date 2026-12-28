# 规划院手册总路由 INDEX

> 当前审核状态：**DRAFT / 本次施工口径已通过独立文档复核，未实机验证**。既有 Steam build `26983845`（1.7.0f1）的档案见 [逐册五维复核与实机清单](../../logs/manual-audit-report.md#build-26983845-five-dimension-audit)、[本机版本证据](../research/cs2-build-26983845.md) 和 [原文档案复核](../standards/ARCHIVE_REVIEW.md)。实机验收及封板由市长另行裁定。
> 历史审核状态：**AUDITED / 已封板**。2026-12-20 人类市长批准上一离线版本，独立 `redteam-auditor` 当时报告 P0=0、P1=0。原批准和剩余披露见 `logs/manual-audit-report.md`。阅读台账和转换卡在 `docs/standards/`。
> 加载纪律：严禁通读全部分册；先查本页，按工种仅加载 1–2 本对应分册。1 格 = 8 m，最大可生长地块 6×6 格。[机制: cities2-kb]
> **CS2 适配铁律（固化）**：手册只写 CS2 真正模拟、能对应游戏面板/快照字段/`scripts/` 工具的机制、规则与概念；CS2 不模拟的现实工程/施工/设备/无字段指标（管道埋深、配筋、压实度、消防水压、dB(A) 直判、L/(人·d) 等）**不得写入手册**。标准/论文入册前必须先按 `docs/standards/COLLATION_RULES.md` 读完条款所在章节并登记阅读台账（`READING_LEDGER.json`），再完成转换卡（`CS2_CONVERSION_MAP.md`）；无法转换的标 `excluded_non_cs2` / `参考概念`。
> 档案库定位：`docs/standards/` 与 `docs/papers/` 是离线编纂与红队溯源档案库，仅用于离线编纂、红队复核或人类市长明确要求溯源时查证；日常建城 15 个规划局**默认直接依据各自静态缓存分册（01–15）决策**，不主动 Grep/Glob/通读原文标准或论文，避免延迟与上下文污染。

## 15 分册路由表（按 CS2 模拟系统单一主责）
| # | 分册 | 专职 Agent | 核心议题 |
|---|---|---|---|
| 01 | 01-highway-and-grid.md | road-network-agent | 路网骨架/等级/几何、高速/高架/地下环道、匝道与交织、曲线保真、Z 轴分层 |
| 02 | 02-rail-and-transit.md | transit-rail-agent | 公交/出租/电车/地铁/客运火车、换乘≤1、TOD、票价/频率、枢纽接驳 |
| 03 | 03-active-and-parking.md | active-parking-agent | 3×3 超级街区、慢行/过街/自行车、路内停车与寻泊、P+R、15 分钟可达性 |
| 04 | 04-freight-and-ports.md | freight-logistics-agent | 陆路货运：货车/货运铁路/物流园区/仓储/重卡禁行/陆侧集疏运（港口机场本体归 14） |
| 05 | 05-zoning-and-housing.md | landuse-housing-agent | 用地/区划类型密度、地价/租金、住房阶梯/无家可归、生活圈配建、TIA、增长时序 |
| 06 | 06-economy-and-fiscal.md | economy-fiscal-agent | 预算/OPEX/CAPEX、分类税费/服务费/补贴/贷款、公司经济、需求与就业 |
| 07 | 07-utilities-lifelines.md | utilities-grid-agent | 电力、给排水、污水、垃圾、邮政、电信、卫星站、市政冗余与养护 |
| 08 | 08-society-and-services.md | public-services-agent | 教育/科研、医疗/殡葬、福祉/幸福度、公共服务覆盖、公园休闲容量、人口结构 |
| 09 | 09-ecology-and-resilience.md | eco-resilience-agent | 空气/水/土/噪声污染、蓝绿/通风、气候季节、自然灾害风险与空间韧性 |
| 10 | 10-aesthetics-policy-perf.md | urban-design-perf-agent | 横向：滨水/天际线/城市设计 T0、设计审查、政策组合复核、20 万+ CPU/寻路算力红线 |
| 11 | 11-industry-and-resources.md | industry-resources-agent | 专门化工业/农林矿油渔、资源枯竭、加工制造/供应链、进出口、工业就业与污染边界 |
| 12 | 12-tourism-and-leisure.md | tourism-leisure-agent | 旅游吸引力、酒店/Lodging、景点/地标、休闲目的地、Park Adventures、承载力与地价外溢 |
| 13 | 13-public-safety-and-emergency.md | public-safety-agent | 警察/犯罪/行政、消防与救援、应急避难与响应覆盖、CPTED/照明/公平 |
| 14 | 14-aviation-and-maritime.md | aviation-maritime-agent | 机场/客运货运飞机、轮渡/客船/货船/油轮、港口/航道、噪声与滨水海岸约束 |
| 15 | 15-traffic-control-and-lanes.md | traffic-control-agent | 交通组织/交规、红绿灯/路口控制、车道配置/单行/环岛/限速、事故与养护、寻路行为 |

> 边界：01 管“建什么路/网络几何”，15 管“路怎么用/灯与车道”；04 管陆路货运/铁路，14 管机场/港口/船舶/飞机；09 管灾害风险源/空间韧性，13 管应急响应服务/避难；05 管区划/土地/住房，06 管税费/预算/贷款，10 只做横向设计与性能红线。

## 平台与工程专员（4 席）
| Agent | 权限 | 职责 |
|---|---|---|
| snapshot-analyst | CS2MCP 只读感知 + Python | 采数 → validate_snapshot_schema → 全套 scripts → timeseries.jsonl + forecast_trends |
| builder-ops | CS2MCP 唯一写权限（Single-Writer） | 持锁 → 每批一次可恢复基准档 → 逐项原生预演、施工及读回 → 批后保存、更新台账；结果未定不重发 |
| carto-visual-inspector | CS2MCP 相机/截图只读 + render_planning_map | 2D 专题图 + 多模态视觉复核 |
| redteam-auditor | 只读核查，路径级仅写审计报告 | 五维复核与重大方案压测，记录候选身份、缺陷和复验范围 |

## 六级法定冲突仲裁金字塔（T0 最高 → T5 最低）
| 级别 | 规则 | 典型裁决 |
|---|---|---|
| T0 | 人类市长审批的安全/红线/美学命令 | 拆改现有设施和地标（自长建筑除外）、滨水留白、水坝/海岸 `[人工审定]` 一票否决 |
| T1 | 硬性安全与生命线底线 | 40 MW/冬季电力/给排流向/防灾/污染红线优先于任何开发 |
| T2 | 已转换的国标与行标规则（经 CS2 转换卡，数值只作标准参考） | CJJ 37/GB 50647 交叉口组织、GB 50180 公共设施、GB 3096 声环境退界概念 |
| T3 | 双轨模式纪律 | finite 现金流/OPEX；unlimited 骨架先行+微观健康 |
| T4 | 本手册分册专项阈值/工具常量/论文结论 | 脚本常量与转换后的游戏内阈值（不一致以脚本常量为准并回写手册） |
| T5 | 效率与体验优化 | 舒适度/美观/成本优化建议，冲突时让位 T0–T4 |

## 联审规则（跨册耦合）
- 高级工业污染治理政策 → 先联审 07 垃圾处理余量/清运能力与 09 污染风险，再评估政策。
- 高密 TOD/商业加密 → 联审 02/03/06/08/09/15：换乘≤1、P+R、声环境退界、学位/邮政/休闲、TIA、路口通行能力。
- 重卡禁行/燃油禁行 → 联审 04 替代货运走廊、14 港口/机场陆侧集疏运与 02/03 公交覆盖；缺替代不得启用。
- 产业/资源/旅游/门户项目 → 联审 11/12/14：资源消耗、供应链、旅游承载力、机场/港口噪声缓冲与陆侧交通。
- 公共安全/应急 → 联审 13/09/07/15：消防/警察覆盖、灾害风险、生命线、应急车辆通道。
- 开启桥/水坝/海岸/地形平整 → 01/09/14 `[人工接管/人工审定]`，人类市长审批 + 基准档 + 2D 视觉复核。
- 新增或修订国标、论文或上游 CS2MCP 时，先补阅读台账和转换卡，再由独立红队复核。复审及同版回归通过后更新离线进度，实机验收与封板由市长另行裁定。

## 已批准工程的执行口径

- 每单核批准与直接前序，已完成的有效会诊沿用。面积 20 ha、道路 3 km、累计小期的 80% 重合比例 和材料篇幅均取消为重复会诊或开工条件。重大项目继续按适用范围走 T0、TIA、可信 v/c 与签字。
- 仅由施工员持单写锁施工。每批保存一次可恢复基准，每完成 5 座设施或一批划区，另存进度。执行本单原生预演，核受保护对象并读回实际结果。单项失败只影响它和直接依赖项。拆改按已批准范围和现有保护执行，取消拆前模拟试建和全批预演一票否决。动作结果未知时保留现场，不重发。
- 首次读到直接相关的死锁、缺水、缺电或倒灌即停止相关施工。全城监测和抢修并行办理，已获批且已证独立的工作按正常守卫推进。取消固定批间隔、12 小时快照等待、24/48 小时等待和两次停稳条件。
- 每千含迁入人口行驶车辆 ≤30 仅适用于原批准明确覆盖的连续放量批次。瓶颈上限、暴涨与死锁按本单适用批准和相关证据处理。停驶数量及 F03–06、F09、F13、F14、F16、F17、F25 只提示；当前住宅放量暂缓。具体见 [05 分册](05-zoning-and-housing.md#36-成片划区的放量与停手)。
- 现场只用现装 .8 已确认存在的入口。各分册带明示版本的其他读数或工具保留为历史证据，能力未确认时按现有人工或待核规则处理。

## 工具与快照契约
- 所有脚本输出精简 JSON；`logs/snapshot/raw_*.json` 只由 snapshot-analyst 读取；主控只读 `audit_*.json` 与 20 行提案卡。
- 身份契约：画像/快照/审计/时序/地图/决策/工单统一绑定 `save_id`/`run_id`/`synthetic`/`revision`；正式 `logs/` 只放真机数据（`synthetic:false`），离线 demo 独立放 `logs/demo/`，缺失或不一致硬阻断。独立 CLI（`find_buildable_zone`/`audit_road_hierarchy`/`check_service_coverage`/`city_growth_check`/`audit_multimodal_transit`/`audit_city_systems`/`forecast_trends`/`spatial_registry`/`session_ledger`/`render_dashboard`/`work_order_lock`）必须显式传 `--save-id`/`--run-id`/`--synthetic`/`--revision` 完整身份；`--allow-legacy` 仅诊断（`diagnostic_only=true`），不得作为正式审计/施工依据。
- run_id 与版本：**显式 `--run-id <run_id>` 严格单 run 过滤；缺省不传 `--run-id` 时同 `save_id`+`synthetic` 多 run 历史行全部参与斜率**；summary/map_receipt/decisions 绑定当前 `run_id`。`economy_mode` 画像按 `save_id`+`synthetic` 持久，**跨 revision 复用不失效**；`profile.revision` 仅记录最近一次确认，**不得因 `profile.revision` 与 current summary revision 不同而阻断**；current snapshot/audit_summary/map_receipt/timeseries/decisions 必须同当前 `revision`，跨 revision 改动须新 run 全量重扫、归档旧 revision 时序，旧 revision 产物失效不得接力。dashboard 即使仅画像 profile-only 也必须显式完整 `run_id`。
- **全城体检**：沿用 `--profile full` 的覆盖、身份和列表计数校验，保留原健康、学位、预测、企业、人工核对表和补缺优先级记录。已批准的独立工程仅按工单核直接依赖，以上无关结果只记录。缺块、身份失配和工程相关证据未知照实标记。服务覆盖只有确认零居民且无需求点才记 `BOOTSTRAP`；其他缺证计 `DATA_MISSING`。
- 工单锁：`python scripts/work_order_lock.py acquire --owner builder-ops --save-id <save_id> --run-id <run_id> --wo-id <wo_id> --synthetic false --revision <revision>`；锁字段 `owner/token/save_id/run_id/wo_id/synthetic/revision/pid/timestamp`，`revision` 必须为正整数 ≥1（缺失/0/负数/非整数拒绝）；`release --token <token>` 凭持锁 token，`status` 只读，空闲不得遗留 `logs/work-order.lock`；桥接写 POST 校验锁内 revision。
- 几何保真：道路中心线仅端点时标 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`，弦线不得用于曲线几何/噪声/穿区/视觉绿灯，必须人工截图复核；人工改动后按新 revision 全量重扫并作废旧空间项。
- 施工后必须更新 `logs/spatial-registry.json` 与 `logs/work-order-state.json`，并出 `logs/maps/` 2D 审计图。

## 资料整理与阅读登记入口
- 资料整理规则：`docs/standards/COLLATION_RULES.md`；完整原文清单/哈希：`docs/standards/sources.json` 与 `docs/standards/README.md`；扫描件旋转/纠偏/OCR 与 HTML 内嵌图表转写：`scripts/archive_ocr.py`、`docs/standards/_ocr/`、`docs/standards/_html_assets/`（本地派生，Git 忽略）。
- 分类复核：`docs/standards/TAXONOMY_REVIEW.md`；转换卡：`docs/standards/CS2_CONVERSION_MAP.md`；阅读台账：`docs/standards/READING_LEDGER.json`（按章节登记全读、选读、扫读，并列出没有全读的章节）。手册条款的来源分三类：标准和法规、论文、游戏机制与项目脚本；国标数值只作标准参考，不是游戏硬红线。
