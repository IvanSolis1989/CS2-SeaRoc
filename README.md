# CS2-SeaRoc — 《都市：天际线 2》AI 规划院

用自然语言给你的《都市：天际线 2》城市做体检、找堵点，或从空白地图开始规划全城。**SeaRoc 规划院**根据已载入城市的游戏数据，帮你比较方案、排好建设顺序。你拍板后，它可以在批准的范围内协助施工，并回头检查改动效果。

**换电脑或恢复施工**　查看[施工工具迁移指南](docs/construction-portability.md)。[点名入口](scripts/release-tools/z3/run.py)、[锁与读回辅助](scripts/release-tools/z2/drv.py)和[桥源码还原工具](scripts/prepare_bridge.py)随仓库提供。

**[SeaRoc Next 城市工作台](docs/next/README.md)**　用同一批格网复核多个划区框，在本机汇总运营变化、导入地图与就业数据、比较路谱和九组街景草案。运行 `python scripts/searoc_next.py --demo --out demo-next` 可查看离线示例，无需启动游戏。

## 能做什么

| 你想做的事 | 你会拿到什么 |
|---|---|
| **给城市做体检** | 找出交通、预算、电力、给排水和公共服务的主要问题，生成一张审计地图和可用浏览器打开的城市驾驶舱。 |
| **查堵和治堵** | 定位是路口排队、公交停靠、货车穿行还是其他原因，再比较改线、分流、调整公交或路口组织的方案。试改后复查原堵点和相邻道路。 |
| **从空白地图规划全城** | 比较城市中心、居住、就业、货运和公共服务的不同布局。总图覆盖起步区和以后扩张的区域，每期列清路网、水电和用地先做什么。 |
| **批准后按批施工** | 批准范围内只办点名任务，先接通本项所需道路，使用原生预演并读回现场。一批共用一份施工前基准，批后另存。一个项目受阻时，继续办理不依赖它的已批任务。施工桥使用 `.8`，见[接入说明](docs/mcp-setup.md)。 |

## 可以直接复制的玩家指令

完成[本地接入](docs/mcp-setup.md)后，载入一个测试存档，在 OpenCode 中打开本项目并新建会话。直接说你想做什么即可。

**第一次进入存档**

> 我已载入测试存档，先只读检查能否连接游戏、读到了什么，以及哪些设置需要我在游戏里确认。先别施工。

**城市体检**

> 给这座城市做一次全面体检，按影响大小列出最紧急的三个问题，出一张审计地图并更新驾驶舱。

**交通治堵**

> 这个路口一到高峰就排队，帮我找原因，给两个可逆方案。先查改动会不会把堵车转移到下游，等我选定再试。

**空图全城规划**

> 这是一张无限资金的新地图。先看看地形、对外连接和可扩张用地，给我 2 到 3 套布局有明显差异的全城方案。标出中心、居住区、就业区、客货通道和公共服务，比较取舍并列出分期，先别动工。

**批准首期施工**

> 我选方案 B。只批准首期的入口道路和基础水电排污。按工单保存批前基准，先铺路再接配套，建完读回。把两个低密街坊和配套学校、诊所、公园、公交站另列给我批。

## 角色、技能、手册、脚本、MCP 各管什么

| 部件 | 回答的问题 | 位置 | 该放什么 |
|---|---|---|---|
| 角色（agent） | 谁来做、能动什么 | `docs/agents/` | 一个岗位的职责、权限和判断方法；各有独立会话，可以并行，权限由程序拦 |
| 技能（skill） | 按什么顺序做 | `docs/skills/` | 主控照着走的流程：先派谁、交什么、过哪几道关 |
| 手册（manual） | 依据是什么 | `docs/manual/` | 游戏机制、规则和阈值；角色按需读自己那一册 |
| 脚本（scripts） | 算得准、拦得住 | `scripts/` | 计算、校验、合并、关卡和施工；同样输入得同样结果 |
| MCP | 怎么连外面 | `cs2`、`cities2-kb` | `cs2` 读写游戏，`cities2-kb` 查百科；施工脚本经同一座桥连游戏 |

一次规划这样串起来：主控按技能走流程，派角色；角色读手册、写方案分块，用脚本校验；脚本合并、把关；批准后施工脚本经桥建进游戏。

