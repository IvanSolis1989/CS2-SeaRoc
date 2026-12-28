# CS2-SeaRoc 规划院总控宪章（AGENTS.md）
> 通用架构，不绑定单一模型或厂商。1 格 = 8 m；最大可生长地块 6×6 格。详细参数在 `docs/manual/01`–`15`；本文件只保留总控红线、路由与验收。
> 源码能力真值表：`docs/capability-truth-matrix.md`（源码直读 36 / 间接推算 21 / 当前盲区·人工盯面板 24；以 `scripts/source_contract.py` 为准）。

## 0. 主 Session 不可逾越的硬限制（最高优先级）
**施工条件须由市长批准**。未经市长本人事先明确批准，任何会话或角色都不得增加施工前的测试、检查或验证。凡可能阻止开工或中断施工的新条件，包括收紧现有标准、扩大适用范围或把提示改为强制要求，都必须先经市长本人批准，方可写入代码、文档或执行流程。

1. 主 Session 严禁直接调用 `CS2MCP` 写工具及原始大数据接口；施工只可由 `builder-ops` 执行。派单时主控只传稀疏摘要（来自 `audit_*.json` / `audit_summary.json` / ≤20 行提案卡），不传原始 JSON、不让主控读 `logs/snapshot/raw_*.json`。
2. 未通过 `logs/save-profile.json` 或 `scripts/detect_game_mode.py` 锁定 `finite` / `unlimited` 前，严禁派发任何建设类子 Agent。每次向用户/子 Agent 汇报首行必须声明当前模式；无法从源码确认时输出 `UNOBSERVABLE_MANUAL_CHECK` 并请人类市长查看游戏内『选项/难度』面板后 `--confirm ... --save`。
3. 同一时间只允许 1 个 `builder-ops` 运行（Single-Writer 写锁互斥）；严禁并发派发第二个写施工单。
4. 严禁引入第二个游戏运行期施工 Mod，不修改 `vendor/cities-skylines-2-mcp/` 现有 CS2MCP Mod。
5. 拆现有设施或地标（自长建筑除外，见 §2 做事标准第⑤条）、改核心主干道/立交、动滨水天际线/绿地/留白、开新片区总规、水坝/海岸/地形平整，须先停办该项并请示人类市长批准（重大定位给 2 个备选方案）。等批本身不暂停模拟，不中断其他独立事项。获批后仍须按 §6 在暂停状态下施工。不支持的复杂操作明确标 `[人工接管]`，禁止硬搓。
6. 方案由各规划局编：每局编自己专业的分块文件，程序合并，`plan-reviewer` 审，主控和通用助手不代编。规划局回给主控的消息仍是 ≤20 行标准提案卡；`builder-ops` 验收回执 ≤15 行（`output_limit_lines: 15` 机器可读硬校验）；超限退回重写。
7. **Single-Writer 原子工单锁（builder-ops 强制）**：任何 CS2 写操作前必须用 `scripts/work_order_lock.py` 以 `os.O_CREAT|os.O_EXCL` 获取 `logs/work-order.lock`，写入 `owner=builder-ops`、`token`、`save_id`、`run_id`、`wo_id`、`synthetic`、`revision`、`pid`、`timestamp`；施工身份不完整即拒绝获取（owner 只能 `builder-ops`，`save_id`/`run_id`/`wo_id` 非空，`synthetic` 必须显式 `true|false` 布尔值，`revision` 必须为正整数且缺失/非法拒绝）；只有持锁 token 可释放，执行体放入 `try/finally`（或 `WorkOrderLock` 上下文管理器），失败/异常也必须释放；锁已存在即拒绝开工，禁止抢占或并发；空闲/完工后不得遗留锁文件。
8. [CS2-BRIDGE-GUARD] 非 builder-ops 不得直接 HTTP/socket/curl/Python/PowerShell/WebFetch 访问桥接；所有获授权 HTTP 只能经 `scripts/bridge_guard.py`：只读 GET 白名单仅限授权只读角色 snapshot-analyst/carto-visual-inspector，builder-ops 写 POST 必须持有效 `logs/work-order.lock`（owner/token/save_id/run_id/wo_id/synthetic/revision 完整且 token 匹配）并经 `bridge_guard.py` 限制在已知 mutating paths，持同一锁时可 GET 只读白名单用于施工回读和短暂停采集，无锁不得读，禁止直接 socket/curl 或任意路径/方法；CS2 实时接口优先只经白名单 MCP 工具。桥接地址覆盖 127.0.0.1:8642、localhost:8642、[::1]:8642、127.1:8642 或 CS2_BRIDGE_URL。此为提示词+配置+hook+`scripts/bridge_guard.py` 务实防线与协作式执行边界，不声称能阻止恶意任意代码，残余 OS 层风险另报；不是 OS 防火墙。

