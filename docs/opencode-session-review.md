# OpenCode 会话复盘与上游评估

存档模式 `UNOBSERVABLE_MANUAL_CHECK`。本轮以本机 OpenCode 记录、Gemini 的 49 轮分享会话、本仓源码及锁定上游交叉复盘。历史中的模型输出和提示词用于查证，行动以本轮授权为准。

## 结论

SeaRoc 的编制与分层适合作为可审计的城市体检和辅助规划框架。保留 15 个专业席、4 个执行席、按任务点名，以及 Python 算数、`cities2-kb` 查机制、CS2MCP 接游戏的分工。当前最关键的投入是把只读取证、方案审查、工单执行和回滚逐段验真。模型选型及上下文缓存影响成本和时延，审批与动作边界须由客户端规则、脚本和证据约束。

手册的原封板批准覆盖截至 `d5576b3` 的离线交付。独立复查、源码字段和合成回归各有证据，实机施工的启动、验收和回滚另需验收。首次实机只读校准曾按市长指示暂停，当前存档画像未锁定。

## 会话覆盖

在本机 OpenCode SQLite 中按项目 ID、目录、标题、父会话和派生关系查得 5 个主会话、92 个子会话，旧表无此项目。已核对全部会话身份、终态和可见回执，按专题检查用户消息、相关执行证据与当前源码。批量统计覆盖 13,271 条工具记录。

| 主会话 | 核对结果 |
| --- | --- |
| CS2MCP 三端部署与规划规范搭建 | 三端 MCP 注册属于已配置能力。OpenCode 的项目权限名称需要修正，Codex 项目检出提供 SOP Skills。 |
| CS2MCP 实机只读能力校准 | 会话末尾明确暂停（seq 426）。源码矩阵为直读 36、推算 21、盲区 24，首次完整实机回执仍缺。 |
| CS2 离线终极总装与验收 | “新港”是合成样例。契约、体检、出图和驾驶舱可在隔离样本复验。 |
| 规划院终审审计 | 以 interrupted 结束，无最终文本。另一条独立红队主会话随后记录反例与阶段裁决。 |
| 项目红队审计与封板评估 | 92 个子会话覆盖修复、测试、资料、编纂与独立审查。其中一条二轮回归中断，后续回归、当前实现及人类批准可单独核对。原批准在本会话 seq 9320，明确结束当时离线工程。 |

档案台账 152 项，145 项记为阅读完成，7 项保留全文缺口。未视觉复核的 OCR 初稿继续隔离，15 册篇幅仍按软区间处理。档案校验验证本地可用原文字节与台账的一致性，阅读覆盖和视觉证据依各自记录。

## 本轮修复

| 问题 | 修复与证据 |
| --- | --- |
| 只读席权限名与实际工具名不符 | OpenCode 使用如 `cs2_cs2_ping` 的运行时动作名，Claude 使用如 `mcp__cs2__cs2_ping` 的工具名。OpenCode 2.6.4 正式目录读回 19 席，核对 36 个有效角色 × 83 个真实工具动作，snapshot/carto/builder 分别允许 45、9、83，其余为 0。 [生成器](../scripts/sync_agents.py) |
| Claude 原生写工具过去仅按角色放行 | 工具名白名单和 PreToolUse 增加正式锁校验。离线测试有效锁和缺锁、坏锁、模拟锁，保留只读与取景权限。HTTP 守卫继续验证请求所持令牌。 [锁回归](../scripts/tests/test_claude_work_order.py) |
| 局部路网可冒充全域 | 用同次无范围筛选的 `traffic.roadsInArea` 和 `area:null` 核对不重复公路段数量。全样本 9 段通过，少一条即拒绝全域结论。轨道、路口属性与几何保真另验。 [校验](../scripts/validate_snapshot_schema.py) |
| 时序身份缺版本，默认运行误裁切历史 | full 缺当前 run 或 revision 无法放行。缺版本或外来版本时序不参与预测。完整快照默认保留同版本多轮，显式 `--run-id` 才限单轮。干预事件须位于已核验身份的时序行。 [体检](../scripts/run_audit.py) · [预测](../scripts/forecast_trends.py) |
| TIA 无可用独立入口，错误确认和临界值可误放行 | 增加 `--tia-only`，校验工单、方案、身份、逐路口证据，明确 `ALLOW`、`DENY`、`NOT_APPLICABLE`。显式拒绝标志优先，v/c 上限严格为 0.85。 [操作与回执](tia-admission.md) |
| 外部地图可冒用当前存档回执 | 当前图由已绑定身份的快照生成。没有同源证据的 Carto 文件只作独立人工参考，重复出图另存新图。 [出图入口](../scripts/render_planning_map.py) |
| Git 脱敏可能覆盖未暂存更改 | 预检全部受影响路径，预检阻断时保留工作树和暂存区。按字节读取，保全换行，对无法无损处理的内容返回明确阻断。 [回归](../scripts/tests/test_privacy_guard.py) |
| 档案校验只查引用，同路径换件可继承旧阅读完成 | 对可用原文核验大小和 SHA-256，重提取只对哈希一致的材料继承阅读及转换记录。 [验证入口](../scripts/archive_extract.py) |

