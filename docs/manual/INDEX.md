# 规划院手册总路由 INDEX

> 审核状态：**DRAFT / PENDING_REAUDIT**（01–10 分册已重建截断/重复补行并按源码真值、相对地形抬升 z_layer 与曲线 ENDPOINTS_ONLY 规则修订；**待独立 `redteam-auditor` 五维复核**，复核前不得变更审核状态；既有记录见 `logs/manual-audit-report.md`）
> 加载纪律：严禁通读全部分册；先查本页，按工种仅加载 1–2 本对应分册。1 格 = 8 m，最大可生长地块 6×6 格。[机制: cities2-kb]
> 行限政策（软区间）：分册建议 **200–500 行**，仅作编写建议、不是硬门禁；**严禁为凑行数截断句子或砍关键阈值**，内容与阈值完整性优先于篇幅，不得以行数越界退回或否定分册。
> 档案库定位：`docs/standards/` 与 `docs/papers/` 是离线编纂与红队溯源档案库，仅用于离线编纂、红队复核或人类市长明确要求溯源时查证；日常建城 10 个规划局**默认直接依据各自静态缓存分册（01–10）决策**，不主动 Grep/Glob/通读原文标准或论文，避免延迟与上下文污染。
> 缓存延迟原则：日常提案卡直接引用本局绑定的静态缓存分册与本页仲裁金字塔；分册缺条款或需核验游戏机制时才单次精准调用 cities2-kb，不批量灌入长文档、不递归回查原文档案库。

## 10 分册路由表
| # | 分册 | 专职 Agent | 核心议题 |
|---|---|---|---|
| 01 | 01-highway-and-grid.md | road-network-agent | 四级路网、高速/高架/地下环道、交织/匝道、排队溢出、过境剥离、空间句法、开启桥禁区、四维寻路 |
| 02 | 02-rail-and-transit.md | transit-rail-agent | 地铁/轻轨/国铁、TOD、换乘≤1、高频短线接驳、冷门单车、出租车接驳 |
| 03 | 03-active-and-parking.md | active-parking-agent | 3×3 超级街区、立体过街、CROW 自行车快线、Bike+Rail、寻泊治理、P+R |
| 04 | 04-freight-and-ports.md | freight-logistics-agent | 客货分离、货运廊道、模块化港口/铁路终端、重卡禁行联动 |
| 05 | 05-zoning-and-housing.md | landuse-housing-agent | LUTI、Economy 2.0 租金、小地块控租、地价防火墙、住房阶梯、TIA、分期防搬家/死亡潮 |
| 06 | 06-economy-and-fiscal.md | economy-fiscal-agent | 双轨财政、OPEX/CAPEX、供应链闭环、资源枯竭、旅游/Lodging、Park Adventures、税率/补贴/票价、地图格维护费 |
| 07 | 07-utilities-lifelines.md | utilities-grid-agent | 40 MW 低压、高压环网/N-1、冬季峰值、光伏阴天 -25%、给排水、邮政三级、卫星站、垃圾二次污染 |
| 08 | 08-society-and-services.md | public-services-agent | 教育漏斗、15 分钟盲区、Health vs Well-being 分诊、低福祉→犯罪→福利院、老中青权重、晴雨休闲平衡 |
| 09 | 09-ecology-and-resilience.md | eco-resilience-agent | GB 3096 退界、五维污染、含水层/沃土/渔场、通风廊道、防灾冗余、割边/割点、冰雹/林火、动态水文水坝 `[人工审定]` |
| 10 | 10-aesthetics-policy-perf.md | urban-design-perf-agent | 滨水退界/天际线、人类市长拍板、区划政策组合、地标、20 万+ CPU 算力红线 |

## 平台与工程专员（4 席）
| Agent | 权限 | 职责 |
|---|---|---|
| snapshot-analyst | CS2MCP 只读感知 + Python | 采数 → validate_snapshot_schema → 全套 scripts → timeseries.jsonl + forecast_trends |
| builder-ops | CS2MCP 唯一写权限（Single-Writer） | 暂停锁定 → pre_wo 基准档 → dryRun → 串行施工 → 失败 2 次熔断 → 更新台账/空间注册表 |
| carto-visual-inspector | CS2MCP 相机/截图只读 + render_planning_map | 2D 专题图 + 多模态视觉复核 |
| redteam-auditor | 绝对只读 | 五维对抗审计 + 重大方案压测；P0 清零才可实战 |