加东西时先问放哪：要独立判断或单独权限的加角色；步骤固定、反复用的流程加技能；规则和数值进手册；能算清楚、必须拦住的写脚本。同一条规则只写一处，别处引用。

## 20 席规划院架构一览

15 个专业规划局各有分册与专家卡。分册保存游戏机制和证据口径，专家卡写明本专业如何诊断、排除替代原因、比较方案、交接和复测。4 个平台席分别负责采数、唯一施工、可视化与红队审计。 [角色契约](docs/agents/CONTRACT.md) · [分册路由](docs/manual/INDEX.md)

| 类别 | 席位 | 职责 |
|---|---|---|
| 专业规划局 | `road-network-agent` | 路网骨架与几何、立体交通（01） |
| 专业规划局 | `transit-rail-agent` | 城市公交与轨道交通（02） |
| 专业规划局 | `active-parking-agent` | 慢行、超级街区与停车（03） |
| 专业规划局 | `freight-logistics-agent` | 陆路货运与铁路物流（04） |
| 专业规划局 | `landuse-housing-agent` | 用地、区划与住房（05） |
| 专业规划局 | `economy-fiscal-agent` | 预算、税费与财政（06） |
| 专业规划局 | `utilities-grid-agent` | 电力、给排水与市政生命线（07） |
| 专业规划局 | `public-services-agent` | 教育、医疗、福祉与公共服务（08） |
| 专业规划局 | `eco-resilience-agent` | 生态、污染与气候韧性（09） |
| 专业规划局 | `urban-design-perf-agent` | 城市设计、治理与平台性能横切（10） |
| 专业规划局 | `industry-resources-agent` | 专门化工业、资源与供应链（11） |
| 专业规划局 | `tourism-leisure-agent` | 旅游、酒店、休闲与吸引力（12） |
| 专业规划局 | `public-safety-agent` | 警察/犯罪、消防与应急（13） |
| 专业规划局 | `aviation-maritime-agent` | 航空与水运（机场/港口/船舶/飞机）（14） |
| 专业规划局 | `traffic-control-agent` | 交通组织、信号、车道与交规运营（15） |
| 平台/工程 | `snapshot-analyst` | 只读采数、契约校验、Python 体检与前馈 |
| 平台/工程 | `builder-ops` | 全院唯一 CS2 写权限；原子工单锁、暂停/基准档/dryRun、先路后楼 |
| 平台/工程 | `carto-visual-inspector` | 2D 专题图、视觉复核与市长驾驶舱 |
| 平台/工程 | `plan-reviewer` | 审各局合并后的方案：意见落实、局间衔接、新增问题；只审不改 |
| 平台/工程 | `redteam-auditor` | 独立零 CS2 权限的五维对抗审计与压测；仅可写审计报告 |

- 主 Session 是总规划师/总控：只做目标拆解、稀疏点名、T0–T5 仲裁、审批流转与汇报；**不直接调用 CS2 写工具，不读取原始大数据 JSON**。
- 方案由 15 个规划局编：每局编自己专业的分块，`scripts/plan_parts.py` 合并校验，`plan-reviewer` 审，红队压测，市长批准。规划局只拿稀疏摘要与对应静态分册，不主动检索论文/标准原文；`docs/standards/` 与 `docs/papers/` 只是离线编纂与红队溯源档案库。手册只写 CS2 实际模拟规则与概念（已固化入 `AGENTS.md` §7），标准/论文先经 `docs/standards/CS2_CONVERSION_MAP.md` 转换。
- 写权限隔离、HTTP 桥接守卫（`scripts/bridge_guard.py`）与原子工单锁（`scripts/work_order_lock.py`）的硬约束见根目录 `AGENTS.md`。

## 环境依赖

- **操作系统**：Windows 10/11（PowerShell 7 优先；Windows PowerShell 5.1 可用）。
- **Python**：3.10+（本机验证 3.14）；核心脚本无需第三方包；地图渲染可选 `matplotlib`、`Pillow`，Carto 导出可选 `rasterio`。
- **Node.js**：>= 18（`cs2-mcp` MCP Server 构建与运行）。
- **.NET SDK 8**：编译 `CS2MCP` 游戏内 Bridge Mod（仅恢复上游源码后需要）。
- **游戏**：Cities: Skylines II（Steam AppID `949230`）；游戏运行时可加载 `CS2MCP.dll`。当前锁定基线见 `docs/upstream-lock.json`。
- **克隆仓库后**：按 [上游锁表](docs/upstream-lock.json)和[恢复流程](docs/upstream-sync-sop.md)准备本地上游源码，再按[接入说明](docs/mcp-setup.md)配置双 MCP。PDF 原文可按需在本地恢复。