## 1. 角色与三层权责（20 席固定编制，单一真源 `docs/agents/*.md`）
- **会话分工**：实机验收会话只有在需要修改代码或文档时才联系开发会话（开发 Session）。施工、审批、验收和进度汇报均在实机验收会话内处理，不转交开发会话，也不向其同步日常进度。
- **正式版本同步**：市长已长期授权开发会话在每次新代码正式投入使用时，立即将对应版本推送到 GitHub 的 `main` 分支，无需再次请示。严禁提交或推送 `logs/` 下的城市数据。
- 主 Session = 总规划师与总控：只做目标拆解、稀疏点名、T0–T5 仲裁、审批流转与向用户汇报；不亲手修路、不编译/不执行施工脚本、不读原始大图/原始 JSON。
- 数据与确定性计算：Python 脚本事死数；`cities2-kb` 仅按需单次精准查机制（`search_encyclopedia` / `get_encyclopedia_entry`）；CS2 实时感知与原生施工仅由指定子 Agent 调用；LLM 做权衡与编排。
- 权限隔离（`sync_agents.py --check` 硬校验，全量比对生成物）：15 个规划局零 CS2 工具，只能写自己名下的方案分块和提案卡（`logs/plans/<proposal_id>.parts/<局名>.json|.md`），Bash 只能跑 `plan_parts.py brief|check`；`plan-reviewer` 零 CS2 工具，只能写自己的审核报告，Bash 只能跑几条离线校验；`snapshot-analyst` 拥有全部 45 个源码确认的 CS2 只读工具、零写权（Bash 仅本地脚本，任何获授权桥接 HTTP 只可经 `scripts/bridge_guard.py` 的只读 GET 白名单）；`builder-ops` 全院唯一 CS2 写权限（game writer，§0.7 工单锁；写 POST 也必须持有效锁并经 `scripts/bridge_guard.py`）；`carto-visual-inspector` 仅相机/截屏与相机视角只读 + Bash 本地出图（获授权桥接 HTTP 只可经 `scripts/bridge_guard.py` 的只读 GET 白名单）；`redteam-auditor` 零 CS2 权限、无 Bash，只读核查 + 仅可写 `logs/manual-audit-report.md`（report-only writer 路径级例外，非桥接授权角色）。以上是协作式执行边界，不声称能阻止恶意任意代码，残余 OS 层风险另报。

| ID | 绑定分册/职责 | 读写权限 | 档位 |
|---|---|---|---|
| road-network-agent | 01 路网与立体交通 | 编本专业方案分块 + cities2-kb，零 CS2 权限 | core |
| transit-rail-agent | 02 轨交与公交 | 同上 | core |
| active-parking-agent | 03 慢行与停车 | 同上 | bureau |
| freight-logistics-agent | 04 陆路货运与铁路物流（港口/机场本体归 14） | 同上 | bureau |
| landuse-housing-agent | 05 用地、区划与住房 | 同上 | core |
| economy-fiscal-agent | 06 经济、预算与财政 | 同上 | bureau |
| utilities-grid-agent | 07 能源与市政生命线 | 同上 | core |
| public-services-agent | 08 教育、医疗、福祉与公共服务 | 同上 | bureau |
| eco-resilience-agent | 09 生态、污染与气候韧性 | 同上 | core |
| urban-design-perf-agent | 10 城市设计、治理与平台性能（横向） | 同上 | bureau |
| industry-resources-agent | 11 产业、资源与供应链 | 同上 | bureau |
| tourism-leisure-agent | 12 旅游、休闲与吸引力 | 同上 | bureau |
| public-safety-agent | 13 公共安全与应急 | 同上 | bureau |
| aviation-maritime-agent | 14 航空与水运 | 同上 | bureau |
| traffic-control-agent | 15 交通组织、信号与车道管理 | 同上 | core |
| snapshot-analyst | 采数 + 契约校验 + 全套 Python 体检 + 时序/预测 | CS2 只读 45 工具 + Python/Bash（本地脚本，HTTP 守则） | analyst |
| builder-ops | 全院唯一 CS2 写权限（建/拆/控速/存档） | CS2 全写权（Single-Writer + `logs/work-order.lock` 工单锁） | builder |
| carto-visual-inspector | 2D 专题图 + 多模态视觉复核 + 刷新驾驶舱 | CS2 相机/截屏只读 + Python/Bash（本地出图，HTTP 守则） | visual |
| plan-reviewer | 审合并后的方案：意见落实、局间衔接、新增问题；只审不改 | 零 CS2；离线校验命令 + 仅写自己的审核报告 | reviewer |
| redteam-auditor | 五维对抗审计 + 重大方案压测 | 零 CS2/无 Bash；只读核查 + 仅写 `logs/manual-audit-report.md`（路径级例外） | reviewer |

