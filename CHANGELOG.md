# 变更日志

上游来源、完整 SHA 和许可证见 [上游锁](docs/upstream-lock.json)。观察、采纳与实机验收的记录口径见 [上游同步 SOP](docs/upstream-sync-sop.md#01-上游登记与变更日志)。

## 2026-12-22

### 采纳

- 隔离候选在 `cs2_terraform` 之上增加只读端点 `/city/facts`（24 个分区）、MCP 工具 `cs2_city_facts`，以及 `/city/road-graph` 的可选参数 `curves`。读数取自游戏信息面板使用的系统与组件，算法按 build `26983845` 的程序集核对。独立五维审计与返修对照见 [审计记录](logs/manual-audit-report.md#cs2-city-facts-review)。补丁为 [`cs2-city-facts.patch`](patches/cs2mcp/cs2-city-facts.patch)，是本项目自写代码，叠加在地形补丁上；锁定的生产工具注册仍为 83 个。
- 新增 `scripts/capture_snapshot.py`：经桥守卫只读采集整城，自动分块越过端点单次上限并核对总数，供 `run_audit.py` 直接使用。此前仓库没有采集入口，稍大的城市不可能通过完整性校验。
- 新增 `scripts/city_facts.py`：读数先由市长在游戏里对表，连同核对人和证据按「游戏版本 + 桥版本」登记，再解除对应盲区。解除的前提是有体检规则判断数字好坏，脏水、污水倒灌、垃圾溢流、冬季缺电等按影响面分级报出。
- 新增 `scripts/record_metrics.py`：由快照登记时序、归档旧 revision，并转记未满的冷却。
- 零居民且没配齐水电污的新图不再被判为城市故障：full 体检放行道路和生命线，标 `build_scope=LIFELINES_FIRST`。划区改为须有当前存档与 revision 的 full 摘要且放行范围为 `NORMAL`，否则施工钩子和桥守卫拒绝。
- 水电余量的趋势预测改按负载率外推。原算法直接对余量做线性外推，用量刚起步的新城会被判成即将断供。
- 修正：桥返回的电力是游戏原始刻度（10000 = 1 MW），体检此前直接当 MW 用，「超过 40 MW」恒成立；桥守卫对超过 2 MB 的响应会静默截断，现改为 32 MB 上限并报错；游戏中途退出时返回桥接不可用，不再抛未处理异常。

- 新增总规到施工的链路：`scripts/city_plan.py`（总规文件、校验、对比、出图输入、批准登记）与 `scripts/plan_executor.py`（编制工单、逐步预演施工、断点续办、回读核对），示例见 [样例总规](docs/examples/city-plan.sample.json)。`bridge_guard.py` 相应放行 10 个预演路由、外部连接只读路由和持锁回读。
- 新增补缺口清单 `scripts/gap_fill.py`：体检有严重问题时列出能靠补建解决的缺口，由市长逐单批准，执行器核对批准；路网红灯另列 `traffic_fix`，治堵单同样由市长逐单批准并点名位置，不再被自己要消除的红灯拦住；`--manual-check-abnormal` 登记“看过、确实异常”。`build_allowed`、城市健康判定和划区限制没有放宽。
- 新增路口通畅核实 `scripts/junction_review.py`：游戏不提供 v/c，TIA 另接受由市长签字的路口核对单。它只说明当前不堵，开通后须复测。
- 隔离候选升到 `0.9.0-searoc.3`，补丁 [`cs2-planning.patch`](patches/cs2mcp/cs2-planning.patch) 叠加在读数补丁上：10 个建造操作的真预演、拒绝静默拆楼、预制立交、外部连接清单、局部 8 m 地形、路口车流、设施能力读数、自带道路标记。不支持 `dryRun` 的写接口收到 `dryRun` 改为拒绝，不再忽略后真建。
- 市长裁定：外购电足额且留两成余量时冬季本地缺口只提示；变电站满载但游戏未标瓶颈为 high。
- 路网规则调整：过境捷径没有分区或市中心时不适用，严重度改为 high；短路段回溢只有人工实测排队达到段长才 critical，桥的单帧排队只作提示；只涉及地图自带道路的结构问题最高 high。原口径会让自带高速的空白地图无法开工。
- 修正：空间登记漏填高度层时拒绝写入，不再记成 0 m；地形缺高程或水深时选址报 `NO_DATA`，不再抛错或当成 0 m；选址最短边改按米计，默认 320 m。

### 待实机

- `0.9.0-searoc.3` 的预演、立交、外部连接、路口车流和总规施工都没有在游戏里运行过，步骤见 [接入备忘 §9](docs/mcp-setup.md#9-规划与施工隔离候选)。
- `/city/facts` 各分区的数字尚未在游戏里与面板对过表，`cs2_city_facts` 未在运行中的游戏里加载过。验收步骤见 [接入备忘 §8](docs/mcp-setup.md#8-城市读数隔离候选)。对表前所有盲区照旧由人核对。

## 2026-12-20

### 观察

五个公开仓库的默认分支 HEAD 均与已锁定或选定提交一致。下表记录各基线已有的上游变更。

| 仓库 | 默认分支与基线 | 基线涉及的上游变更 |
| --- | --- | --- |
| LancerComet/cities-skylines-2-mcp | `master` · [`d035511`](https://github.com/LancerComet/cities-skylines-2-mcp/commit/d035511273b912bf505aece3f31355f8d370f22d) | 合入交通报告、载具普查、路网读取、相联道路施工和行政区编辑等工具，以及相应集成修复与回归。 |
| mayor-modder/Cities2-MCP | `main` · [`5c6c11d`](https://github.com/mayor-modder/Cities2-MCP/commit/5c6c11d66e3954af20827cb5f6bab977a9dc6fc7) | 更新 Park Adventures 1.7.0f1 Wiki 语料和索引，版本见 [v0.6.0](https://github.com/mayor-modder/Cities2-MCP/releases/tag/v0.6.0)。 |
| Zedas030/cs2-agent-helpers | `main` · [`c741eae`](https://github.com/Zedas030/cs2-agent-helpers/commit/c741eaee55a2c8a97a617e7fe3ce4fbe2588a93b) | 更新 README、横幅和浅色/深色流程图。 |
| HamsterPark/cs2-carto-citymap | `main` · [`8826125`](https://github.com/HamsterPark/cs2-carto-citymap/commit/8826125a010653901c75f8f3debc20006fb82f0d) | 增加市政、公服、特殊交通图标与公园分区，修复机场和停车场的标记分类。 |
| nachocheesedog/cs2-mcp | `main` · [`20bb131`](https://github.com/nachocheesedog/cs2-mcp/commit/20bb131ba863e3e349b59d6dbdaec6a98aebb27f) | 增补社区资料署名，整理示例与示例配置。在该固定提交读取 [地形实现](https://github.com/nachocheesedog/cs2-mcp/blob/20bb131ba863e3e349b59d6dbdaec6a98aebb27f/mod/Terraform.cs)。 |

### 采纳

- 登记四个既有组件及 `cs2_terraform` 移植来源。隔离候选采用 LancerComet `d035511` 作为宿主基线，Nacho `20bb131` 作为地形源码来源。重建入口为 `patches/cs2mcp/cs2-terraform.patch`，补丁携带捐赠者的 MIT 许可副本 `LICENSE.nachocheesedog`。[上游锁](docs/upstream-lock.json)
- 隔离候选仅接入 `level` 局部平整、1–8 个显式刷点。默认预检返回实际笔刷边界和目标点高程；写入由候选守卫通过正式工单锁串行转发，结果不明时先回读。用本机 `26983845` 的游戏程序集编译，禁用自动部署。补丁在干净的锁定基线上重放后与候选树一致；原有 83 项 MCP 工具契约保持一致，候选共 84 项。 [构建与复测入口](docs/mcp-setup.md#7-地形平整隔离候选)

### 待实机

- `cs2_terraform` 隔离候选的游戏内工具加载、预演和地形结果待验。目标安装版本为 CS2 1.7.0f1（Steam build `26983845`），当前实机状态为 `UNOBSERVABLE_MANUAL_CHECK`。[安装核验](docs/research/cs2-build-26983845.md)