## 双 MCP 配置指引

本框架使用两个 MCP 服务（同一客户端可共存），详细注册与回滚见 `docs/mcp-setup.md`：

| 服务名 | 作用 | 启动/配置要点 |
|---|---|---|
| `cs2` | 实时游戏只读感知与唯一施工通道 | 构建 `vendor/cities-skylines-2-mcp/mcp-server`，以 `node ".../mcp-server/dist/index.js"` 启动；将 `CS2MCP.dll` 部署到游戏 `Mods\CS2MCP`；默认桥接 `http://127.0.0.1:8642` |
| `cities2-kb` | 游戏机制百科与版本化资料查询 | 在 `vendor/Cities2-MCP` 中 `pip install -e .`，用 `python -m cities2_mcp.mcp_server --game-dir "<CS2 游戏安装目录>"` 启动，或设置 `CITIES2_GAME_DIR` |

- 获准恢复实机校准后，先走 `cs2-live-probe` 只读流程。`CS2MCP` 不可用时按 `BRIDGE_OFFLINE` 使用当前人工截图进行参谋，冻结施工和旧快照复用。
- 适用方案在市长审批和 `builder-ops` 接单前都须核对同一工单的 TIA 准入回执。 [施工前 TIA 准入](docs/tia-admission.md)
- 本仓库不保存 API Key、Token 或环境凭据；不要提交 `.env`、编辑器本地设置或 `*.bak-sync-*`。
- OpenCode 历史对账、引擎限制与下一步上游选择见 [会话复盘与上游评估](docs/opencode-session-review.md)。

## 实机状态与施工条件

- 恢复实机流程时，先做[只读接入校准](docs/skills/cs2-live-probe/SKILL.md)并确认存档模式。只有 `builder-ops` 可以持锁执行。实际批准范围、保护对象、有效回退点、本项原生预演与现场读回不能省。结果不明只回读，不重复发送。
- 全城体检照常记录。学位、预测、企业告警或未核面板不否决不受影响的已批工程。直接影响本项的故障优先处理，已批独立项目并行准备、串行施工。重大项目沿用适用的 [TIA](docs/tia-admission.md) 和市长签字，不因单个流畅度分数或固定采样等待停办。空城先接道路和水电污。详见[点名与批次施工](docs/construction-portability.md)。
- 还没有居民、也没有供电供水排污的空图，首期只放行道路和这三项生命线；接通并重新体检后再划区。已有居民却缺生命线时停止施工。路口通行能力等读不到的指标记为待核，复杂且工具未覆盖的操作交玩家接管。 [新区开荒流程](docs/skills/cs2-plan-district/SKILL.md)

离线可运行快照校验、专项体检和出图流程。演练产物保存在 `logs/demo/`。版本库保留资料索引和干净模板，`vendor/`、原文 PDF、运行期快照和地图产物在本地管理。

## 仓库目录导航

```text
AGENTS.md                    总控宪章与权限/流程硬约束（≤240 行）
README.md                    本文件
docs/
  manual/01–15*.md           15 本专业分册 + INDEX 路由（建议 200–500 行软区间）
  agents/                    20 席单一真源、REGISTRY.json、CONTRACT.md、model-profiles.json（模型档位）
  skills/                    4 个 SOP Skill 单一真源
  capability-truth-matrix.md 源码能力真值表（81 指标：36 直读/21 推算/24 盲区）
  upstream-lock.json         上游提交、83 工具、游戏版本与 Locale.cok 基线
  upstream-sync-sop.md       上游更新/游戏大版本联动 SOP
  mcp-setup.md               三端双 MCP 注册、构建、回滚备忘
  standards/ · papers/       离线编纂与红队溯源档案库（完整原文 PDF/HTML/TXT 本地保存、Git 忽略；索引与哈希清单入库）
  archive/                   旧版规划整理归档
scripts/                     确定性 Python 体检/契约/守卫/同步/渲染脚本
  tests/                     全量 unittest 与永久对抗回归
.claude/ · .opencode/ · .agents/
                             由 sync_agents.py 生成的客户端 Agent 配置与 Skills 副本
logs/
  manual-audit-report.md     独立红队审计记录
  lessons-learned.md         热生效教训本
  save-profile.json 等       正式运行期干净模板（运行产物被 Git 忽略）
  demo/                      离线演练目录（Git 忽略，不混入真机 logs）
patches/cs2mcp/              .8 施工桥的八层源码补丁
vendor/                      本地上游源码与构建（Git 忽略，按 lock 恢复）
```