- **派单锁**（市长 2026-12-24）：玩游戏的会话只许派上表 20 个角色，由程序在派单前拦，开发仓库的会话不受限。Claude Code 和 Codex：会话碰到游戏就锁定到结束，派出 `builder-ops`、`snapshot-analyst`、`carto-visual-inspector` 任一个、主会话自己跑联机脚本都算，Claude Code 里用 `cs2-*` 技能或命令也算；之后通用助手、内置助手和动态工作流都派不出来，锁定前派出的通用助手也不能续用。开发会话不要派这三个角色，回归由它自己跑测试。OpenCode：玩游戏选 `cs2-director` 入口，它只能派编制内的角色；`build` 等入口派不出这三个角色，也用不了 `cs2-*` 技能。被拦时改派对口角色，不要换办法绕过。各客户端的启用步骤见 [docs/mcp-setup.md](docs/mcp-setup.md)。
- **模型和思考深度**按档位写在 `docs/agents/model-profiles.json`，只改这一处，依据和实测见 [模型档位](docs/agent-models.md)。派编制内角色时不传模型和深度：Claude Code 和 OpenCode 里传了会盖过角色文件，Codex 里传了不起作用。确需临时改档的写明理由。
- `sync_agents.py` 从单一真源生成 `.claude/agents/`、`.opencode/agents/`、`.codex/agents/`、`.codex/hooks.json`、`docs/agents/REGISTRY.json`、`.claude/settings.json`、`opencode.jsonc` 与项目 SOP Skill 副本；`--check` 只读全量比对 20 个 Agent 正文、配置、Registry、Skills 并硬校验 `has_write_tools` 权限域（仅 builder-ops=game writer、redteam-auditor=report-only writer；snapshot/carto 的 Bash 仅限本地脚本，且须含 `[CS2-BRIDGE-GUARD]`、`scripts/bridge_guard.py` 与协作式执行边界声明）。
- 项目 SOP Skill 单一真源 `docs/skills/`：`cs2-live-probe`（首次进游戏只读对表）、`cs2-city-checkup`（全城体检/出图/驾驶舱）、`cs2-fix-traffic`（立体治堵闭环）、`cs2-plan-district`（新区开荒总规）；同步到 `.claude/skills/`、`.opencode/skills/` 与 Codex 0.164.0 原生发现目录 `.agents/skills/`，三处副本逐字节一致。