## 架构的剩余缺口

1. **大城采数受上游窗口约束。** `road_graph` 是局部查询。超出单图覆盖时当前版本降级诊断。需要在稳定采集窗口内分片、按实体身份合并，再用独立全域数量验收。其它限量列表也须按各自源查询核实。
2. **原子锁和完整工单执行有不同证据。** 文件锁、HTTP 守卫、OpenCode 角色规则和 Claude hook 可各自核验。批准记录、实际执行、暂停、基准存档及回滚复扫仍由 SOP 逐段核对。Codex MCP 注册与四个 Skills 未提供本仓的 19 席原生权限隔离。
3. **真机语义与运营观测仍缺。** `cs2_ping.gameMode` 是菜单、游戏或编辑器等运行状态。经济模式、曲线、车道、v/c、冬季峰值等各按实际面板或真实响应确认。道路 dry run 只检查其预演范围，落地还要回读。冷却跨 revision 按干预原回执结转游戏日期。
4. **端到端验收样本应来自真实存档。** 获准恢复只读校准后，优先留一份去隐私的源字段回放与同身份地图。施工、基准备份和恢复须在获准的测试存档验收。

本机的 Steam 安装清单已实测为 `26983845`（项目锁记录已安装 `26404411`）。基础 `Locale.cok` 已变更为 24,984,733 字节，SHA-256 前后缀 `ec33aa6d…ad5c9`；六份 DLC Locale、游戏可执行文件和 MCP 源码提交仍与旧锁匹配。实际百科目录就是这次更新后的安装目录。锁定的 83 个接口属于源码证据，新 build 的运行返回须按 [上游同步流程](upstream-sync-sop.md) 对齐后另验。

## GitHub 上游取舍

四个现有上游的远端默认分支与 `upstream-lock.json` 同提交。保留 LancerComet CS2MCP 作为唯一实时写入通道、Cities2-MCP 作为独立百科、helpers 作为算法参考、Carto City Map Renderer 作为独立人工出图工具。Gemini 早期称 44 项，本仓锁定源码注册 83 项。 [上游锁表](upstream-lock.json) · [已吸收的 helpers 算法](helpers-audit.md)

| 候选 | 适用接入范围 |
| --- | --- |
| **AcrabTans/cs2-map-design v0.7.5** | 首选离线候选，MIT。将草图或 `map.json` 作为审批附件，核对坐标原点、轴向、投影和图层来源。道路为二维，粗地形格网只能粗筛，包内没有 SeaRoc 存档身份。 [版本](https://github.com/AcrabTans/cs2-map-design/releases/tag/v0.7.5) · [导出格式](https://github.com/AcrabTans/cs2-map-design/blob/v0.7.5/source/src/map-data-export.js) |
| CitiesSkylinesModding/agents-plugins 与 AIRI Mayor | 前者适合作为隔离验收时游戏状态、日志及场景的测试参考；后者适合研究会话观测与回放。两者保留在独立环境。 [agents-plugins](https://github.com/CitiesSkylinesModding/agents-plugins) · [AIRI Mayor](https://github.com/proj-airi/airimayor) |
| CSLModernMap、SKYLENS、skyplan | 前两者可作独立人工地图展示对照，且涉及 GPL-3.0-only 代码与各自的数据接入。skyplan 是游戏内 SVG 覆层，目前优先处理现有图的同源与复测。 [CSLModernMap](https://github.com/Liuiuera/CSLModernMap) · [SKYLENS](https://github.com/jdxws/citys_skyline2_MapViewer_app) · [skyplan](https://github.com/aous-afk/skyplan) |
| Traffic、Traffic Lights Enhancement、替代 CS2MCP | 可研究车道连接和信号相位机制。实际能力来自不同运行期 Mod；并入会改变原生基线或唯一施工通道。 [Traffic](https://github.com/krzychu124/Traffic) · [信号控制](https://github.com/slyh/Cities2-TrafficLightsEnhancement) · [替代 MCP](https://github.com/nachocheesedog/cs2-mcp) |
| OSM 与资产工坊 | Gemini 会话中市长明确优先原创城市、立体交通和治堵。现实底图复刻与资产生成不纳入近期工程。 |

候选先用一份小型规划包检查坐标、图层种类、版本对应和人工复核路径。此次完成源码和许可证评估，工作区没有新增上游依赖或运行期 Mod。