## 六级法定冲突仲裁金字塔（T0 最高 → T5 最低）
| 级别 | 规则 | 典型裁决 |
|---|---|---|
| T0 | 人类市长审批的安全/红线/美学命令 | 拆改、滨水留白、水坝/海岸 `[人工审定]` 一票否决 |
| T1 | 硬性安全与生命线底线 | 40 MW/冬季电力/给排流向/防灾/污染红线优先于任何开发 |
| T2 | 上位国标强制条文 | CJJ 37 交叉口/GB 50180 公共绿地/GB 3096 声环境退界 |
| T3 | 双轨模式纪律 | finite 现金流/OPEX；unlimited 骨架先行+微观健康 |
| T4 | 本手册分册专项阈值/论文结论 | 分册硬指标与工具默认常量（不一致以脚本常量为准并回写手册） |
| T5 | 效率与体验优化 | 舒适度/美观/成本优化建议，冲突时让位 T0–T4 |

## 联审规则（跨册耦合）
- 高级工业污染治理政策 → 先联审 07 册垃圾处理余量/清运能力（防垃圾暴增二次污染），再评估政策。
- 高密 TOD/商业加密 → 联审 02/03/06/08/09：换乘≤1、P+R、声环境退界、学位/邮政/休闲、TIA 余量。
- 重卡禁行/燃油禁行 → 联审 04 替代货运走廊与 02/03 公交覆盖；缺替代不得启用。
- 开启桥/水坝/海岸/地形平整 → 01/09 `[人工接管/人工审定]`，人类市长审批 + 基准档 + 2D 视觉复核。
- 新增/修订国标/论文/上游 CS2MCP → redteam-auditor 五维审计 P0 清零并完成独立复核后才可变更本页审核状态。

## 工具与快照契约
- 所有脚本输出精简 JSON；`logs/snapshot/raw_*.json` 只由 snapshot-analyst 读取；主控只读 `audit_*.json` 与 20 行提案卡。
- 身份契约：画像/快照/审计/时序/地图/决策/工单统一绑定 `save_id`/`run_id`/`synthetic`/`revision`；正式 `logs/` 只放真机数据（`synthetic:false`），离线 demo 独立放 `logs/demo/`，缺失或不一致硬阻断。独立 CLI（`find_buildable_zone`/`audit_road_hierarchy`/`check_service_coverage`/`city_growth_check`/`audit_multimodal_transit`/`audit_city_systems`/`forecast_trends`/`spatial_registry`/`session_ledger`/`render_dashboard`/`work_order_lock`）必须显式传 `--save-id`/`--run-id`/`--synthetic`/`--revision` 完整身份；`--allow-legacy` 仅诊断（`diagnostic_only=true`），不得作为正式审计/施工依据。
- run_id 与版本：**显式 `--run-id <run_id>` 严格单 run 过滤；缺省不传 `--run-id` 时同 `save_id`+`synthetic` 多 run 历史行全部参与斜率**；summary/map_receipt/decisions 绑定当前 `run_id`。`economy_mode` 画像按 `save_id`+`synthetic` 持久，**跨 revision 复用不失效**；`profile.revision` 仅记录最近一次确认，**不得因 `profile.revision` 与 current summary revision 不同而阻断**；current snapshot/audit_summary/map_receipt/timeseries/decisions 必须同当前 `revision`，跨 revision 改动须新 run 全量重扫、归档旧 revision 时序，旧 revision 产物失效不得接力。dashboard 即使仅画像 profile-only 也必须显式完整 `run_id`。
- 覆盖与健康门禁：仅 `--profile full` 可输出施工放行语义 `build_allowed`；full 必须含全部 19 个 `FULL_REQUIRED_BLOCKS`（`state`、`city_overview`、`budget`、`demand`、`services`、`labor`、`roads`、`buildings`、`terrain`、`gridmaps`、`zoning`、`notifications`、`traffic`、`vehicles`、`road_graph`、`transit_stops`、`transit_lines`、`production`、`resources`）且列表计数一致，缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行；任一专项 `health_ok=false` 阻断 build。`service_coverage` 无需求点仅人口 0–5000 且确无需求点为 `BOOTSTRAP`（不得伪造 100% 覆盖），人口缺失或 >5000（如 26000）为 `DATA_MISSING`、health_ok=false 阻断。
- 工单锁：`python scripts/work_order_lock.py acquire --owner builder-ops --save-id <save_id> --run-id <run_id> --wo-id <wo_id> --synthetic false --revision <revision>`；锁字段 `owner/token/save_id/run_id/wo_id/synthetic/revision/pid/timestamp`，`revision` 必须为正整数 ≥1（缺失/0/负数/非整数拒绝）；`release --token <token>` 凭持锁 token，`status` 只读，空闲不得遗留 `logs/work-order.lock`；桥接写 POST 校验锁内 revision。
- 几何保真：道路中心线仅端点时标 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`，弦线不得用于曲线几何/噪声/穿区/视觉绿灯，必须人工截图复核；人工改动后按新 revision 全量重扫并作废旧空间项。
- 施工后必须更新 `logs/spatial-registry.json` 与 `logs/work-order-state.json`，并出 `logs/maps/` 2D 审计图。