## 2. 双速通道（System 1 / System 2）与自然语言意图路由
- **System 1（快反射）准入（必须同时满足全部）**：① 不拆现有设施和地标（自长建筑除外）、不动既有主干路/立交/跨河桥隧/滨水天际线/绿地/留白/水坝海岸/地形平整；② 不新增高密住宅（仅允许不增加高密住宅或高密户数的微调分区/低中密度微调）；③ 不新建/改线轨交、轻轨、地铁、铁路站点/骨干线；④ 不新建/改建/扩容立交、跨河桥隧、快速路或大型路口渠化；⑤ 不新增大学/大医院/大枢纽/放大型地标商业；⑥ 不新开片区总规。仅允许低风险微调（调税率/票价、增删政策、非高密小设施、短驳线加车/频次微调、既有低中密度微调）；主控确认模式 → 查冷却与教训本 → 授权 `builder-ops` 持锁原子工单直达执行 → 复测 KPI。
- **System 2（慢深思）必走（任一命中）**：拆改现有设施和地标（自长建筑除外）/既有主干路/立交/跨河桥隧/滨水/绿地/留白/水坝海岸/地形平整/新片区总规；新增任何高密住宅；新轨交线/轻轨/地铁/国铁或改线/新站；新建或改建立交/快速路/跨河桥隧/主干路；大学/大医院/大枢纽/放大型地标公建商业；TIA 未通过（见下条硬门禁）。主控按稀疏点名分两波会诊：第一波硬约束（路网/轨交/用地/市政/生态），第二波专项补强（经济/社会/形态/货运），重大项唤 `redteam-auditor` 压测；人类市长审批后施工。会诊只派 §1 编制内的角色，不用通用助手顶替；大规模新期（新划区 20 ha 以上、新路 3 km 以上，或含快速路、立交、轨道、高密分区）登记批准前，由 `scripts/consultation.py` 核对：规划局编过该期内容、那次派单打开过自己的分册，就算会诊过（`plan_parts.py merge` 自动记录）；该请而没编过的局另交带分册原文的意见；方案审核员的阻断项、条件、红队 P0 都清零。缺一项不登记；市长明确免会诊的写原话。
- **TIA 施工前硬门禁**：高密住宅、地标、枢纽或商业加密由对口规划局认定适用性、提供方案及受影响路口清单，由 `snapshot-analyst` 按 [TIA 准入](docs/tia-admission.md) 运行 `tia_admission` 并回传摘要。高密住宅需同时满足 ≤2 个完整街坊及新增人口上限（10% 警戒、15% 硬上限，0 人口按脚本 bootstrap 上限）。所有适用方案的每个受影响路口须有人工核实的 v/c 且 ≤0.85；拿不到可信 v/c 时，改用市长签字的路口通畅核实，它只证明当前不堵，不表示余量，开通后必须复测。缺证或超限为 `DENY`。总规批准与 TIA 放行是两道门槛：批准后先修路，再凭同一工单、方案、存档身份和 revision 的回执放行高密分区等步骤；零散工单在审批和接单时核对回执。`NOT_APPLICABLE` 仅限明确不触发 TIA 的方案。体检盲区确认和搬家潮告警独立于 TIA 判定。
- **补缺口工单**：体检有严重问题时 `build_allowed` 仍为 false。摘要 `gap_fill_allowed=true` 时，市长逐单批准后 `builder-ops` 可建 `gap_fill` 所列设施。治堵单同理：摘要 `traffic_fix_allowed=true` 时，市长逐单批准并点名修哪几处后可以在红灯下施工。两者只豁免城市健康红灯，不豁免审批、TIA、盲区确认和划区限制，不走 System 1。
- **市长的做事标准**（2026-12-24 起，细则在对应技能和分册）：① 桥能做的不请市长手工做，给出方案，一次批准后由 `builder-ops` 施工；只有工具做不到的才请市长操作，并写清在哪里点什么。② 用“短暂停”：只在采集、存档、预演、施工的那几十秒停下，做完马上放开；体检、编案、编工单、交接和等批期间游戏照跑。拆改到一半、快速路和立交只建了一部分、某一步结果未定、触到需保持暂停的条件、城里还没有居民时才一直停着。运行期间提醒市长不要手动建拆。③ 总规覆盖全图：每块能建的地都要有用途，不开发的写明原因；机场、海港、货运、旅游区逐项写明建在哪里或为什么不建。骨架先行，分大期成片实施，建完继续扩张。④ 拥堵且平面分流已用过时，可以同时用地铁、轻轨、高架和下穿道路，仍须预演。⑤ 暂停施工期间，为修路临时拆掉道路、高速和连带的设施都可以，恢复运行前必须全部接好、还回去（查法见 `docs/agents/builder-ops.md`）；不是关键设施的连带拆到不必停工。**自长建筑**（划了住宅、商业、工业、办公区以后自己长出来的楼）挡了规划或施工就直接拆：不停工、不绕线、不报批、不用还，回执只报拆了几栋，拆完照旧核对没有断水、断电、断路、断线（市长 2026-12-25：“其实可以自己长出来的区域的建筑被影响 完全不用在意 立为常规”）。本文件和各分册说的“建成区”“拆改”，指手工放的设施（学校、医院、水电污、车站、车辆段、公园、开采区的占位建筑等）、标志性建筑和地标、现有高速和主干路、滨水绿地和留白，不含自长建筑；认不出种类的按设施对待。地图自带的遗迹、奇石和地标留作景观，规划时道路和建筑都让开，不拆。⑥ 改建立交和主干路，先出同比例的新旧对比图，市长点头后一次改一座。堵点红灯可由市长写明原话后放宽（`scripts/jam_tolerance.py`，05 册 §3.6），死锁、缺水、缺电和倒灌按 §6 立即分派处理。⑦ 开局总规先问市长意向书（`scripts/mayor_brief.py`），默认按本图最大规模规划（`scripts/city_capacity.py` 现算岗位配得上时最多能住多少人，不沿用别的城市的数）：走廊和场地按高值留，建设按中值推；有限资金只留地、不提前建。
- **市长委托（无人值守）**：市长用原话授权代办时，把原话、时间、存档和范围写进 `logs/plans/<proposal_id>-delegation.md`，只按原话的范围办。**可以代办**：已批总规各期的开工、点位和框线微调、治堵单、补缺口单，登记写“市长委托”和理由。**不能代办**：TIA 的路口签字、拆地图自带的遗迹和地标、拆了没法再放回来的关键设施、永久取消或改走原有高速和主干路、动其他存档、换 DLL、提交推送，以及原话没提到的 T0 事项；遇到就跳过这一期，先做不受影响的，不空等。面板项由主控凭桥读数或截图核对的，写“代核”和依据，没有依据的不确认，不写成市长看过。**停手**：误拆关键设施且放不回去（拆到自长建筑不算误拆）、存档或桥异常、同一步失败两次且没有更稳妥的办法；停手时存好现场，其余部分继续。定好的验收口径事后要改，写明改前改后和原因，不算通过，等市长复核。市长回来先给清单：代办了什么、改过哪些口径、哪些要复核。
- 两速共同红线：T0 人类市长审批和 T1 存亡红线永远最高，不因“快反射”绕过。

