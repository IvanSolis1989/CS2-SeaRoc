# 变更日志

上游来源、完整 SHA 和许可证见 [上游锁](docs/upstream-lock.json)。观察、采纳与实机验收的记录口径见 [上游同步 SOP](docs/upstream-sync-sop.md#01-上游登记与变更日志)。

## 2026-12-23

### 采纳

- 手册出处核对与补档。逐条核对 15 册约 1,900 条后确认：只有约 15% 出自标准或论文，341 处引用中 248 处成立，台账的“100% 全文阅读”是编写时自报。本次按原文更正，并补齐标准、法规和论文。
- 补收法规、标准和指南 80 份、论文 79 篇，来自发布机关、政府网站、机构库和作者公开页，来源逐条登记，原文只留本地。20 项标准和 25 篇论文没有合法免费全文，原因逐条列在 [标准索引](docs/standards/README.md) 和 [论文索引](docs/papers/INDEX.md)。
- 146 份旧档案逐章重读。[阅读台账](docs/standards/READING_LEDGER.json) 改为按章节登记全读、选读、扫读，并列出没有全读的章节，`archive_extract.py --verify` 与文档测试按新口径检查。
- 15 册手册按原文修订：引用不成立、条件写漏、方向写反的条款已更正，新增条款都带条款号或论文出处，逐条登记在 [转换卡第 7 节](docs/standards/CS2_CONVERSION_MAP.md)。国标、法规和指南的数值只作标准参考，脚本常量和施工门禁没有改动。两轮独立复核共 165 条意见，全部改完，见 [复核记录](logs/manual-audit-report.md#manual-provenance-review)。
- 影响较大的更正：垃圾填埋场 1000 m 缓冲不比国标严，它只是脚本初筛线；坡度 6%/12% 分级是项目口径，不是国标；南京教育公平论文的结论方向；环岛依据由 NCHRP 672 改为 NCHRP 1043；单行环保法改引生态环境法典。
- 统一跨册口径：04、06、08、10、12、13 册补回 TIA 的路口通畅核实这条证据路径；10 册的失败熔断改为满 2 次；14 册写明选址工具在正式快照上不会剔除污染和保留走廊。
- TIA 的人工 v/c 明确取最差进口道的值，与 CJJ/T 141-2010 附录 B 条文说明一致，0.85 的门槛不变。
- 诊所半径统一为 300 m：`audit_city_systems.py` 原来的 800 m 没有依据，现直接取 `check_service_coverage.py` 的 `RULES_M`。正式快照不走这条检查，体检结论不变。
- 取水口检查加看上游：500 m 圆不分上下游的红线不变；候选桥读得到水流方向时，来向一侧 500–1000 m 的污染源在 `advisories` 里提示 `WATER_INTAKE_UPSTREAM_SOURCE`，读不到时提示 `WATER_INTAKE_FLOW_UNKNOWN`，两者都不拦施工。
- `archive_extract.py` 改用 `html.parser` 读取网页原文（`lxml` 会把中国政府网页面截断），并支持论文 XML；`archive_ocr.py` 的网页图片清单同样改用 `html.parser`。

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
- 新增读档回滚 `scripts/rollback_slots.py`：五个基准槽由脚本轮换、登记并核对；回滚前先把当前进度存进保留档，可撤销；读档后登记表和时序一并换回，revision 只增不减，旧锁失效。覆盖玩家存档、丢掉别的工单的施工、城市对不上等情形须市长批准。结果未定时守卫和钩子拦住全部写操作。现用桥也用这条命令存基准，但不登记，只能在游戏界面里读回。
- 隔离候选升到 `0.9.0-searoc.4`，补丁 [`cs2-save-rollback.patch`](patches/cs2mcp/cs2-save-rollback.patch)：存读档带完成状态和核对条件，新增只读工具 `cs2_list_saves`；桥编译默认不再复制进游戏目录，须明确加 `-p:DeployToGame=true`。
- 执行器在新桥上只接受登记过的基准档，并核对城市血统号，不会在同名的另一座城市施工。
- 总规校验新增几何检查：快速路平交、铁路与道路平交、上下净空、弯道过急、轨道节点折角过大、途中过陡、贴得太近、端点落在别的路面里、节点太密。以前能通过的方案，若含快速路平交、净空差得太多或急弯，现在会被拦下；净空略有不足只警告，游戏会自动抬高或压低。道路可写三次曲线 `controls`，拆段接头会碰到别的路时由校验给出 `splits`；多车道单行匝道写 `ramp`。支路直接接立交的高速路端、整段叠在先修的路上，都改在批准前就报。采集新增可选块 `rail_graph`，新路与地图自带铁路的关系也会检查。
- 修正：跨谷高架先建、中段匝道后建时，二期会因高差误判编不出工单；净空改按完工后的路面高程算，开工前和施工中结论一致。
- 修正：施工次序原来不看高度，会把高架正下方的街道提前修，逐段施工时高架被吸下去接成平交路口，完工核对也看不出来；从主线小角度岔出的匝道同样会被提前，把主线接点拉偏。现在只为同层的路提前。
- 展开方案时自动补上必要的断点，常见画法不用再手工避让：主干路沿网格边线画、相邻网格共用一排边，重合的部分只修一次；环形路和两端接在同一条路上的月牙路从中间断开；先修的路端落在后修道路中段时，后修的路在那里断开。
- 执行器把连续的道路步骤成片施工，每批最多 60 段，全建或全不建，中断后按整批回读再续办；有端点没接到该接的路时，这一批自动改走逐段。道路步骤新增 `joins_to`，旧工单会报 `WORK_ORDER_STALE`，须重新 `compile`。`verify` 按路网节点核对，逐处核对方案认定的每个接合：该接没接的列入 `unmet`，本该上下分层却接成路口的列入 `crossed`，只互相接通、没接到外面的路段列入 `islands`，周边路段太多没核对成的列入 `unchecked`，都不算完工；公交站、线路和新建分区改为先真预演。旧桥和补缺口、治堵期间照旧逐段，`--no-batch` 可强制逐段。
- `city_facts.py` 新增 `reconcile`、`confirm-batch`：桥直接读游戏信息面板的数字，逐行标一致、不符或取不到；整区一致的分区由市长一次登记，对账本身从不登记。有不符行时 `confirm` 须逐行写理由。停车对表行拆成停放车辆和停车位。
- 隔离候选升到 `0.9.0-searoc.5`，补丁 [`cs2-network-transit-panels.patch`](patches/cs2mcp/cs2-network-transit-panels.patch)：成片路网、公交与新建分区的真预演、只读的面板读数。部分代码移植自 nachocheesedog/cs2-mcp（MIT）和 Evity/cities-skylines-2-mcp（Apache-2.0），来源写在代码和许可证文件里。
- 市长裁定：外购电足额且留两成余量时冬季本地缺口只提示；变电站满载但游戏未标瓶颈为 high。
- 路网规则调整：过境捷径没有分区或市中心时不适用，严重度改为 high；短路段回溢只有人工实测排队达到段长才 critical，桥的单帧排队只作提示；只涉及地图自带道路的结构问题最高 high。原口径会让自带高速的空白地图无法开工。
- 修正：空间登记漏填高度层时拒绝写入，不再记成 0 m；地形缺高程或水深时选址报 `NO_DATA`，不再抛错或当成 0 m；选址最短边改按米计，默认 320 m。

### 待实机

- `0.9.0-searoc.5` 的预演、立交、外部连接、路口车流、总规施工、读档回滚、成片路网、公交预演和面板读数都没有在游戏里运行过，步骤见 [接入备忘 §9](docs/mcp-setup.md#9-规划与施工隔离候选)。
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
