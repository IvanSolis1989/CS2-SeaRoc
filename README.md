# CS2-SeaRoc — 《都市：天际线 2》AI 规划院

**SeaRoc 规划院**是一套离线、可审计的《都市：天际线 2》城市体检与规划协作框架。它不是让 AI 盲目堆路盖楼，而是把数据采集、真值校验、路网/轨交/家政/生态/财政等专业会诊、施工前门禁、原子施工与复测串成闭环：**先看证据，再经人类市长审批，最后由唯一施工专员 `builder-ops` 在写锁保护下执行**。

> 当前手册状态：`docs/manual/INDEX.md` 为 `AUDITED / 已封板`（经独立红队 P0=0/P1=0 与人类市长验收批准，2026-12-20）。任何实机施工前仍须先解锁模式画像并经过人类审批；不要直接把 `build_allowed` 当成人类审批。
>
> 本仓库不包含 `vendor/`、PDF 论文/标准原文、运行期快照与演示产物（见 `.gitignore`）；离线演练统一放 `logs/demo/`，正式 `logs/` 保留干净模板。

## 19 席规划院架构一览

15 个专业规划局按 CS2 实际模拟系统分册只读分析，不直接操作游戏；4 个平台/工程席位分别负责采数、唯一施工、可视化与红队审计。席位与分类依据见 `docs/standards/TAXONOMY_REVIEW.md`。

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
| 平台/工程 | `redteam-auditor` | 独立零 CS2 权限的五维对抗审计与压测；仅可写审计报告 |

- 主 Session 是总规划师/总控：只做目标拆解、稀疏点名、T0–T5 仲裁、审批流转与汇报；**不直接调用 CS2 写工具，不读取原始大数据 JSON**。
- 15 个规划局只拿稀疏摘要与对应静态分册，不主动检索论文/标准原文；`docs/standards/` 与 `docs/papers/` 只是离线编纂与红队溯源档案库。手册只写 CS2 实际模拟规则与概念（已固化入 `AGENTS.md` §7），标准/论文先经 `docs/standards/CS2_CONVERSION_MAP.md` 转换。
- 写权限隔离、HTTP 桥接守卫（`scripts/bridge_guard.py`）与原子工单锁（`scripts/work_order_lock.py`）的硬约束见根目录 `AGENTS.md`。

## 环境依赖

- **操作系统**：Windows 10/11（PowerShell 7 优先；Windows PowerShell 5.1 可用）。
- **Python**：3.10+（本机验证 3.14）；核心脚本无需第三方包；地图渲染可选 `matplotlib`、`Pillow`，Carto 导出可选 `rasterio`。
- **Node.js**：>= 18（`cs2-mcp` MCP Server 构建与运行）。
- **.NET SDK 8**：编译 `CS2MCP` 游戏内 Bridge Mod（仅恢复上游源码后需要）。
- **游戏**：Cities: Skylines II（Steam AppID `949230`）；游戏运行时可加载 `CS2MCP.dll`。当前锁定基线见 `docs/upstream-lock.json`。
- **Git 私有仓库恢复后**：`vendor/`、PDF 原文不在版本库内；按 `docs/upstream-lock.json` 与 `docs/upstream-sync-sop.md` 恢复本地上游源码，按 `docs/mcp-setup.md` 配置双 MCP。

## 双 MCP 配置指引

本框架使用两个 MCP 服务（同一客户端可共存），详细注册与回滚见 `docs/mcp-setup.md`：

| 服务名 | 作用 | 启动/配置要点 |
|---|---|---|
| `cs2` | 实时游戏只读感知与唯一施工通道 | 构建 `vendor/cities-skylines-2-mcp/mcp-server`，以 `node ".../_mcp-server/dist/index.js"` 启动；将 `CS2MCP.dll` 部署到游戏 `Mods\CS2MCP`；默认桥接 `http://127.0.0.1:8642` |
| `cities2-kb` | 游戏机制百科与版本化资料查询 | 在 `vendor/Cities2-MCP` 中 `pip install -e .`，用 `python -m cities2_mcp.mcp_server --game-dir "<CS2 游戏安装目录>"` 启动，或设置 `CITIES2_GAME_DIR` |

- 先启动游戏并载入存档，确认 `cs2_ping` 通后，再做体检/施工；`CS2MCP` 不可用时采用 `cs2-live-probe` 的 `BRIDGE_OFFLINE` 截图参谋流程，禁止复用旧快照或施工。
- 本仓库不保存 API Key、Token 或环境凭据；不要提交 `.env`、编辑器本地设置或 `*.bak-sync-*`。
- 施工/危险操作口令人工确认即可，不需要你手写脚本名或技术参数。

## 给人类市长的 4 句“纯人话”实战口令

直接对助手说下面任一句，主控会映射到对应 SOP；无需输入 `.py` 脚本名或参数：