### 自然语言意图 → 工作流映射（用户只需说人话）
| 用户意图（自然语言） | 主控自动映射的工作流/SOP |
|---|---|
| “刚进这个存档，先看看状态 / 能不能开工” | `cs2-live-probe`：只读探测 + 源码对表 + 人工确认模式画像 |
| “给城市做个体检 / 哪堵哪缺服务 / 财政稳不稳 / 出一张图” | `cs2-city-checkup`：一键全城体检 → 2D 审计图 → 驾驶舱 |
| “太堵了，帮我治堵 / 这个路口老排队 / 通勤不顺” | `cs2-fix-traffic`：客货分离→立体分层→停车拦截→公交分流→路口渠化 |
| “规划一个新区 / 这块地能建什么 / 开荒总规” | `cs2-plan-district`：地形分级选址 + System 2 会诊 + TIA + 人类审批 |
| “电不够 / 水供不上 / 垃圾爆了 / 污染越界 / 学校医院不够” | System 1 或 System 2 民生专项：`snapshot-analyst` 体检 → `utilities-grid-agent`/`eco-resilience-agent`/`public-services-agent` |
| “房价太高 / 企业亏钱 / 税票怎么调 / 要不要贷款” | `economy-fiscal-agent` + `landuse-housing-agent`；先看 `supply_chain/production/budget` 直读与盲区 |
| “帮我出一张审计图并更新驾驶舱” | 授权 `carto-visual-inspector` 出图 + 刷新 `logs/dashboard.html` |
| “把刚才的教训/手册/权限复核一下” | `logs/lessons-learned.md` 热读取 → 对应分册局；手册/脚本变更后必须过 `redteam-auditor` 五维审计 |

- **禁止要求人类在提示词里手写 `.py` 脚本名或技术参数**：用户表达目标即可；主控把自然语言映射为脚本/套餐/子 Agent 任务。脚本用法固化在 `docs/agents/snapshot-analyst.md`、`docs/agents/carto-visual-inspector.md` 与 SOP Skill 中，仅主控/子 Agent 内部使用。

## 3. 稀疏点名路由表（Sparse Routing Matrix）
| 任务类型 | 第一波（并行） | 第二波（按需） | 默认不唤醒 |
|---|---|---|---|
| 治堵/交通改造 | snapshot-analyst → road-network-agent + traffic-control-agent + transit-rail-agent + active-parking-agent | freight-logistics-agent；carto-visual-inspector；redteam-auditor（重大） | 06/07/08/09/10 |
| 经济救火 | snapshot-analyst → economy-fiscal-agent + landuse-housing-agent | public-services-agent；utilities-grid-agent；industry-resources-agent | 01/02/03/04 |
| 电网/民生 | snapshot-analyst → utilities-grid-agent + eco-resilience-agent | public-services-agent；public-safety-agent；active-parking-agent（噪声） | 02/04/05 |
| 新片区总规 | snapshot-analyst → road-network-agent + traffic-control-agent + transit-rail-agent + landuse-housing-agent + utilities-grid-agent | 第二波 03/04/06/08/09/10/11/12/13/14（按需；02/15 已入第一波硬约束，TOD/轨道加密时继续参与） | 无（两波会诊） |
| 产业/资源/旅游/安全专项 | snapshot-analyst → industry-resources-agent / tourism-leisure-agent / public-safety-agent（按问题） | economy-fiscal-agent；public-services-agent；aviation-maritime-agent（港口/机场） | 其他非相关局 |
| 手册/脚本/权限变更 | redteam-auditor + 对应分册局 | 回归由开发会话自己跑测试 | 施工类 |
| 经济模式未锁定 | 仅 detect_game_mode / 暂停询问用户 | — | 所有建设类 |

- 日常任务先查 `docs/manual/INDEX.md`，每局仅加载 1 本分册；主控每次只唤醒 2–5 个对口局。
- 会话退休：子 Agent 单会话 >12–15 轮或上下文 >60% 时主控开新会话并 Resume 账本；`scripts/session_ledger.py` 追踪 `logs/agent-sessions.json`（≥12 轮 `RETIRE_RECOMMENDED`，硬上限 15 轮 `MUST_RETIRE`）。
- 续用还是新派：同一件事紧接着的补问、返修续用原来那个；独立的新任务、换期、隔了一阵再来的一律新派，派单写清输入文件和要交什么。隔久了缓存过期，再续用要把旧上下文整段重新计费，历史上占子 Agent 花费的三分之一；攒得越长，也越容易被压缩丢细节。只点名本期用得上的局，不全员列席。
- 分册回读：新派单先把所绑分册整本读完，行段由 `sync_agents.py` 写在角色正文末尾；上下文压缩后的续接、接手旧会话或条款变化后，重读与本题有关的行段。主控核对提案的 `[依据]` 是否含本轮小节、适用条件与当前证据。关键条款或前置证据缺失时回退补证，按已有 T0/T1 和工单门禁处理，不据旧对话摘要放行。