## 驾驶舱查看方式

- 生成后的驾驶舱是单文件深色 HTML：`logs/dashboard.html`（可直接双击用浏览器打开；不依赖外部网络）。
- 它聚合画像、体检总索引、时序前馈/冷却期、最新 2D 审计图与待拍板方案卡；必须通过 `render_dashboard.py` 生成并生成回执，**不手工编辑，也不提交到 Git**。
- 最省事的方式是对助手说：“给城市做个体检并更新驾驶舱”。生成后打开 `logs/dashboard.html` 即可；离线演练的同步产物在 `logs/demo/` 内，不会污染正式 `logs/`。

## 上游同步维护入口

- [上游锁表](docs/upstream-lock.json)统一记录受控上游和移植来源，[变更日志](CHANGELOG.md)记录观察到的上游功能变化、已采纳内容与待验范围。

- 原运行期对齐基线记录于 `docs/upstream-lock.json`（CS2MCP `d035511273b912bf505aece3f31355f8d370f22d`，83 工具，游戏 build `26404411`）。本机已安装 build `26983845`（1.7.0f1），分册已按其安装与发布证据复核，运行期接口另验。 [本机版本证据](docs/research/cs2-build-26983845.md)
- 强制联动流程：`docs/upstream-sync-sop.md`。核心顺序是 **源码 diff 核查 → 更新 `scripts/source_contract.py` 与 `docs/capability-truth-matrix.md` → 同步修改受影响 `scripts/*.py`、`docs/manual/01–15`、`docs/agents/` 与三端配置 → `python scripts/sync_agents.py` + `python scripts/sync_agents.py --check` + 全量 `unittest` → 独立 `redteam-auditor` 复审**。
- `docs/manual/INDEX.md` 记录本轮离线复核和实机验收进度，并保留 2026-12-20 的历史封板。变更按 `redteam-auditor` 五维复审、回归和人类批准流程验收。 [原文、OCR 与 15 册复核](docs/standards/ARCHIVE_REVIEW.md)

## Git 仓库与自动隐私守卫

- 本仓库为公开仓库；`.gitignore` 排除 `docs/papers/*.pdf`、`docs/standards/*.pdf`/`*.html`/`*.txt`、`docs/standards/_ocr/`、`docs/standards/_html_assets/`、`docs/standards/_extracted/`、`docs/papers/_extracted/`、`vendor/`、`logs/snapshot/`、`logs/maps/*.png`、`logs/backups/`、`logs/demo/`、`logs/dashboard.html`、`logs/work-order.lock`、`__pycache__/`、构建二进制、同步备份、`.env`/私钥与本地状态目录；Git 只保留原文来源/哈希/OCR统计清单、资料整理规则、转换卡与阅读笔记。
- 版本库保留干净的 `logs/` 模板（画像/台账/空间注册表/账本/经验教训/红队报告）与 Markdown 文档；克隆后按 `docs/upstream-sync-sop.md` 恢复本地 `vendor/` 与可选 PDF 档案库。
- 新克隆或更换机器后先启用自动隐私守卫：`python scripts/git_privacy_guard.py install`（设置 `core.hooksPath=.githooks`）。
- 提交前 `.githooks/pre-commit` 会自动把本机用户目录、项目绝对路径、当前用户名/邮箱替换为 `<USER_HOME>` / `<REPO_ROOT>` / `<LOCAL_PATH>` / `<LOCAL_USER>` 占位符并重新暂存；凭据模式（API Key/Token/私钥等）不会自动写入，而是阻断提交并要求移除/轮换。
- 推送前 `.githooks/pre-push` 会扫描所有即将外发的提交历史；若历史中仍有本机路径或凭据字面量则阻断推送，不会静默改写已提交历史。
- 不把凭据写入仓库；推送前请确认 `python scripts/git_privacy_guard.py scan` 返回 `clean`。