1. **“先看看这个存档现在什么状态，能不能开工？”** → `cs2-live-probe`：只读探测、源码对表、模式/身份确认；未确认 `finite/unlimited` 不施工。
2. **“给这座城市做一次全面体检，出一张审计图和驾驶舱。”** → `cs2-city-checkup`：采数、契约校验、full 体检、2D 地图与 `logs/dashboard.html`。
3. **“这个路口/主干路太堵了，帮我治堵。”** → `cs2-fix-traffic`：先定位拥堵，再按客货分离/立体分流/停车拦截/公交分流/路口渠化分层治理；大改先 System 2 会诊与审批。
4. **“帮我规划一个新片区，先出两个方案，不要直接动工。”** → `cs2-plan-district`：地形/坡度分级选址、两波会诊（含轨交与交通控制局）、TIA 施工前判定、人类审批后再分期先路后楼。

> 盲区（v/c、排队米数、冬季峰值等）必须人工看游戏面板后逐项确认；AI 不会把不可见字段按 0 报正常。

## 仓库目录导航

```text
AGENTS.md                    总控宪章与权限/流程硬约束（≤240 行）
README.md                    本文件
docs/
  manual/01–15*.md           15 本专业分册 + INDEX 路由（建议 200–500 行软区间）
  agents/                    19 席单一真源、REGISTRY.json、CONTRACT.md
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
vendor/                      本地上游源码与构建（Git 忽略，按 lock 恢复）
```

## 驾驶舱查看方式

- 生成后的驾驶舱是单文件深色 HTML：`logs/dashboard.html`（可直接双击用浏览器打开；不依赖外部网络）。
- 它聚合画像、体检总索引、时序前馈/冷却期、最新 2D 审计图与待拍板方案卡；必须通过 `render_dashboard.py` 生成并生成回执，**不手工编辑，也不提交到 Git**。
- 最省事的方式是对助手说：“给城市做个体检并更新驾驶舱”。生成后打开 `logs/dashboard.html` 即可；离线演练的同步产物在 `logs/demo/` 内，不会污染正式 `logs/`。

## 上游同步维护入口

- 当前锁定基线：`docs/upstream-lock.json`（CS2MCP commit `d035511273b912bf505aece3f31355f8d370f22d`，83 工具 = 45 只读 + 38 写；游戏 Steam AppID 949230、已安装 build 26404411、7 个 `Locale.cok` 哈希）。
- 强制联动流程：`docs/upstream-sync-sop.md`。核心顺序是 **源码 diff 核查 → 更新 `scripts/source_contract.py` 与 `docs/capability-truth-matrix.md` → 同步修改受影响 `scripts/*.py`、`docs/manual/01–15`、`docs/agents/` 与三端配置 → `python scripts/sync_agents.py` + `python scripts/sync_agents.py --check` + 全量 `unittest` → 独立 `redteam-auditor` 复审**。
- `docs/manual/INDEX.md` 当前为 `AUDITED`（2026-12-20 封板）；后续任何标准/脚本/分册变更仍须由 `redteam-auditor` 五维审计，P0 清零并重跑测试后方可重新封板，不得自行改为 `AUDITED`。

## Git 仓库与自动隐私守卫

- 本仓库为公开仓库；`.gitignore` 排除 `docs/papers/*.pdf`、`docs/standards/*.pdf`/`*.html`/`*.txt`、`docs/standards/_ocr/`、`docs/standards/_html_assets/`、`docs/standards/_extracted/`、`docs/papers/_extracted/`、`vendor/`、`logs/snapshot/`、`logs/maps/*.png`、`logs/backups/`、`logs/demo/`、`logs/dashboard.html`、`logs/work-order.lock`、`__pycache__/`、构建二进制、同步备份、`.env`/私钥与本地状态目录；Git 只保留原文来源/哈希/OCR统计清单、资料整理规则、转换卡与阅读笔记。
- 版本库保留干净的 `logs/` 模板（画像/台账/空间注册表/账本/经验教训/红队报告）与 Markdown 文档；克隆后按 `docs/upstream-sync-sop.md` 恢复本地 `vendor/` 与可选 PDF 档案库。
- 新克隆或更换机器后先启用自动隐私守卫：`python scripts/git_privacy_guard.py install`（设置 `core.hooksPath=.githooks`）。
- 提交前 `.githooks/pre-commit` 会自动把本机用户目录、项目绝对路径、当前用户名/邮箱替换为 `<USER_HOME>` / `<REPO_ROOT>` / `<LOCAL_PATH>` / `<LOCAL_USER>` 占位符并重新暂存；凭据模式（API Key/Token/私钥等）不会自动写入，而是阻断提交并要求移除/轮换。
- 推送前 `.githooks/pre-push` 会扫描所有即将外发的提交历史；若历史中仍有本机路径或凭据字面量则阻断推送，不会静默改写已提交历史。
- 不把凭据写入仓库；推送前请确认 `python scripts/git_privacy_guard.py scan` 返回 `clean`。