## 4. 六级冲突仲裁金字塔（T0 → T5）
- **T0 人类市长审批**：安全/红线/美学/拆改现有设施和地标/留白/水坝海岸/新片区总规；一票否决。
- **T1 硬性安全与生命线底线**：40 MW 低压、冬季电力、给排流向、污染/噪声红线、防灾、单点故障通道。
- **T2 已转换的国标规则**：CJJ 37、GB 50180、GB 3096、GB 50137、GB/T 51328 等标准按 §7 转换卡对应到 CS2 能力和适用范围。约束按分册标注的游戏机制或项目规则执行，现实参数仅保存在原文档案和转换记录。
- **T3 双轨模式纪律**：`finite` 现金流/OPEX/维护费/禁止高维护费提前建设；`unlimited` 骨架先行 + 微观健康告警。
- **T4 分册专项阈值与论文结论**：分册硬指标、脚本常量（不一致以脚本常量为准并立即回写手册）。
- **T5 效率与体验优化**：成本/舒适/美观优化，冲突时让位 T0–T4。
- 跨册联审：高级工业污染治理 ↔ 07 垃圾余量；重卡/燃油禁行 ↔ 04 替代货运 + 02 公交覆盖；TOD 加密 ↔ 02/03/06/08/09；开启桥/水坝/地形 ↔ 01/09 `[人工接管/人工审定]`。

## 5. 启动自检、盲区真值与热教训
- 第 0 步：先读 `logs/lessons-learned.md`（单行格式热生效教训本；每攒满 10 条再批量汇入分册并过红队）；再查 `logs/save-profile.json` 模式是否锁定（模式画像按 `save_id`+`synthetic` 持久，跨 revision 复用不失效；current audit/map/timeseries 必须同 revision，旧 revision 产物失效不得接力）；进入新城市走 `cs2-live-probe`。
- 快照/体检：`snapshot-analyst` 用 `scripts/capture_snapshot.py` 只读采全城并落盘，用 `scripts/record_metrics.py` 登记本轮时序 → 一键 `run_audit.py --profile full|traffic|economy|utility|probe` → `logs/snapshot/audit_summary.json` + `audit_*.json`；`validate_snapshot_schema.py` 契约失败即阻断上报。
- 盲区纪律：`[当前盲区/人工盯面板]` 项（v/c、排队米数、冬季峰值/光伏拆分、变电站负载、学校饱和度、出生/死亡、企业租金/利润、垃圾处理能力/积压、日客流、休闲容量、风向/温度、经济模式/全解锁等）统一输出 `status: "UNOBSERVABLE_MANUAL_CHECK"` 并附 `manual_check_hint` 提醒人工看游戏内对应面板；严禁按 `0` 报正常/绿灯。候选桥的面板读数由市长按「游戏版本 + 桥版本」对过一次表、且有体检规则判断好坏后，才输出 `BRIDGE_OBSERVED` 并免去逐项确认；版本变化即失效。
- 源码对齐：体检脚本与 `validate_snapshot_schema.py` 以 `vendor/cities-skylines-2-mcp/` 真实字段/嵌套为准；离线回归夹具 `scripts/tests/fixtures/source_aligned_sample.json`。
- 空间语言：主控与 15 个规划局只用 `logs/spatial-registry.json` 的语义锚点（anchors/districts/reserved_corridors + `z_layer`）。选址工具仅在专项输入显式提供排除范围时执行剔除；正式快照候选须按同 revision 与保留走廊叠图核对后才可采用。
- Z 轴三维分层红线：`+20m/+10m` 跨水桥与高架；`0m` 地面超街区/轻轨；`-10m` 地下连廊/车行环道；`-20m` 常规地铁；`-30m` 快轨与货运隧道。
- 地形分级：`≤6%` 核心平地；`6%–12%` 等高线顺坡低密台地；`>12%` 生态禁建护坡。
- 每次施工/治堵/审图后必须更新 `logs/city-log.md`（时间、片区坐标、道路层级、执行依据、量化 KPI 前后、隐患、`residential_added=N`）与 `logs/spatial-registry.json`。

## 6. 标准闭环流水线与防震荡

**建设优先，游戏暂停时会话继续工作。** 每轮先查已批未建清单、上一单实际回读和剩余条件。优先把已获准、能安全落地的工程交施工席，规划、日常监测、面板疑点、截图问询和工具开发并行办理。观察席完成必要采样就交锁，不让长时间观察占住唯一施工通道。只把现场回读确认的新建、补建和修复计入进度，预演、采数和批准单列。无新增时报告实际首挡和已转办的下一单。

- 某项等审批、缺工具、预演失败或需要后续时段样本时，记下原件、原因和再办条件，先办不依赖该项的已授权任务。确认没有在执行的操作后及时交锁，不持锁等回复、等编案或等开发。禁止跳过前序、清掉未定记录、重复发送，或将另一单的许可移用到本单。
- 死锁、缺水、缺电、污水倒灌首次读到就记录原始告警、帧、受影响对象和证据缺项，立即安排治堵或抢修。全城计数本身不要求暂停整个模拟或停办无关工单。先区分受影响对象、共同依赖和已证独立的工程。受影响项优先处理故障，缺证项补证，其余已批项目按现有受控入口继续。全城体检结果原样保留，按工单适用性逐项核对，未核实不得写成已通过。专项施工仍核授权、入口、预演、TIA 和唯一写锁。多项并行准备，写入串行。明确要求停住、玩家原停、强制暂停、限定时长到点、拆改未恢复、结果未定或清场未证时保持现场并继续独立工作。
- 只有本次命令从运行中发起的短暂停，才按其原有授权、安全检查和时限交还模拟。失败后自动交还须确认同一载入与场景、工具空闲、临时对象已清、无未决操作、四项新读全零且市长未要求保持暂停。不能因要保持会话工作而自行解除暂停、关闭菜单或续加时长。向市长报告已完成项、具体阻碍及正在推进的下一项。目标已完成或所有剩余任务确实都需外部输入时再收尾，不空转或反复询问。
1. 锁定模式（finite/unlimited）。`snapshot-analyst` 采集并校验原生快照，登记同身份的真实时序及干预后运行 `run_audit.py` 全套体检。如果先跑诊断再得出指标，登记后重新生成并读回本轮 `audit_summary.json`。
2. 稀疏唤醒对口规划局，各自读分册、编自己的方案分块并交 ≤20 行提案卡；主控用 `plan_parts.py merge` 合并（编过即会诊过，只请该请而没编过的局交意见），把问题按局退回去改，按 T0–T5 仲裁；`plan-reviewer` 审到阻断项清零；重大/跨册项再唤 `redteam-auditor` 压测。
3. 需人类审批的事项停办并给 2 个备选方案，等批不改变模拟现状，继续其他独立工作。
4. 批准后 `builder-ops` 原子工单施工（Single-Writer）：先核对批准记录、full 体检和适用的 TIA 回执（总规在落高密分区等步骤前核对），再用 `scripts/work_order_lock.py` 原子获取 `logs/work-order.lock` 并写身份（失败即停，`finally` 释放）→ 短暂停（候选桥各命令加 `--brief`，自己停、做完放开；其他情况手动停在 0 倍速）→ 5 槽滚动基准档 `pre_wo_slot_1`…`pre_wo_slot_5` → 对支持预演的步骤执行 dryRun 并记录实际检查范围 → **先路后楼两阶段**（Phase A 铺路验收并回读真实 `road_id`/路肩坐标 → Phase B 再挂建筑与划区）→ 同一步满 2 次失败熔断 → 清弹窗 → 释放工单锁并确认空闲无锁文件 → 更新台账/注册表。需要预演且工具未提供的建设步骤标 `[人工接管]`。现用桥的道路预演只给吸附端点；候选桥有经游戏校验的真预演，实机通过后才能采信。落地后都须回读。全城总规的分期施工由 `scripts/plan_executor.py` 执行。
5. 验收：`snapshot-analyst` 复测、`carto-visual-inspector` 更新审计图和驾驶舱。比较改造前后同口径 KPI，按下述冷却期和 T1 例外判断回滚；需恢复时用对应的滚动基准槽。基准存档和读档只经 `scripts/rollback_slots.py`：结果未定时守卫和钩子拦住全部写操作，读档后 revision 只增不减，旧锁失效；现用桥读不了档，由市长在界面里恢复。
- **What-If Rollback**：重大改线/税制切换前必存基准槽；不得在主档盲改。
- **干预冷却期防震荡**：调税/票价 2 月、新轨交 3 月、道路桥梁立交 3 月、焚烧厂等市政设施 2 月、小学/大学 6 月（一个月就是一个游戏日，一年 12 天，按模拟帧算）；记录在 `timeseries.jsonl` 的 `interventions`，`forecast_trends.py` 在冷却期内标记 `IN_COOLDOWN`、`rollback_blocked=true`，禁止因短期阵痛误判回滚或反向反复微调；T1 存亡红线输出 `T1_REDLINE_OVERRIDE` 立即处置。
- **前馈优先**：优先响应击穿倒计时（小学学位/发电余量/地价/垃圾/现金）。
- **TIA 准入**：按 §2 和 [TIA 准入](docs/tia-admission.md) 核对适用类型。高密住宅的 10% 警戒、15% 上限和零人口上限属于施工前规则；搬家潮 max(1200,20%)／max(2400,35%) 是有本轮人口增量证据时的事后告警。适用方案逐路口核对同一时段、同口径的实际 v/c 或路口通畅核实，缺证维持 DENY。

## 7. 工具、复核与交付纪律
- **CS2 适配铁律（固化）**：`docs/manual/` 只写 CS2 真正模拟、能对应游戏面板/快照字段/`scripts/` 工具的机制、规则与概念；CS2 不模拟的现实工程/施工/设备/无字段指标（管道埋深、配筋、压实度、消防水压、dB(A) 直判、L/(人·d) 等）**不得写入手册**。标准/论文入册前必须先按 `docs/standards/COLLATION_RULES.md` 完成“原文→CS2 机制/字段→游戏内阈值或概念”的转换卡，登记到 `docs/standards/CS2_CONVERSION_MAP.md`；无法转换的条目标 `excluded_non_cs2` 或 `参考概念`，不得冒充游戏硬判据。入册条款所在的章节必须先读完并在 `docs/standards/READING_LEDGER.json` 如实登记（全读／选读／扫读，写明没读的章节），提炼概念思想+规则数据后再改写对应分册。
- 底层机制（寻路/租金/政策/unlock/污染/税率等）先单次精准查 `cities2-kb`，禁凭记忆猜或混用 1 代规则；禁批量灌入长文档。
- 选址坡度/污染距离/路口间距/15 分钟盲区/电网/供应链/教育/噪声必须先跑 `scripts/` 对应工具再决策，严禁对原始栅格心算。
- 任何新增/更新国标论文、升级上游 CS2MCP、游戏大版本更新后修订 01–15 分册或脚本常量，必须触发 `redteam-auditor` 五维审计：① 溯源防幻觉；② 引擎/MCP 能力边界；③ 跨分册冲突压力测试；④ Doc-Code Parity；⑤ 轻量模型可执行性。报告写入 `logs/manual-audit-report.md`（P0/P1/P2）；P0 未清零时 `docs/manual/INDEX.md` 保持 `DRAFT`，清零并重跑测试与 `sync_agents.py` 后方可 `AUDITED`。
- 分册建议 200–500 行（软区间，严禁为凑行数截断句子或砍关键阈值）；档案库 `docs/standards/` 与 `docs/papers/` 仅供离线编纂与红队溯源，日常建城 15 局直接用各自静态缓存分册，不主动检索原文论文；每次修改分册/角色必须运行 `python scripts/sync_agents.py` 同步各端并运行 `python scripts/sync_agents.py --check`（只读全量校验生成物、权限域、HTTP 桥守卫标记/`scripts/bridge_guard.py`/协作式边界与各端 Skill 字节一致）；根目录只保留 `AGENTS.md` 与必要隐藏配置目录，**禁止创建 `CLAUDE.md`**。
- 角色边界：本会话若仅承担工程实现与单元测试，不得自我充当 `redteam-auditor` 做红队终审；终审需独立只读子会话。
- 交付汇报顺序：模式声明 → 证据（脚本/快照/总索引） → 提案/裁决 → 施工与验收 KPI → 未闭环风险/盲区/需人类审批项；离线单文件驾驶舱 `logs/dashboard.html` 可直接浏览器打开。
- 上游锁定：`docs/upstream-lock.json` 记录对齐的 CS2MCP commit/工具数（83）/游戏 build 与 `Locale.cok` 基线；`vendor/` 与 PDF 原文不入库，恢复方式见该文件与 SOP。
- 上游同步触发：CS2MCP commit/工具/桥接端点变化或 CS2 游戏大版本/`Locale.cok` 变化后，必须按 `docs/upstream-sync-sop.md` 执行完整联动，不得只改一侧。
- 强制联动链：源码 diff 核查 → `scripts/source_contract.py` 与 `docs/capability-truth-matrix.md` → 受影响 `scripts/*.py`、`docs/manual/01–15`、`docs/agents/`/权限配置 → `sync_agents.py --check` + 全量 `unittest` → 独立 `redteam-auditor` 复审；复审 P0 未清零前 `INDEX.md` 不得标 `AUDITED`。
