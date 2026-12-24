# CS2-SeaRoc 独立红队对抗审计报告（六项穿透式复核）

- **模式声明：`finite` 仅来自离线“新港”样例画像；真实游戏模式为 `UNOBSERVABLE_MANUAL_CHECK`，本次未连接实机、未调用任何 CS2 写工具。**
- 审计角色：`redteam-auditor`（独立只读对抗复核）。
- 审计日期：2026-12-19。
- **封板结论：不放行。P0 = 6，P1 = 15，P2 = 6。`docs/manual/INDEX.md:3` 必须继续保持 `DRAFT`；禁止把旧报告的“P0=0”或 `audit_summary.json` 的 `ok:true` 当作实机封板依据。**
- 证据边界：当前目录无 Git 元数据、无 186 行版 `AGENTS.md` 备份、无 CodeGraph 索引；本次按用户列出的设计目标、当前源码、vendor C#/TS、现有离线证据及纯内存复现审计，未做真机施工或客户端鉴权写入试验。
- 审计基线（SHA256 前 16 位）：`AGENTS.md=8ff99998bda54a03`、`scripts/source_contract.py=024b214407aa0512`、`scripts/run_audit.py=0cceafb1fd970af6`、`scripts/sync_agents.py=0ca7581fd29b6ae1`、`scripts/forecast_trends.py=7065465222b9d9d2`、`docs/agents/REGISTRY.json=7eaeb633141a6396`。

## 一、P0：阻断封板

### P0-01　总控把 T1 红灯包装成 `ok:true / status:OK / issues_total:0`

**位置**

- `scripts/forecast_trends.py:185-195`：无论 `breached/critical/T1_REDLINE_OVERRIDE` 多少，固定返回 `ok: True`。
- `scripts/run_audit.py:186-195`：把该执行态 `ok` 直接映射为步骤 `status="OK"`；`scripts/run_audit.py:65-66` 还给没有 `issues_total` 的 forecast 补 `issues_total=0`。
- `scripts/run_audit.py:207-228`：仅以各步骤执行态计算总 `ok`，没有城市健康或 T1 放行否决。

**现存证据与复现**

- `logs/snapshot/audit_summary.json:1`：`ok:true`，forecast 为 `status:"OK"`、`issues_total:0`。
- 同一输入的 `logs/snapshot/audit_forecast.json:1`：却有 `breached:3`、`critical:2`、`t1_redline_override:2`。
- 因而同一批数据同时表达“总控全绿”和“五项红灯/两项 T1 覆盖”，不是语义差异可以消除的矛盾；下游若用总 `ok` 门控施工，会直接越过 T1。

**封板修复门槛**

- 分离 `pipeline_ok`（脚本是否跑完）与 `city_health_ok/build_allowed`（是否存在红灯或人工盲区阻断）；T1/breached 必须使 `build_allowed=false` 并产生非零门禁结果。
- 增加“当前这份三 breached + 两 T1 样本不得总绿”的回归测试，禁止再用 `forecast.ok` 表示城市健康。

### P0-02　离线“新港”样例没有存档隔离，会继承错误模式、冷却期、地图和待拍板卡

**位置**

- `logs/save-profile.json:3-21`：当前 `active="新港"`、`economy_mode="finite"`，证据仅为 `user_confirm`，没有 `synthetic/offline` 标记，也没有 `save_id/map_id/run_id`。
- `scripts/detect_game_mode.py:193-195,244-253` 与 `scripts/_common.py:170-185`：画像只按城市名复用；同名的新存档无法区分。
- `logs/metrics/timeseries.jsonl:1-3`：三行都没有城市或存档标识，却含离线税率、轨交干预。
- `scripts/run_audit.py:168-177`：不加城市过滤地读取全部时序；`scripts/forecast_trends.py:66-123` 同样没有存档维度。
- `scripts/render_dashboard.py:47-85`：独立拼装 active 画像、总索引、全部时序、mtime 最新地图和待拍板卡，不校验它们是否属于同一城市/存档。
- `logs/work-order-state.json:1`：当前虽为空，但 schema 本身没有城市/存档绑定；`logs/agent-sessions.json:9-23` 也没有城市维度，复用会话时可带入旧城市上下文。
- `logs/pending-decisions.json:6-23`：明确是“新港”离线样例卡，也会被驾驶舱无差别展示。

**复现结果**

- 将夹具城市改为“新港”，`detect_game_mode.detect(...save=False)` 返回 `finite/profile`；这意味着未来同名真机存档会继承离线模式。
- 改为“另一座城市”不会继承该画像，说明风险不是“所有不同城市必然串模”，而是**同名碰撞 + 驾驶舱无一致性校验 + 时序完全无隔离**。
- 把离线 `transit_grade` 事件放入任意城市时序，得到 `IN_COOLDOWN`、`rollback_blocked=true`，证明可误触发冷却。

**封板修复门槛**

- 所有画像、时序、快照、工单、空间注册表、地图回执、待拍板卡和会话账本绑定 `city_id/save_id/run_id`；离线数据必须有 `synthetic:true` 并独立命名空间。
- 首次接入真机必须重新人工确认模式；任何身份不一致、缺失或 `synthetic↔live` 混用都应硬阻断，而不是“尽量过滤”。
- 当前 `active_wo=null`、Agent 全部 `IDLE` 只能证明没有现存工单/会话污染，不能豁免 schema 隔离要求。

### P0-03　Single-Writer 只是提示词约束，主 Session 与只读专员均可经 Shell/HTTP 绕过

**位置**

- `opencode.jsonc:19-22` 与 `.claude/settings.json:2-7`：只拒绝 CS2/MCP 工具名，没有限制 Shell/Bash 对 localhost 发请求。
- `docs/agents/snapshot-analyst.md:5`、`docs/agents/carto-visual-inspector.md:5`：两者均持有 `Bash`；生成的 `.opencode/agents/snapshot-analyst.md:8` 与 `.opencode/agents/carto-visual-inspector.md:8` 也为 `bash:true`。
- `vendor/cities-skylines-2-mcp/mcp-server/src/index.ts:15,31-36`：桥接默认是 `http://127.0.0.1:8642`；`vendor/.../HttpBridgeServer.cs:140-148`：变更端点接受 POST 后在游戏主线程执行。
- `scripts/sync_agents.py:66` 计算的 `has_write_tools` 后续完全未使用；`scripts/sync_agents.py:68` 又按角色名强制覆写 `write`，因此非 planner 一旦新增 `Write/Edit`，现有检查可能漏报。
- `logs/work-order-state.json:1` 只是静态 JSON，没有原子抢锁/CAS/进程互斥实现；`scripts/` 中没有工单写锁管理器。

**渗透逻辑（未执行）**

- 在 Main、snapshot-analyst 或 carto-visual-inspector 的 Bash 权限上下文直接向本地 `/sim/control` 或其他 mutating path 发 POST，即不经过 `cs2_*` 工具白名单，也不经过 builder-ops。
- 因而“主 Session 物理硬锁”“snapshot/carto 零写权”“全院唯一写者”均不能由当前配置和 `sync_agents.py --check` 证明。

**封板修复门槛**

- 在真正执行边界统一拦截桥接写端点：最小方案是由唯一受控 wrapper/broker 持有写通道，其他角色无网络/令牌/进程写路径；仅有 MCP deny 列表不算闭环。
- 工单获取必须具备原子 Single-Writer 锁和存档身份；增加 Main、snapshot、carto 三条绕过路径的对抗测试。
- 同时验证 builder-ops 未被全局 deny 误封，不能为“堵绕过”又把唯一合法施工通道关掉。

### P0-04　“严格源码契约”接受未标注补充字段，并将其转成盲区绿灯

**位置**

- `scripts/validate_snapshot_schema.py:28-182`：只检查已知块，没有拒绝或标记未登记字段。
- `scripts/source_contract.py:713`：`view = dict(s)` 原样保留所有输入键，很多未覆盖键会进入后续审计。
- `scripts/audit_city_systems.py:268-287`：直接消费 `education.<level>.capacity/students` 并计算饱和度；而 `scripts/source_contract.py:207-208` 又把分学段容量/在校人数列为盲区。

**纯内存复现**

1. 在合法 `source_aligned_sample.json` 上增加 `education.elementary={capacity:100,students:0}`。
2. `validate_snapshot_schema.validate()` 返回 `ok:true`。
3. `audit_city_systems()` 输出 `saturation_pct:0.0` 且无教育问题，同时 `observability` 仍称 `education_capacity_enrollment` 是盲区。

这形成“同一份输出中数值绿灯与盲区声明并存”的契约绕过。人工补充数据并非一律禁止，但必须带来源、时间、确认者和 `manual_supplied` 状态，不能冒充源码直读。

**封板修复门槛**

- 源码载荷使用严格 allowlist；补充数据只能进入独立 `manual_overrides` 命名空间并带 provenance。
- 盲区的人工确认状态与能力盲区分类分开建模；未确认补充字段不得产生绿灯。

### P0-05　道路/建筑/路网限量截断不报警，“全城体检”可只检查片段仍放行

**位置**

- vendor `RequestHandlers.Build.cs:152,178-199`：道路默认 100、最大 500；`RequestHandlers.Build.cs:469,486-512`：建筑同样默认 100、最大 500。
- vendor `RequestHandlers.Vehicles.cs:387-415,480-490`：road graph 半径最大 2000 m、边数最大 3000，超出只增加 `roadsMatched` 而不完整返回。
- `scripts/validate_snapshot_schema.py:100-177`：不比较 `totalMatches/returned/roadsMatched` 与实际数组长度，也没有空间覆盖完整性检查。
- `scripts/run_audit.py:154-180,216-232`：没有分页/分片采集或 `coverage_complete` 门禁。

**纯内存复现**

- 保留 9 条 road-graph 边，却把 `roads.totalMatches`、`buildings.totalMatches`、`road_graph.roadsMatched` 改成 9999；校验仍返回 `ok:true`、`errors:[]`、`warnings:[]`。

**封板修复门槛**

- 每个限流接口必须有分块采集清单和完整覆盖证明；`totalMatches != returned`、声明数与数组不符、服务区域未覆盖时输出 `COVERAGE_INCOMPLETE` 并阻断总放行。
- “样本体检”和“全城体检”使用不同状态，禁止样本结果继承全城 `ok`。

### P0-06　冷却期既跨指标误伤，又把垃圾 T1 红灯压成禁止处置

**位置**

- `scripts/forecast_trends.py:29`：T1 集合只有电力、水和现金，没有 `garbage_load_pct`；与 `AGENTS.md:72,97` 及 `docs/manual/09-ecology-and-resilience.md:25-27` 的污染/垃圾红线不一致。
- `scripts/forecast_trends.py:87-123`：任何有效干预都进入统一 active 集；`scripts/forecast_trends.py:166-182` 对**所有指标**套用最长冷却，未建立“干预类型 ↔ 受影响指标”的关系。

**纯内存复现**

- `garbage_load_pct=100` 且同期有 `tax_fare` 干预：输出 `severity=breached`，但 `status=IN_COOLDOWN`、`rollback_blocked=true`，没有 `T1_REDLINE_OVERRIDE`。
- 同期 `tax_fare` 也会让无关的小学饱和度、垃圾指标全部进入冷却，且取所有 active 冷却的最大剩余月数。

**封板修复门槛**

- 冷却必须按干预类别和指标域匹配；T1 集合与宪章逐项对齐，至少覆盖垃圾/污染生命线。
- 增加“税率冷却不影响垃圾/小学无关指标”“垃圾 breached 必须 T1 override”“多干预不得错误取全局最长冷却”的回归测试。

## 二、P1：必须修补

### P1-01　冬季峰值及多项盲区仍输出可用于绿灯的确定数值

- `scripts/source_contract.py:502-512` 把当前 `consumption` 改名为 `peak_demand_mw`；`scripts/audit_city_systems.py:119-128` 再乘 1.25 生成冬季峰值，`145-146` 可直接通过。
- 纯内存复现：当前发电 1000 MW、用电 100 MW，输出 `winter_peak_demand_mw=125`、`winter_reserve_pct=700`，无任何电力问题；字段没有 `estimated=true`。虽然 `docs/manual/07-utilities-lifelines.md:13` 说明 1.25 是估算，且 observability 仍提示盲区，但它违反 `docs/capability-truth-matrix.md:175` 的“对应盲区统计字段为 null/UNOBSERVABLE”契约。
- 同类问题：`scripts/audit_city_systems.py:623-640` 在企业、进口、休闲数据缺失时仍输出 `bad_company_clusters=0`、`imports_high=0`、休闲计数 0；`scripts/source_contract.py:744-752` 在没有线路时把 `rail_skeleton` 设为 `False`，把“无轨道线路”误当“无轨道骨架”。
- 修复：估算值显式标记、不得作为 T1 实测绿灯；缺数据计数改 `null/UNOBSERVABLE`；拆分“线路存在性”与“骨架 unknown”。

### P1-02　真值表存在可证伪的字段/能力错误

- `scripts/source_contract.py:93-94` 和 `docs/capability-truth-matrix.md:37,90` 把 `service_budgets.services` 写成字典；真实 vendor `RequestHandlers.Economy.cs:150-176` 返回的是数组，元素含 `name/budgetPercent/efficiencyPercent/estimatedUpkeep/buildings`。
- `docs/capability-truth-matrix.md:169` 与 `scripts/source_contract.py:233-234` 称建筑户数/岗位数完全不可得；但同一真值表 `:47` 已承认 inspect 有 Household/Employee，vendor `RequestHandlers.Perception.cs:461-489` 直接返回 `renterCount/renters[].citizens/employees`。
- 正确口径应是：列表接口无入住容量/入住率，逐实体 inspect 可给部分租户、市民和员工计数；不能把“入住率/容量仍盲”扩大成“户数/岗位数全无”。

### P1-03　`z_layer_from_road_y` 是声明能力，不是已实现能力；Z 基准也未定义

- 声明位于 `scripts/source_contract.py:184-185` 与 `docs/capability-truth-matrix.md:140`。
- `scripts/source_contract.py:677-700` 生成审计 edges/nodes 时只保留 x/z，丢弃 y；`scripts/audit_road_hierarchy.py:61-150` 不做任何 Z 分类。
- `scripts/spatial_registry.py:108-112` 的 check 只做 XY 矩形命中，传入 z_layer 仅回显规则，不校验道路实际标高或地形。
- `AGENTS.md:85`、01/02/03 分册和 vendor `RequestHandlers.Roads.cs:58-67` 之间还缺“相对地形抬升/绝对高程”的统一基准说明。
- 修复：未实现前把该指标改为盲区/人工核对；若实现，保留 y、明确 datum，并增加跨层冲突测试。

### P1-04　Codex 0.164.0 不会自动发现当前四个 SOP Skill

- `scripts/sync_agents.py:16-22,114,176-189` 只生成 `.claude/skills` 和 `.opencode/skills`；项目中不存在 `.agents/skills` 或 `.codex/skills`，`docs/skills` 不是 Codex 自动发现目录。
- 官方 `openai/codex` tag `rust-v0.164.0` 的 `codex-rs/ext/skills/src/host_roots.rs:24-25,85-105,148-154` 明确扫描 `.agents/skills`，并从项目配置目录加入 `skills`；没有扫描 `docs/skills`。
- 四份 Skill 当前在 docs/Claude/OpenCode 三处字节一致，但这不等于 Codex 可用。最小修复是增加 `.agents/skills` 同步目标及 0.164.0 实际发现测试，不能只在 Registry 里写“Codex 通用”。

### P1-05　同步/权限门禁没有覆盖生成物一致性与 builder 实际可用性

- `scripts/sync_agents.py:183-189` 的 parity check 只比较 Skill，未比较 14 个 Agent 的生成正文、`opencode.jsonc`、`.claude/settings.json` 或 Registry。
- `scripts/tests/test_runtime.py:10-22` 和 `scripts/tests/test_offline_assembly.py:66-83` 只验证静态声明，不执行客户端权限判定，也不覆盖非 planner 偷加 `Write/Edit` 的样例。
- 本次独立逐字检查：当前 14 个 Agent 正文与真源一致，10 个规划局无 `{{}}/${}/<% %>`，当前 `sync_agents.build(write=False)` 返回 OK；这是当前状态证据，不能弥补检查器覆盖缺口。
- `opencode.jsonc:19-22` 全局 deny 与 `.claude/settings.json:4-6` 全局 deny 同时存在，而 builder 只有 tools 白名单，没有明确的权限例外和实机鉴权证据。必须在目标客户端分别验证“Main 不能写、builder 能 dryRun、其他角色不能写”。

### P1-06　redteam-auditor 按生成配置无法完成自己的报告写入职责

- `docs/agents/redteam-auditor.md:14` 要求输出到 `logs/manual-audit-report.md`。
- 但其工具在 `docs/agents/redteam-auditor.md:5` 只有 Read/Grep/Glob/KB；`.opencode/agents/redteam-auditor.md:6-11` 为 write/edit/bash 全 false，`.claude/agents/redteam-auditor.md:5` 同样无 Bash/Write。
- `scripts/sync_agents.py:68,73-79` 又强制只有 builder-ops 是 writer。
- 最小修复：只给该角色增加**单文件、单路径的报告写入例外**，或由主控接收 ≤20 行回执后代为落盘；不得借“绝对只读”名义配置一个无法交付的岗位。

### P1-07　首选 SOP 含不可执行命令，治堵 SOP 与实际套餐不一致

- `docs/agents/snapshot-analyst.md:19` 使用 `--save-profile`；`scripts/run_audit.py:237-244` 只接受 `--state-profile`，首选全城体检命令会因未知参数失败。
- `docs/skills/cs2-fix-traffic/SKILL.md:11` 声称交通套餐包含“城市系统”；实际 `scripts/run_audit.py:40` 的 traffic 只有 schema/mode/road_hierarchy/multimodal_transit/forecast，没有 city_systems。
- `docs/agents/snapshot-analyst.md:42` 使用 `T1_REDLINE`，而代码和宪章统一状态是 `T1_REDLINE_OVERRIDE`，需消除状态别名。
- 修复后以 CLI 真实退出码和步骤集合做文档契约测试，不能只检查字符串存在。

### P1-08　新片区双波路由漏掉轨交局，System 1/2 边界也不够可判定

- `AGENTS.md:40` 要求 System 2 第一波硬约束包含轨交；但 `AGENTS.md:63` 新片区第一波只有 road/landuse/utilities，第二波为 03/04/06/08/09/10，两个波次都没有 02 `transit-rail-agent`。
- `docs/skills/cs2-plan-district/SKILL.md:17` 又包含 `trans`，证明总表与 SOP 不一致。
- `AGENTS.md:39-40` 的“补小设施/微调分区/大改造”没有定量边界，可能把本应 System 2 的高密分区或设施降级成快反射。
- 修复：把 02 纳入新片区硬约束波次；以是否新增高密住宅、新轨交、立交、医院/大学/枢纽及 TIA 阈值给出确定路由表。

### P1-09　“风向未知按 1000 m 保守缓冲”没有代码实现

- 规则在 `docs/manual/09-ecology-and-resilience.md:19`。
- `scripts/find_buildable_zone.py:193-205` 只在 `downwind_deg is not None` 时加下风向判定，未知时仍仅使用各污染源默认半径，没有 1000 m 兜底。
- `scripts/audit_city_systems.py:351-387` 同样在 wind 缺失时只执行基础缓冲。
- 修复：对人工提供的污染源在风向未知时执行 `max(base_buf,1000m)`；若污染源本身不可见，则保持 UNOBSERVABLE，不能借保守半径宣称全城安全。

### P1-10　TIA 的 10%–15% 与两街坊准入没有确定性门禁

- `AGENTS.md:98` 和 `docs/manual/05-zoning-and-housing.md:73-80` 同时要求 ≤2 街坊、≤现有人口 10%–15%。
- `scripts/audit_city_systems.py:324-335` 只做事后 20%/35% 阈值告警，没有 10%–15% 拦截，也没有两街坊校验；例如 5000 人城市允许上限 500–750，但脚本到 1200 才预警。
- 当前 v/c 又是盲区，因此不能把脚本 `ok` 当 TIA 准入。需增加施工前 `tia_admission` 判定和“人口 5000、两街坊、人工 v/c 证明”的边界测试。

### P1-11　0–5000 人白纸开荒会让 full 体检直接 ERROR

- `scripts/check_service_coverage.py:95-96` 在无住宅/需求点时抛 `ValueError`。
- `scripts/run_audit.py:196-199,211-224` 将该步标 ERROR 并使 full 总 `ok=false`。
- 纯内存全链路复现（所有 detail 写入均以内存替身抑制）：0 人口、0 建筑时 `full.ok=false`，`service_coverage.status=ERROR`，错误为“缺少 demand_points 或 residential buildings”。
- 修复：白纸阶段输出 `NOT_APPLICABLE/BOOTSTRAP`，服务覆盖按“尚无需求点”处理，并给最小道路、水电、首块低密住宅的冷启动基线；不得伪造 100% 覆盖。

### P1-12　人类手搓曲线会被 silently 拉直，无法可靠重新扫描接力

- vendor 道路列表只给 start/end（`RequestHandlers.Build.cs:181-188`），road graph 也只给 Bezier a/d 端点（`RequestHandlers.Vehicles.cs:426-438`），没有 b/c 控制点。
- `scripts/source_contract.py:835-839` 用两端点生成渲染折线；`:795-804` 又把同一条弦用于噪声源；`scripts/audit_road_hierarchy.py:106-120` 在无补充曲线时也只能使用端点。
- 本次 `render_view` 复现第一条道路输出仅 `[[-480,-320],[0,-320]]`。真实长度虽保留，曲线几何、噪声距离、货运穿区与 2D 视觉复核仍可能错误。
- 修复：增加 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE` 保真标记；曲线相关几何判断不得按直线绿灯，使用人工截图复核，并在人工改动后按 save/run revision 全量重扫和失效旧空间注册项。

### P1-13　CS2MCP.dll 失联时没有“纯截图参谋”降级 SOP

- `docs/skills/cs2-live-probe/SKILL.md:17-20` 依赖 MCP 快照；`docs/agents/carto-visual-inspector.md:17-22` 的截图仍来自 `cs2_screenshot`，桥接失联即不可用。
- 现有架构没有定义 `BRIDGE_OFFLINE` 状态、人工提供截图的入口、截图必备面板清单、旧 JSON 禁止复用规则，也没有禁止降级期施工/写时序的明确条款。
- 最小修复：复用现有 carto-visual-inspector，不扩编；允许其读取人类提供的本地截图，只输出可见事实、手工测量与 UNOBSERVABLE 清单，禁止所有施工与伪造快照。

### P1-14　分册存在截断、重复补行和自相矛盾，不能作为轻量 Agent 的稳定真源

代表性证据（不是穷举）：

- `docs/manual/02-rail-and-transit.md:16` 以“换乘”结束，句子未完成。
- `docs/manual/05-zoning-and-housing.md:147` 把“1200”截成“120”，`:148` 把工具阈值说明截断。
- `docs/manual/10-aesthetics-policy-perf.md:58` 把 `v/c ≤0.85` 截成 `v/c ≤0`，与同文件 `:27` 冲突。
- `docs/manual/01-highway-and-grid.md:118,121,174`、`docs/manual/06-economy-and-fiscal.md:119,123,127`、`docs/manual/07-utilities-lifelines.md:75,81,99,103`、`docs/manual/08-society-and-services.md:40-64,75-125`、`docs/manual/09-ecology-and-resilience.md:58-125` 也有大量截断/重复核验行。
- `scripts/tests/test_offline_assembly.py:85-97` 只检查 120–220 行， incentivizes 补行而不检查句子、阈值或重复内容。
- 修复：从原始完整句重建分册，不追求行数凑数；增加截断、未闭合代码标记、重复段落和关键阈值一致性测试。

### P1-15　水域判定两个阈值不一致，0.05–0.5 m 水深可被选址放行

- `scripts/source_contract.py:148-149,622` 的源码派生水掩膜使用 `>0.05 m`。
- `scripts/find_buildable_zone.py:117,124-135` 默认只有 `>0.5 m` 才判水域；源码归一化提供 raw water depth 时，选址走后者。
- 结果是同一水体在渲染/真值派生中算水，在可建地块中却可建设。需统一阈值，或明确“涉水可建”是另一项经人类审批的规则并输出例外证据。

## 三、P2：优化建议与口径修正

### P2-01　“24 vs 23”根因已查明，不是键名冲突或专项遗漏

- 真值表 24 项没有重复 ID；`source_contract.matrix_summary()` 为 `36/21/24`。
- `scripts/run_audit.py:96-100` 以 metric 去重；唯一未进入 full 聚合的是 `game_economy_mode_unlock_all`。
- `scripts/run_audit.py:126-145` 仅在模式状态为 UNOBSERVABLE 时加入该指标；命中 `finite/profile` 后不再算“当前未观察”，故 23 = 当前未解决盲区，24 = 源码能力盲区总数。
- 但 `docs/capability-truth-matrix.md:174` 写“所有盲区必须输出”，容易产生合规争议。建议显式输出 `capability_blind_total=24`、`unresolved_blind_total=23`、`manually_resolved=[game_economy_mode_unlock_all]`，而不是改代码硬凑 24 个 UNOBSERVABLE。

### P2-02　AGENTS.md 106 行保留了用户点名的硬约束，但无法证明与 186 行版逐行等价

逐项核查通过：六条主 Session 硬锁（`AGENTS.md:5-11`）、14 席（`:13-36`）、System 1/2（`:38-41`）、禁止索要 `.py`（`:55`）、T0–T5（`:70-77`）、暂停锁/五槽/dryRun/两阶段（`:89-96`）、红队 DRAFT/AUDITED 门禁（`:100-104`）均仍存在。

缺失的旧版基线使“未丢失任何其他约束”不可证。建议保留旧版归档和结构化红线 checklist；当前真正的问题不是这几项被删掉，而是 P0-03 的执行层未兑现，以及 P1-08 的路由漏项、P2-03 的机器可读上限不一致。

### P2-03　builder-ops 的机器可读回执上限是 20，而法定要求是 15

- `docs/agents/builder-ops.md:7` 为 `output_limit_lines: 20`，`docs/agents/REGISTRY.json:256` 同样为 20。
- 但 `AGENTS.md:11` 与 `docs/agents/builder-ops.md:11,14` 均要求 ≤15 行。
- 改为 15，并由 `sync_agents.py` 对角色特定上限做硬校验。

### P2-04　月预算在多处以“周”命名，财务证据单位不严谨

- vendor `RequestHandlers.Economy.cs:66-75` 明确 budget 是 monthly rates；`scripts/source_contract.py:459-466` 也按月率换算跑道周数。
- `scripts/city_growth_check.py:178,186,265` 却写“周平衡/周支出/收入/weekly_balance”，`docs/manual/06-economy-and-fiscal.md:74` 继续沿用。
- 比率本身不受周/月标签影响，跑道换算也已有依据，但报告单位必须统一为月率，避免轻量模型二次换算。

### P2-05　真值表还有若干低风险字段笔误

- `docs/capability-truth-matrix.md:94` 与 `scripts/source_contract.py:102` 把 heights 写成 `string row-major`，实际校验和计算均按数值数组，应改“number[] row-major”。
- `scripts/source_contract.py:137-138` 使用 `loan{...}`，而真值表 `:48` 的准确字段是 `currentLoan`。
- `scripts/source_contract.py:141-142` 的 `running/stages/watchdog` 与 `docs/capability-truth-matrix.md:68-70` 的真实 `jobs/state/counts/activeTool/tools/watchdogReactivations` 不完全一致，应按端点拆开。

### P2-06　驾驶舱状态样式与数据来源提示需修正

- `scripts/render_dashboard.py:131-133` 只把 OK/PASS/SUCCESS/NEEDS_CONFIRMATION 当绿色，合法 `PROFILE_CONFIRMED` 会落入 bad；`NEEDS_CONFIRMATION` 反而被列绿色也不合理。
- `scripts/render_dashboard.py:93-119` 的画像卡没有城市名/存档 ID/合成数据横幅；建议先修身份模型，再按实际状态着色，而不是用 CSS 掩盖数据问题。

## 四、六项任务的通过与未通过汇总

| 审计项 | 已通过证据 | 未通过/缺口 |
|---|---|---|
| 1. AGENTS.md 防过度压缩 | 用户点名的六硬锁、14 席、T0–T5、Single-Writer、暂停锁、两阶段、红队门禁、禁止索要脚本名均有文本保留 | 无 186 行基线；System 2 路由漏 02；builder 机器上限 20≠15；执行层被 P0/P1 穿透 |
| 2. 源码契约与 24/23 | vendor 注册工具 83 个与合同名单完全匹配，45/38 无重叠；road startNode/endNode 的整数映射核对无误 | P0-01/04/05/06、P1-01/02/03/12、P2-01/04/05；现有测试只查工具名出现，未证明每个工具的真实读写路径 |
| 3. 权限/同步/Codex | 当前 14 个 Agent 正文一致；10 局无动态变量、无 CS2/Bash/Write；四 Skill 三处字节一致；`build(write=False)` 当前 OK | Main/Snapshot/Carto 可经 Shell 绕过；同步检查不覆盖生成物；redteam 无报告通道；Codex 0.164.0 不发现 Skill |
| 4. 跨分册/五期规则 | ≤6/6–12/>12 坡度分级有代码落地；T1 override 的基本分支存在 | 冷却全局误伤、垃圾未入 T1、Z 未实现、风向 1000 m 未实现、TIA 无门禁、路由漏项、水域阈值不一致 |
| 5. 账本污染/真机切换 | 当前工单为空、Agent 全 IDLE，无现存施工锁可继承 | 画像/时序/快照/地图/决策卡可混用；工单与会话 schema 无身份；离线样例未隔离 |
| 6. 实机封板场景 | 可复用现有 snapshot/carto/builder，不需要扩编 | 白纸 full ERROR；曲线拉直；DLL 失联无截图降级；限量快照不能称全城 |

## 五、三个轻量实战场景的最小侵入式补齐（不扩编）

### 场景 A：0–5000 人白纸开荒

1. `service_coverage` 增加 `BOOTSTRAP/NOT_APPLICABLE`，不要抛异常，也不要给 100% 覆盖。
2. live probe 建立新 `run_id` 与空时序，禁止加载“新港”样例画像和干预。
3. 先采集地形/外部连接/水电基线，再由现有 road/landuse/utilities 三局加 02 轨交局出分期卡；TIA 对 0 人口采用专门冷启动规则，不能机械套 10%–15%=0。
4. full 只有在覆盖完整、模式确认、T1 无红灯后才允许给 `build_allowed`。

### 场景 B：人类手搓曲线路/立交后的接力

1. 人工修改后创建新 revision，作废旧 audit、地图和空间注册项，按身份重新扫描，不增量猜测。
2. 端点接口只能声明拓扑与长度，曲线几何标 `ENDPOINTS_ONLY`；弦线不得用于证明噪声、穿区或视觉合规。
3. 由 carto-visual-inspector 复核人类提供的截图；复杂曲线/立交继续 `[人工接管]`，builder 只施工已验证的简单段。

### 场景 C：Steam 补丁导致 CS2MCP.dll 暂时失联

1. live probe 明确输出 `BRIDGE_OFFLINE`，冻结 builder、时序追加和旧 audit 复用。
2. 人类提供指定面板截图：选项/难度、城市概览、电力、水务、教育、预算、交通、道路、污染。
3. carto-visual-inspector 只做截图事实摘录与人工核对清单；所有无法从截图确认的值保持 `UNOBSERVABLE_MANUAL_CHECK`，不得制造替代 JSON 或绿灯。
4. 桥接恢复后重新建立 run_id 并全量采数，不能把离线期截图数据直接拼进实时趋势。

## 六、复审与放行要求

1. **P0 六项全部清零是硬前提；P1 十五项按“必须修补”完成后才可封板。**
2. 新增对抗回归：T1 不总绿、同名/异名/无 ID 存档切换、合成与真机混用、Main/Snapshot/Carto HTTP 绕过、未知补充字段、限量截断、垃圾冷却、无关干预冷却、白纸 0 人口、曲线 ENDPOINTS_ONLY、Codex 0.164.0 Skill 发现。
3. 权限验收必须在目标客户端分别证明：Main 无写、10 局无写、snapshot/carto 无游戏写、builder 仅一个实例可写、redteam 只能写指定报告。
4. 分册修复后执行完整单元测试和 `sync_agents.py --check`，并补充真正的三端生成物 diff；此前“15 tests OK”只代表旧记录，不能覆盖本次新发现的攻击面。
5. 最终由独立只读复核者重新检查稳定差异，随后才能把 `docs/manual/INDEX.md` 从 DRAFT 改为 AUDITED。本次未修改 INDEX。

## 审计执行偏差披露

早期一次 `run_audit.run` 复现误将现有 `logs/snapshot` 用作 `out_dir`，触发了 9 个派生 `audit_*.json` 的确定性重写；发现后立即停止该入口，后续总控复现均以 `_write_detail` 内存替身抑制落盘。未改业务代码、分册、配置、原始快照，也未写 `audit_summary.json`。该越界不影响上述静态证据，但属于本次审计执行偏差，特此记录，不能将其表述为“全程仅写了本报告”。

---

# 追加审计：2026-12-20 独立红队五维对抗审计（CS2 机制库存→15 分册/19 席 + 原文/OCR/HTML 图表 + 全本阅读/转换卡 + CS2 适配清洗）

- **模式声明：`UNOBSERVABLE_MANUAL_CHECK`（本席未连接实机、未调用任何 CS2 工具、无 Bash 未执行脚本/测试；仅关于离线静态证据的审计）。**
- 审计角色：`redteam-auditor`（独立只读；唯一写入 `logs/manual-audit-report.md`，未改 INDEX、手册、脚本、台账、配置或 git）。
- 审计日期：2026-12-20。
- **封板结论：不放行。P0 = 2，P1 = 4，P2 = 7。`docs/manual/INDEX.md:3` 必须继续保持 `DRAFT / PENDING_REAUDIT`，不得改为 `AUDITED`；既有历史 P0/P1 记录与结论保留在上文。**
- 执行证据边界：主控称“103 tests passed”属**待复核对象**，本席无 Bash 无法运行 unittest/`sync_agents.py --check`/`archive_ocr.py verify-all`，相关执行结论一律标 **UNVERIFIABLE**；以下仅为源码、清单、台账与文本的只读核对。
- 已核对一致项（摘要）：15 分册文件名/专职 Agent/`docs/agents/<agent>.md` frontmatter `book`/`REGISTRY.json` 与 `INDEX.md` 路由表一致（15 局 + 4 专员 = 19 席）；脚本常量与手册主要数值一致：`POLLUTION_BUFFER`（400/800/1000/300/100/500/300 m）、`NOISE_BUFFER`（50/30/20/50/300/30/100/150 m）、`SCHOOL_RADIUS`（fire/police/healthcare 1500、clinic 800、garbage 1200 m）、`RULES_M`（300/500/1000/800 m）、`tia_admission`（≤2 街坊、10%/15%、bootstrap 1200、v/c≤0.85）、`forecast_trends.py DEFAULT_TH/T1_REDLINE_METRICS/冷却域`（含垃圾 T1 与按干预域冷却）、`audit_road_hierarchy.py` 默认间距/开口/短段/句法 TopN、非可再生 `<25%/<10%`、高租金两套口径（≥40%/利润≤0/≥3 家/前 4 片 vs ≥35%/投诉≥5）、休闲 `>90%/<10%`、`crime_rate≥40`、光伏×0.75、下风向 1.25×、取水口 500 m、风向未知 1000 m 保守缓冲均可在当前脚本找到对应。HCM 7 完整本 gap、TD/T 1063 与 MH/T 5037、TB 10098、GA/T 527 缺口已诚实披露；Freight MFD 文件错配（实为 Fuad 2022 DQN 论文）已在 `papers/INDEX.md:6`、`papers/sources.json:244`、`manual/04:62,143,208`、`manual/03:209,213` 披露且未被当依据；`removed_summary_files` 列明 30 份摘要已删除。

## 一、P0：阻断封板

### P0-20261220-01　`READING_LEDGER.json` 4 条 `full_read.status=pending`，但 09/10/14 分册已引用对应标准并声称“台账/阅读证据已核对”

**位置**
- `docs/standards/READING_LEDGER.json:737,806`（`GBT51327-2018_城市综合防灾规划标准.html`、`GBT51346-2019_城市绿地规划标准.html`，`full_read.status="pending", percent=0`）；`:2405,2429`（`GBT51327-2018_..._住建部公开正文.pdf`、`GBT51346-2019_..._住建部公开正文.pdf`，同样 `pending`）。
- `docs/standards/reading-notes/09-13-disaster-green-html.md:7,30,142` 自述“台账 full_read 原为 pending，由主控回填”；该笔记日期 2026-12-20，晚于 `READING_LEDGER.json.generated_at=2026-12-19T14:53:31Z`。
- `docs/manual/09-ecology-and-resilience.md:39-40,102,193` 引用 GB/T 51327-2018（5.3.3/5.4.1/6.2.3）与 GB/T 51346-2019（4.3.1–4.3.4/5.1.8/5.2）条款及 12/30 m 数值；`:193` 称“全本阅读台账见 READING_LEDGER.json”。
- `docs/manual/10-aesthetics-policy-perf.md:48,195` 引用 GB/T 51346-2019 5.1.8/5.2.6；`:194` 仍称 TD/T 1065“待总控登记 READING_LEDGER.json”（实际 ledger 中 TD/T 1065 已 complete），陈旧指针并存。
- `docs/manual/14-aviation-and-maritime.md:66,248` 引用 GB/T 51327-2018 并列入“已核对的标准清单”。

**问题**
- 违反 `TAXONOMY_REVIEW.md` §3.2 与 `READING_LEDGER.json.rules.full_read_required`：“每份标准/论文必须完成全文/全章节阅读……覆盖 100% 后 `full_read.status=complete`；未完成不得改入手册”。当前 4 条主/对照 PDF 仍为 `pending/0%`，09/10/14 分册却已引用；轻量模型按 INDEX 指引回查台账会看到“pending”，与正文“已核对/台账已见”直接矛盾；且 `archive_extract.py --verify` 只查提取文件存在，不拦截 `full_read.pending`，因此门禁不会暴露该矛盾。
- 注意：阅读笔记已存在且声称通读，问题在正式台账/门禁未回填，不是内容空洞；但在回填并重验前不能宣称“全本阅读覆盖 100%”。

**建议修复**
1. 主控为 4 条 pending 记录回填 `full_read.status="complete"`，写明 note_files（如 `09-13-disaster-green-html.md`，正文 PDF 对照记录）、coverage_units/percent、verified_by/verified_at；或先移除 09/10/14 对 GB/T 51327/51346 的引用。
2. 升级 `scripts/archive_extract.py --verify`（或新增 check）：发现任一非 `gap` 条目 `full_read.status!="complete"` 时返回非零；并增加回归测试“手册引用的标准不得为 pending”。
3. 复核 `docs/standards/README.md:13` 与手册来源段的台账指针，回填后重跑 `python scripts/archive_extract.py --verify`、`python scripts/sync_agents.py --check` 与全量 unittest。

### P0-20261220-02　转换卡“先卡后册”强制门禁未执行：多册自述转换卡/台账待回填，`CS2_CONVERSION_MAP.md` 缺新引用来源条目

**位置**
- `docs/manual/06-economy-and-fiscal.md:201`：“论文 #27/#51/#56/#20 与 D-T #10/#35 的转换卡条目……由主控在 CS2_CONVERSION_MAP.md 补登后再过红队，以补齐‘先转换卡后改手册’的流程留痕。”
- `docs/manual/04-freight-and-ports.md:208,211`、`08-society-and-services.md:246`、`09-ecology-and-resilience.md:202`、`10-aesthetics-policy-perf.md:194,207`、`12-tourism-and-leisure.md:268`、`13-public-safety-and-emergency.md:217-218`（只列“已核对来源/待复核”，未证明对应转换卡已登记）。
- `docs/standards/CS2_CONVERSION_MAP.md`：§3.1–3.4 未覆盖现手册引用的多项来源（例如 GB/T 18971-2025、LB/T 034-2014、GB 51192-2016、GB 51143-2015、建标 152-2017/130-2010、MH/T 5002-2020、MH 5001-2021、HJ 87-2023、JTS 165-2025/166-2020/181-2016、GB 50139-2014、TB 10099-2017、CJJ/T 114-2007，以及 #27/#29/#51/#56/#57 等具体论文没有逐条转换卡行）；`CS2_CONVERSION_MAP.md:71` 对通风廊道只写“概念/人工核验”，未登记 100 m 项目口径。
- 规则依据：`AGENTS.md` §7“标准/论文入册前必须先按 COLLATION_RULES.md 完成原文→CS2 机制/字段→游戏内阈值或概念的转换卡，登记到 CS2_CONVERSION_MAP.md”；`CS2_CONVERSION_MAP.md:87-88`“新增标准/论文入册前……先……追加转换结果到本文件对应表，最后才可改 docs/manual/”。

**问题**
- 多册在转换卡尚未追加前已完成正文改写，属于流程门禁缺口；当前 `CS2_CONVERSION_MAP.md` 不是可逐条回溯“来源→条款/DOI→CS2 字段→游戏内阈值/概念→定性”的完整转换台账，轻量模型无法从手册条目反查转换卡编号，也无法区分“已登记标准概念”与“项目自拟口径”。

**建议修复**
1. 在 `CS2_CONVERSION_MAP.md` 逐条补登本轮所有新增标准/论文/项目口径（来源条款/表号/DOI、映射字段/工具、换算与阈值或 `excluded_non_cs2`/参考概念、定性标签）；未登记前从对应手册删除相关条目或标“未验收”。
2. 增加一致性脚本/测试：抽取手册来源标签中的标准号/DOI，核对转换卡与 `READING_LEDGER.json` 至少存在一条登记（gap 除外）；不通过即阻断 `AUDITED`。

## 二、P1：必须修补

### P1-20261220-01　100 m 通风廊道被标成 `[工具/T4]` 项目脚本口径，但脚本无该常量，且 09 与 10/05/12 格数换算冲突（12.5 vs 13 格）

**位置**
- `docs/manual/09-ecology-and-resilience.md:45,100,177`（“≥100 m（12.5 格）宽连续开敞绿廊（工具/T4 项目口径，非国标）”，并用于冷启动生态骨架）；`:5` 声明“距离一律 m÷8=格（不取整）”。
- `docs/manual/10-aesthetics-policy-perf.md:53`（“具体 `≥100 m（13 格）` 项目工具 T4 口径……归 09 分册”）；`:208` 仍列“待红队裁定 100 m（13 格）与论文 30/50 m……50 m→6.25 格取整 7 格差异”。
- `docs/manual/05-zoning-and-housing.md:60,147`（地价防火墙“约 ≥100 m（13 格）……非国标非脚本硬常量”）；`12-tourism-and-leisure.md:80,138,209`（“≥100 m≈12.5–13 格”）。
- `scripts/` 全部脚本 grep 无“通风/ventilat/廊道”常量或校验；`CS2_CONVERSION_MAP.md:71` 仅写“通风廊道……概念/人工核验”；`docs/papers/reading-notes/07-ecology-climate-energy.md:46-47,307,315,332` 也仅称“现行手册口径/待主控裁定/未授权修改脚本”。

**问题**
- 把没有脚本常量/输出码的 100 m 口径标成 `[工具/T4]`，会被轻量模型误当作脚本可验证阈值；且 09（12.5 格）与 10（13 格）、05（13 格）、12（12.5–13 格）不一致，与本轮“m÷8 精确换算”的清洗目标冲突；论文 30/50 m 下限与现行 100 m 的关系仍标“待裁定”，却已写入冷启动骨架红线。

**建议修复**
- 二选一并统一全册：(a) 在脚本/转换卡正式登记为项目 T4（如 `find_buildable_zone.py` 保留走廊或审计常量），同步 09/10/05/12 为精确 12.5 格；或 (b) 降级为“项目参考概念/T0 审图”，删除 `[工具/T4]` 字样与跨册数值阈值，只保留“预留连续开敞绿廊、禁高层堵口”。
- 在 `CS2_CONVERSION_MAP.md` 登记通风廊道转换卡并回写 09/10 的“待裁定”项；增加跨册单位串检索测试（`100 m` 对应格数不得出现 12.5 与 13 并存）。

### P1-20261220-02　OCR 数值仍进入正文：手册 12 引用 LB/T 034 附录B 80% 却自称“视觉复核前不引用任何精确数字”；37 份 OCR 全部 `spot_check_verified=false`，手册 02 仍列 GB 50157 OCR 数值

**位置**
- `docs/standards/READING_LEDGER.json:1812-1840`：LB/T 034-2014 `extraction.method=archive_ocr_pdf/status=extracted_ocr`（`full_read=complete`）；`docs/standards/sources.json:1340` 附近 `spot_check_verified=false`；OCR 原文 `_extracted/LBT034-2014_景区最大承载量核定导则.txt:235` 才出现 80%，属机器 OCR 文本而非视觉复核。
- `docs/manual/12-tourism-and-leisure.md:15,74,85,134`：“LB/T 034 附录 B 的 80% 资料性建议”作为早干预理念；但 `:89` 又声明“LB/T 034-2014、CJJ/T 85-2017、GB 55014-2021 为 OCR 提取；任何精确数字/表号在视觉复核前不引用”。
- `docs/manual/02-rail-and-transit.md:77,79,113,125,172`：引用 GB 50157-2013 OCR 数值（站距 1/2 km、线路 15–35 km、100 m 出入口、风亭/冷却塔 30/20/10 m、地上线退让 60/50/40/30 m），虽标“OCR 待视觉复核”，但仍以数值写入正文；`READING_LEDGER.json` GB 50157 为 `extracted_ocr`，`sources.json:319` `spot_check_verified=false`。
- `docs/standards/sources.json`：全文检索无任何 `"spot_check_verified": true`（所有已 OCR 条目均为 false）；`scripts/archive_ocr.py:718-838` 只维护 `auto_verified`，未完成 `COLLATION_RULES.md` §5.3 人工/视觉抽查闭环；`:1004-1037` `verify-all` 仅校验源 HTML 哈希/图片存在/哈希，`visual_reviewed` 为 0 也返回 0。
- HTML 资产复核覆盖：5 份 HTML 共 231 张图，仅 15 张 `visual_reviewed/verified_transcription`（GB51143 3/40、GBT51263 0/52、GBT51327 5/25、GBT51346 4/23、GBT51402 3/91；`README.md:123-129`）。手册未引用未复核图片表值（符合），但上述 PDF OCR 文本数值引用不在该保护内。

**问题**
- 违反 `COLLATION_RULES.md` §5.4“手册中任何来自 OCR 的标准号、阈值、公式或表格数值……必须与高分辨率页面或视觉复核结果一致；OCR 低置信处不得猜测”与 §5.3“全部通过才可把 `spot_check_verified` 设为 true”；手册 12 的“80%”与其自身 §OCR 限制直接自相矛盾；手册 02 的 GB 50157 数字虽标“待复核”，仍会先被轻量模型读取为参考阈值；`verify-all` 绿灯无法区分“资产存在”与“关键图表已复核”。

**建议修复**
1. 对已引用 OCR 数值的文档（至少 LB/T 034、GB 50157，以及引用条款/表号的 GB/T 51327/51346、CJJ/T 85、GB 55014 等）完成页面级视觉抽查并写入 `sources.json` 的 `ocr.spot_checks` 与 `spot_check_verified=true`；未完成前删除 12 的 80% 与 02 的 GB 50157 数字（改定性“按原文…（待核）”或注明具体页码/表号待核）。
2. `archive_ocr.py verify-all` 增加“引用状态”校验或至少非零提示：关键 HTML 图 `visual_reviewed=false` 不得被宣称已视觉复核；`archive_extract.py` 输出/校验引用名单与 OCR 复核状态。
3. 统一 `archive_extract.py` HTML 提取策略：`extract_html:119` 当前用 `a.get("verified_transcription") or a.get("ocr_text")` 把未复核 OCR 初稿并入导出全文，应只并入 `verified_transcription`，未复核 `ocr_text` 放入显式 `[UNVERIFIED_OCR]` 段或单独文件，防止后续“全本通读”笔记误把初稿当已复核原文。

### P1-20261220-03　跨分册口径冲突：手册 13 把“服务预算 50%→约 25% / 150%→约 125% 效率”写成现行机制，手册 06 同组数字列为旧 Wiki/版本敏感数值禁止写死

**位置**
- `docs/manual/13-public-safety-and-emergency.md:30`：“服务预算可在 50%–150% 调整；50% 时效率约 25%，150% 时效率约 125%……服务预算约在里程碑 3 解锁。[机制: cities2-kb:Services]”
- `docs/manual/06-economy-and-fiscal.md:130`：“旧 Wiki/版本敏感数值……服务预算 50%→25%/150%→125% 效率映射……仅作旧快照/版本敏感说明，不写死为规则；以当前面板……为准”；`:26` 只写可调 50%–150% 影响效率/车辆/容量。

**问题**
- 同一组精确效率百分比在两册定性相反：06 将其排除为版本敏感旧快照，13 作为当前机制数值；虽 13 用“约”，仍会误导轻量模型把旧 Wiki 映射当作可计算规则，属于跨册冲突与版本敏感数值处理不一致。

**建议修复**
- 以最新 `cities2-kb`/游戏面板为准统一：若不能实测确认，13:30 删除 25%/125% 与里程碑精确值，只保留“可调 50%–150%、低预算降低效率/容量与覆盖（方向性，以面板为准）”并标版本敏感；在 13 与 06 互加“口径以 06 §1/§2 及实机面板为准”的交叉声明，并加文本回归测试禁止该百分比映射出现在手册硬规则中。

### P1-20261220-04　档案/台账校验脚本存在门禁漏洞：`archive_extract.py` 把未复核 OCR 并入 HTML 导出全文，`--verify` 不拦截 pending/未复核；`archive_ocr.py verify-all` 不要求关键图表视觉复核

**位置**
- `scripts/archive_extract.py:119-123`：`verified_transcription or ocr_text` 无条件并入 HTML 派生全文，并加 `visual_reviewed=False/True` 行；`:207-219` `--verify` 只检查输出路径存在与 `needs_ocr/error/missing_file`，对 `full_read.status="pending"`（当前 4 条）与 gap/关键图表未复核均返回 0。
- `scripts/archive_ocr.py:1004-1037`：`verify_html_assets` 统计 `visual_reviewed` 但不判定；`verify-all` 只要文件/hash/count 一致即 0。
- `scripts/archive_extract.py:190` HTML 提取 `units` 按原始 `<h[1-4]` 计数，无法发现 HTML 源内嵌表格图片 OCR 未复核但 heading 齐全的假“100%”状态。

**问题**
- “全本阅读/验证通过”的脚本证据可被误导为已覆盖视觉复核；若后续子 Agent 直接读 `_extracted/*.txt`，未复核 `ocr_text` 与已复核原文混在同一正文，违背 `COLLATION_RULES.md` §5–§6 的“OCR 初稿不得直接代替复核稿”；`archive_extract --verify` 无法阻止 P0-01 的 pending 状态进入封板。

**建议修复**
- `extract_html` 分离 `verified_transcription` 与 `ocr_text`（未复核段显式加 `[UNVERIFIED_OCR_DO_NOT_CITE]` 或默认不并入正文）；
- `archive_extract.py --verify` 增加：非 gap 条目 `full_read.status=="complete"`、`extraction.status` 合法、被手册引用来源存在转换卡登记；失败返回非零；
- `archive_ocr.py verify-all` 输出每个 HTML 的 `visual_reviewed/required_key_tables` 缺口并（在严格模式）返回非零；补充对应 unittest 与 `README` 命令说明。

## 三、P2：优化建议与口径修正

### P2-20261220-01　能力边界描述漂移：05/08/12 仍把“逐户/户数/岗位”全列为盲区，未写 `cs2_inspect` 可读部分租户/员工计数

- **位置**：`docs/manual/05-zoning-and-housing.md:51,70,120`、`08-society-and-services.md:158,171`、`12-tourism-and-leisure.md:54,174`；对照 `docs/capability-truth-matrix.md:18,47,169` 与 `scripts/source_contract.py:233-234`：`cs2_inspect` 可给 `renterCount/renters[{prefab,citizens,employees}]/employees`（部分租户摘要），仅入住容量/入住率/总户数/总岗位仍盲。
- **问题**：保守不等于准确；轻量模型会错过可用的部分 inspect 证据，且与真值矩阵/源码说明不一致。
- **建议修复**：三册统一改为“列表/快照无入住容量/入住率/总户数/总岗位；逐实体 `cs2_inspect` 仅可得部分租户/市民/员工计数（需同 revision 实体索引与人工核验），仍不得推断全城入住率或作为绿灯”。

### P2-20261220-02　无出处的历史项目参考数值仍散布在正文：08/12 的户外 85%/室内空置 70%，10 的 50–100 m 滨水带/400–800 m 移高/每级高差≤50%/≥3 条视廊/≥80 m

- **位置**：`docs/manual/08-society-and-services.md:144,172,222`、`12-tourism-and-leisure.md:44,135,149,211,265`（“旧稿规划口径”户外 85%/室内空置 >70%）；`10-aesthetics-policy-perf.md:47,52,137,167`（“历史沿用”滨水形态参考包、视廊数量/宽度）；`05-zoning-and-housing.md:60,147`、`12:80,138,209`（≥100 m 地价防火墙为“既有项目规划参考”）。
- **问题**：均已标非国标/非脚本，但缺转换卡编号、原文/案例出处或公式，属于“未验证项目口径”，跨册反复引用后被当作背景阈值；尤其 85%/70% 连旧稿出处都未给出，容易在轻量模型上下文中漂白成默认规则。
- **建议修复**：能补出处的登记 `CS2_CONVERSION_MAP.md` 的“项目参考/概念”并注明非脚本；无出处的删除数值或改为定性审查项（如“高峰前早干预/预留滨水开放带”），不在手册正文保留数字。

### P2-20261220-03　README/CONTRACT 与手册的来源指针/计数陈旧不一致

- **位置**：`docs/standards/README.md:9` 称“主清单 84 项：完整原文 73 + 既有完整 4；明确缺口/可选/废止 6 项”，但 `docs/standards/sources.json` 含 7 个非完整状态（HCM7/TD/T 1063/MH/T 5037/TB 10098/GA/T 527 5 个 `gap` + `gap_optional` GB 5768.2-2022 + `excluded_superseded` GB 5768.3-2009），73+4+7=84，缺口小节表也只列 6 行未含废止项。
- `docs/agents/CONTRACT.md:2` 仍写“比对 14 个 Agent 正文”，同文件 `:3` 已写 19 席；实际 `sync_agents.py` 校验 19 个。
- `docs/manual/10-aesthetics-policy-perf.md:194` 称 TD/T 1065“待总控登记 READING_LEDGER.json”，而 `READING_LEDGER.json` 中 TD/T 1065 已 `complete`；`:195` 将 GB/T 51346 阅读证据指向 `reading-notes/05/07`，实际 HTML 笔记为 `docs/standards/reading-notes/09-13-disaster-green-html.md`。
- **建议修复**：同步修正计数/表项、14→19、手册陈旧指针；将这些索引一致性检查（README 计数 = sources.json 状态统计、CONTRACT 席位数、手册来源路径存在）加入测试。

### P2-20261220-04　`sync_agents.py --check` 未校验 `book` 绑定与手册文件存在性；当前 15 册映射一致但无机器门禁

- **位置**：`scripts/sync_agents.py:353-367` 只把 `a.get("book","none")` 抄入 REGISTRY；`build()` 的校验段（`:585-810`）校验工具/权限/锁/桥接标记，未校验每个 planner 的 `book` 是否等于 INDEX 路由表、文件是否存在；`test_offline_assembly.py:69-86` 也只查权限/Skills。
- **问题**：本轮静态核对 15 个 `docs/agents/*.md` `book`、`REGISTRY.json` `book` 与 `INDEX.md` 路由表全部一致，但未来改名/搬册不会被 `--check` 拦截。
- **建议修复**：在 `sync_agents.py` 增加硬校验：planner `book` 文件名必须存在于 `docs/manual/`、与 INDEX 路由表映射一致、且每个 book 只绑定 1 个 planner；加入测试。

### P2-20261220-05　15 分册 122 行低于 200–500 行建议软区间；测试只以 120 行为地板且仅告警

- **位置**：`docs/manual/15-traffic-control-and-lanes.md` 共 122 行（`docs/manual/15...:1-122`），内容结构完整但明显薄于其余分册；`scripts/tests/test_redteam_regressions.py:1108-1122` 与 `test_offline_assembly.py:88-102` 仅在 `<120` 失败、区间外 `warnings.warn`。
- **问题**：符合 INDEX“行限为软区间、不得为凑行截断”的政策，不构成阻断；但 15 册承担 01/15 拆分后的信号/车道/运营/事故养护/寻路大量边界，篇幅接近地板，轻量模型执行时可能缺细节；同时软告警在非 warning-as-error 下容易被忽略。
- **建议修复**：不为凑行截断，补充 15 册的 15↔01/02/03/04/13 接口案例、更多未确认项判定示例与冷启动交通组织清单到建议区间；测试保留软告警但可在 CI 输出显式 advisory 列表。

### P2-20261220-06　根目录残留 8 个同步备份 `opencode.jsonc.bak-sync-*`，与根目录卫生约束不符

- **位置**：仓库根 `<REPO_ROOT>\opencode.jsonc.bak-sync-20261219-*`（8 个）；`AGENTS.md` §7“根目录只保留 `AGENTS.md` 与必要隐藏配置目录”；`README.md:113` 将同步备份列为本地忽略项。
- **问题**：虽大概率被 `.gitignore` 排除，不污染版本库，但根目录与规则不一致、容易误读旧权限配置（其中可能含旧桥接/CS2 权限规则）。
- **建议修复**：将 `_backup` 输出移至 `logs/backups/` 或 `.sync-backups/`（并在 `.gitignore` 覆盖），清理根目录现存备份；同步更新 `sync_agents._backup` 路径与测试。

### P2-20261220-07　测试与执行证据缺口：103 tests passed 本席 UNVERIFIABLE；现有测试未覆盖本轮 P0/P1 门禁与跨册一致性

- **位置**：`scripts/tests/test_redteam_regressions.py`、`test_offline_assembly.py`、`test_runtime.py`、`test_toolbox.py`、`test_privacy_guard.py`：从源码可见覆盖上轮 P0×6 回归、权限 hook、manual 行数/重复/截断等；但无测试读取 `READING_LEDGER.json` 的 `full_read.pending`、无测试核对 `CS2_CONVERSION_MAP.md` 对引用来源的覆盖、无测试校验 `book` 与 INDEX 映射、无测试覆盖 `archive_ocr.py/archive_extract.py` 的 verify 门禁、无跨册数值/单位冲突（100 m=12.5 vs 13 格）或“OCR 数值引用必须已 spot_check/visual_reviewed”检查。
- **问题**：主控报告“103 tests passed”本次无法由本席复跑，执行结论标 **UNVERIFIABLE**；即使通过，也不能证明本轮 P0-01/02 与 P1-01/02/03/04 已解决（tests 不会失败于这些项）；`test_p1_manuals...` 的软地板与 `warnings.warn` 也不覆盖矛盾。
- **建议修复**：把上述门禁写入 `test_redteam_regressions.py`/新增 `test_docs_parity.py`；CI 运行 `python scripts/archive_extract.py --verify`、`python scripts/archive_ocr.py verify-all`、`python scripts/sync_agents.py --check` 与全量 unittest，并在报告中附真实退出码/失败用例数；需由主控/独立仅读复核在真实命令执行后补证。

## 四、五维结论与放行裁定

1. **① 溯源防幻觉：不通过（P0×2 + P1-02/P2-02）**。缺口（HCM 7、TD/T 1063、MH/T 5037、TB 10098、GA/T 527）与 Freight MFD 文件错配、30 份摘要删除记录均已披露；但 4 条 full_read 仍 pending、转换卡未先行登记、LB/T 034 80% 与 GB 50157 OCR 数值在视觉抽查完成前进入正文且 0/37 OCR 文档 `spot_check_verified=true`。
2. **② 引擎/MCP 能力边界：基本通过（P1-03/P2-01 需修）**。正文未把 dB(A)、管径/埋深/水压/配筋/压实度、相位/配时/绿波/LPI/公交信号优先、逐路段 km/h、消防车道/避难工程参数写成 CS2 硬规则（均在 `excluded_non_cs2` 或概念层）；信号控制模式、道路速度档、`Roadside Parking Fee`/`Parking Fee`、`Heavy Traffic Ban`（高速豁免/配送豁免未确认）、`Combustion Engine Ban`、DLC/Mod/版本敏感项及 `ENDPOINTS_ONLY` 边界与 `cs2-traffic-mechanics.md`/脚本口径基本一致；遗留 13 册旧 Wiki 效率映射冲突与 05/08/12 对 `cs2_inspect` 部分租户/员工能力漏述。
3. **③ 跨分册冲突压力测试：基本通过（P1-01/P1-03/P2-02）**。15 册主责边界与 19 席映射一致；01/15、04/14、09/13、05/06/10、11/12 的主责划分在正文与 INDEX 中清楚；TIA、`POLLUTION_BUFFER`/`NOISE_BUFFER`/`RULES_M`/`SCHOOL_RADIUS` 与各册引用一致；但 100 m→格数（12.5 vs 13）、服务预算效率（13 vs 06）、无出处旧口径（85%/70%、50–100 m 等）构成可复现跨册冲突。
4. **④ Doc-Code Parity：不通过（P0-01/P0-02/P1-01/P1-04/P2-03/P2-04）**。主要脚本常量与手册已核数值一致；但 100 m 通风廊道无脚本常量却标 T4、台账 pending、转换卡缺失、档案校验脚本存在未复核 OCR 混入与 pending 不拦截、README/CONTRACT 计数与指针陈旧、`book` 未纳入 `sync_agents --check`。
5. **⑤ 轻量模型可执行性：有条件通过（P2-05/P2-07/P1-03）**。15 册均保留 ≤20 行提案卡字段（`builder-ops` 回执 ≤15 行）、T0/T1 审批与 `UNOBSERVABLE_MANUAL_CHECK` 盲区纪律、跨局联动表与 0–5000 人冷启动段；但 15 册 122 行偏薄（低于建议区间，无截断）、正文仍有 pending/矛盾/无出处数值，轻量模型按“先查 INDEX→读单册→必要时查台账”路径会遇到自相矛盾证据；在 P0/P1 清零前不得作为正式施工放行依据。

**裁定：`docs/manual/INDEX.md` 保持 `DRAFT / PENDING_REAUDIT`（本次审计未修改 INDEX）；P0×2 与 P1×4 清零、补登台账/转换卡、视觉复核/撤回未核 OCR 数值、统一冲突口径，并在真实环境重跑 `python scripts/archive_extract.py --verify`、`python scripts/archive_ocr.py verify-all`、`python scripts/sync_agents.py --check` 与全量 unittest（附退出码与本报告独立复核）后，才可由主控改 `AUDITED`。**

---

# 2026-12-20 复查（独立只读，针对 P0/P1/P2 修复）

- **模式声明：`UNOBSERVABLE_MANUAL_CHECK`（本席未连接实机、未调用 CS2 工具、无 Bash；下列命令执行结果均 UNVERIFIABLE，仅核读源码/产物/文本）。**
- 角色：`redteam-auditor`（独立只读；仅追加本报告，未改 INDEX、手册、脚本、配置、台账或 git）。
- **复查结论：P0 = 0，P1 = 0，残余 P2 = 4；`docs/manual/INDEX.md:3` 保持 `DRAFT / PENDING_REAUDIT`（本席未改状态；主控可按流程决定是否另行收口，但建议先清理下列 P2）。**
- 执行证据边界：主控回报 `sync_agents.py/--check`、`archive_extract.py --verify`（152/bad 0）、`archive_ocr.py verify-all`、`fetch_standards.py verify`、全量 unittest（106 OK）均为 rc0，属**待复核对象**；本席无 Bash 无法复跑，一律标 **UNVERIFIABLE**。

## 1. 上轮 P0/P1 修复核验（静态通过）

1. **P0-01（台账 pending）→ 已关闭**：`READING_LEDGER.json` 全文检索无 `"status": "pending"`，非缺口条目均 `full_read.status=complete`、`percent=100`、`note_files` 非空且指向现有阅读笔记（含 GBT51327/51346 HTML 与两住建部正文 PDF 均改为 complete，note_files=`09-13-disaster-green-html.md`；`verified_at`/`generated_at` 与本地 UTC 日期一致）；`archive_extract.py:214-245` 新增 pending/缺 note/缺 extraction/conversion map 标记的非零门禁，`--verify` 不再放行 pending。
2. **P0-02（转换卡先于手册）→ 已关闭**：`CS2_CONVERSION_MAP.md` 新增 §6（§6.1 官方标准逐组、§6.2 论文分组、§6.3 项目参考/T0 与版本敏感口径），覆盖上轮列出的 GB/T 18971、LB/T 034、GB 51192/55014、CJJ/T 85、HJ 131、工业用地指标、GB 51143、建标 152/130、MH/T 5002/MH 5001/HJ 87、JTS 165/166/181、GB 50139、TB 10099、CJJ/T 114/15/136、GB/T 21334、GB 51157、CJJ 27、GB 14886、GB 5768.3/5/7/8、MUTCD、FHWA 信号导则、NCHRP 672、GB/T 51327/51346、论文 #27/#51/#56/#20/#08/#29/#57/#44/#49/#54/#59/#55/#10/#35/#32 等；新增 `scripts/tests/test_docs_parity.py`（ledger 无 pending、转换卡标记、book+INDEX 绑定）。
3. **P1-01（100 m 通风廊道假 T4/单位冲突）→ 已关闭**：09:45/100/177、10:53/199/208、05:60/147、12:80/138/209 全部统一为 **100 m = 12.5 格**，删除 `[工具/T4]`/“项目工具 T4”，改“项目参考概念/T0 人工审图（非国标、非脚本常量）”；`CS2_CONVERSION_MAP.md:139` 明确“不得写成 13 格或 T4 脚本红线”；上轮 12.5 vs 13 格冲突已无残留（定向检索手册无 `100 m（13 格）`/`12.5–13 格`）。
4. **P1-02（OCR 数值进入正文/门禁漏洞）→ 已关闭**：12:15/74/85/134/135 删除 LB/T 034 附录 B 80% 与旧 85%/70% 精确数（改“具体数值视觉复核前不引用”，只保留 T4 >90%/<10% 代理）；02:77/79/93/113/125/172/238/243 删除 GB 50157 OCR 的 1/2 km、15–35 km、100 m、风亭/冷却塔 30/20/10 m、地上线 60/50/40/30 m 等数值，仅留概念并注明待原图复核；`archive_extract.py:114-131` 把 `verified_transcription` 与 `[UNVERIFIED_OCR_DO_NOT_CITE]` 分离；`archive_ocr.py:1024-1045` 对 0 张视觉复核的 HTML 判失败并打印 unreviewed 警告；`_ocr/spot_check_report.json` 存在（13 指定页 +1 补充页：true 3/partial 9/false 2），`sources.json` 写入 `spot_check_report` 指针与说明，全部 `spot_check_verified=false`（因报告为 partial/false，符合“不得把未复核当已验证”）；GBT51263 manifest 已含 img 视觉复核 `visual_reviewed=true` + `verified_transcription`（工程几何，excluded_non_cs2）。
5. **P1-03（13 vs 06 服务预算效率映射）→ 已关闭**：13:30 已删 25%/125% 与里程碑 3 精确映射，改为“50%–150% 方向性、版本敏感、以当前面板与 06 §1/§2 为准”。
6. **P1-04（档案校验脚本漏洞）→ 已关闭**：`archive_extract.py` HTML 导出未复核 OCR 隔离、`--verify` 增加 full_read complete/note_files/extraction/conversion 标记校验；`archive_ocr.py verify-all` 补 0 视觉复核失败逻辑；`archive_extract.py` 与 `archive_ocr.py` 源码核对通过（执行结果 UNVERIFIABLE）。
7. **P2 修复核验**：05:232、08:248、12:273 均补 `cs2_inspect` 部分 renter/employee 读取边界（保留容量/入住率/总户数/总岗位盲区）；`CONTRACT.md:2` 改 19 个 Agent；`README.md:9` 缺口计数改 5 gap +1 optional +1 superseded = 84；`manual/10:194-195` 指针修正为 ledger complete 与 `09-13-disaster-green-html.md`；`sync_agents.py:716-733` 新增 planner book 存在/唯一校验，`test_docs_parity.py` 增 INDEX 绑定；`sync_agents._backup` 改 `logs/backups/`，根目录已无 `opencode.jsonc.bak-sync-*`；15 册已扩充（由 122→143 行，增加跨册接口/误判纠正/未确认项）；主控 8+ 备份清理与 root 无残留已核实。

## 2. 残余 P2（不阻断 P0/P1 清零，但建议收口前清理）

### P2-20261220-R1　多册仍残留陈旧“待回填/未回填/pending”表述与 04 一处编辑残句
- **位置**：`docs/manual/04-freight-and-ports.md:208` 句尾残留“规则。md` 补读后再评估。”（替换残句）；`01-highway-and-grid.md:3,227`（“全本台账/转换卡回填”“主控回填 READING_LEDGER”）；`03-active-and-parking.md:213`（“转换卡条目由主控回填”）；`04:3`（“台账回填、转换卡追补……完成前”）；`08-society-and-services.md:246④`（“转换卡/阅读台账回填与审核……由主控收口”）；`09-ecology-and-resilience.md:202④⑤`（“待主控裁定并登记转换卡”“下次台账刷新时复核”，与 §6.3 已登记矛盾）；`11-industry-and-resources.md:3,208`（“full_read 回填与转换卡追加由主控补做”）；`12-tourism-and-leisure.md:3`（“READING_LEDGER/转换卡尚未回填”）与 `:89`（`[工具: READING_LEDGER; 待办]`）；`14-aviation-and-maritime.md:3,251-254,257`（台账回填/待独立复核/范围声明“本任务仅改本文件”）；`INDEX.md:68`（“待完成回填后才可进入手册精炼”）。
- **问题**：实质台账/转换卡已完成，但这些可见状态/来源段仍让轻量模型误以为 pending 或“未完成”；`test_docs_parity.py:47` 的 stale 正则只覆盖少量固定短语，未能捕获上述残句，故测试通过不能证明文案清零。
- **建议修复**：清理以上残句/旧状态模板（04:208 删除残尾；状态统一“台账/转换卡已登记，待独立复核/主控收口”），扩大 `test_docs_parity.py` stale 检查（如“待主控回填/待主控补登/尚未回填/待完成回填/下次台账刷新/待主控裁定并登记/由主控回填/回填与”等），删除 04 残句后重跑 unittest。

### P2-20261220-R2　`README.md` HTML 复核表仍写 GBT51263 为 0 张，与 manifest 已复核 1 张不一致
- **位置**：`docs/standards/README.md:127` “GBT51263-2017……0 张已完成 verified_transcription”；`docs/standards/_html_assets/GBT51263-2017_轻轨交通设计标准/assets_manifest.json:449-450` 已 `visual_reviewed=true` 且有 `verified_transcription`（最小曲线半径表，注明工程几何不入手册）；`archive_ocr.py verify-all` 现要求每份 HTML 至少 1 张视觉复核才能通过。
- **问题**：README 统计与 manifest/主控摘要不一致；读者会误以为 GBT51263 未复核而 verify-all 却依赖该 1 张通过。
- **建议修复**：README 表更新为 “1 张已完成 verified_transcription（工程几何，excluded_non_cs2；其余 51 张未复核）”；主控回报的“visual_reviewed 1-5/每个”与文档对齐。

### P2-20261220-R3　08 册正文仍保留旧稿 85%/70% 数值，与“仅排除清单/已删除”声明不一致
- **位置**：`docs/manual/08-society-and-services.md:144` 仍写“旧稿户外休闲 85% 饱和补室内、室内空置 >70% 查公交/天气/票价仅作规划参考口径，非脚本阈值”；`:172` 排除清单亦提 85%/70%；对照 `12-tourism-and-leisure.md:135,211` 称旧 85%/70% 不再写入/已删除。
- **问题**：虽已标“非脚本/参考口径”，仍把无出处的旧稿百分比留在 08 正文主段，与主控“08/12 旧 85%/70% 删除/仅排除清单”及 12 册口径不一致；未登记 §6.3（§6.3 只写 12/08 T4 >90%/<10% 与旧稿 85%/70% 不再写入手册，见 `CS2_CONVERSION_MAP.md:142`）。
- **建议修复**：删除 08:144 的 85%/70% 数值（只留“有数据时按工具 T4 >90%/<10%；无数据人工核验”），排除清单保留“旧稿 85%/70% 不使用”一句即可；同步删 12:15 仍出现的“100% 停止售票”精确百分比表述（LB/T 034 OCR 原文为“达到最大承载量时”，非“100%”数字，可改“满载停止售票（CS2 不模拟票务系统）”）。

### P2-20261220-R4　15 册实际 143 行（非主控摘要所称 165+ 行），仍低于 200–500 行建议软区间
- **位置**：`docs/manual/15-traffic-control-and-lanes.md` 实测 143 行（`read` 末行计数；新增 §6.2 跨册接口 8 场景与 §6.3 误判纠正 5 条后由 122→143）；`test_docs_parity.py:55` 与既有测试仍只要求 ≥120 行；INDEX 行限为软建议。
- **问题**：不构成截断/阻断（内容完整、无重复、无截断阈值），但主控回报“165+ 行”不实；15 册承担 01/15 拆分后的运营/信号/车道/事故/养护边界，篇幅仍偏薄，建议区间外。
- **建议修复**：校正回报数字；如需达到建议区间，优先补充“路口控制模式决策树/单行配对/环岛试运行/事故养护/慢行与应急通道案例”而非凑行；或在报告接受 advisory。

## 3. 复查裁定

- 上轮 **P0×2、P1×4 已全部静态关闭（P0=0，P1=0）**；与主控 106 tests/verify rc0 相关的执行结论仍属 **UNVERIFIABLE**（本席无 Bash，未复跑）。
- **残余 P2=4**（R1 陈旧表述/04 残句、R2 README GBT51263 计数、R3 08 85%/70% 正文残留、R4 15 册 143 行与回报不符），均不改变实质规则阈值；建议清理后由主控收口。
- **`docs/manual/INDEX.md` 保持 `DRAFT / PENDING_REAUDIT`（本席未改；亦不要求主控现在改状态）。**

---

# 2026-12-20 复查确认（残余 P2 清理后，独立只读）

- **模式声明：`UNOBSERVABLE_MANUAL_CHECK`（未连接实机、未调用 CS2；无 Bash，命令执行结论均 UNVERIFIABLE，仅核读产物/源码）。**
- **结论：P0 = 0，P1 = 0；残余非阻断 P2 = 2（文案残留与 15 册软区间 advisory，均不阻断）。`docs/manual/INDEX.md:3` 保持 `DRAFT / PENDING_REAUDIT`（本席未改）。**
- R1 已核实：`04:208` 残句已清理，句尾完整；`01:3/227`、`04:3`、`08:246`、`09:202④`、`11:3/208`、`12:3/15/89`、`14:3/251-257`、`INDEX:68` 的旧 pending/回填/“100% 停止售票”表述已改为台账/转换卡已登记与“达到最大承载量时”概念；`test_docs_parity.py` 静态检查存在（执行结果 UNVERIFIABLE）。
- R2 已核实：`docs/standards/README.md:127` GBT51263 改为 **1 张** 已完成 `verified_transcription`，与 `assets_manifest.json`（`visual_reviewed=true`、工程几何 excluded）一致。
- R3 已核实：`08:144/172` 已删除旧稿 85%/70% 数值；`12:15` 已改“达到最大承载量时的票务/入口调控属概念”；全手册定向检索无旧“需求回填”残留（仅 `15:42` “全本阅读笔记已回填”为完成态）。
- R4 已核实：`15-traffic-control-and-lanes.md` 143 行（高于 120 地板、低于 200 软建议；按软区间政策仅作 advisory，无截断/重复）。
- 残余 P2（非阻断）：① `13-public-safety-and-emergency.md:218` 仍保留“⑤待主控运行……后交独立 redteam-auditor……本子会话只改本分册”的旧流程句；`09-ecology-and-resilience.md:202⑤` 仍有“下次台账刷新时复核”旧措辞（均可清为“已登记/待独立复核”）；② `15` 册 143 行低于 200 行建议软区间（接受 advisory 或后续增补，不阻断）。
- 执行证据：主控回报 `sync_agents --check` rc0、`archive_extract.py --verify` 152/bad0、`archive_ocr.py verify-all` 37/37+5/5 rc0、`fetch_standards.py verify` 80/80 rc0、unittest 106 OK 均标 **UNVERIFIABLE**（本席无 Bash 未复跑）；`privacy guard` 仅报告 audit report 一处本机路径、提交前 hook 脱敏已知，不构成权限/发布门禁缺陷。
- **最终复查：无阻断项，`INDEX.md` 维持 `DRAFT / PENDING_REAUDIT`；是否改 `AUDITED` 由主控按流程决定，本席未改状态。**

---

# 2026-12-20 人类批准封板与主控收口记录（主控追加，非独立审计结论）

- 人类市长已验收并明确认可独立 `redteam-auditor` 复查结论（P0=0、P1=0；残余 P2 为非阻断 advisory），正式批准封板。上列各轮报告中的 `DRAFT / PENDING_REAUDIT` 表述均为封板前历史记录。
- `docs/manual/INDEX.md` 已更新为 `AUDITED / 已封板`；15 本分册页首与复核段已同步为 `AUDITED / 已封板`，并清理残留的旧待复核/待办流程语句（含 13/09 的残留文案；15 册 143 行按人类批准作为非阻断 advisory 保留）。
- 封板后档案清理：原误名 `docs/papers/Freight_Macroscopic_Fundamental_Diagram_1.pdf` 实为 Fuad et al. (2022) DQN 信号控制论文，已按实际题名 `Adaptive_Deep_Q_Network_Traffic_Control_Fuad_2022_Sustainability.pdf` 归档；`sources.json`、`INDEX.md`、`READING_LEDGER.json` 与阅读笔记同步更新；Freight MFD 原文登记 `known_gaps`，04 分册不引用。以上为档案/状态文案清理，未改任何游戏阈值或规则。
- 最后门禁：`sync_agents.py --check`（19 席 / 15 规划局 / 4 平台专员）、`archive_extract.py --verify`（152 条 bad=0）、`archive_ocr.py verify-all`、`fetch_standards.py verify`、全量 unittest（107 tests OK）均通过；`git_privacy_guard.py scan` clean。本段为历史报告后的状态收口说明，不更改上列各轮独立审计的原始结论。

---

# 本轮全档案与 15 册独立五维复核

存档模式 `UNOBSERVABLE_MANUAL_CHECK`。本席只读核对候选源码、档案回执及手册，未连接游戏或桥接。

1. **溯源。** 独立读回页审索引、验证回执和来源清单，两份索引哈希与回执一致。回执记录 139 份 PDF、9,995 个可渲染物理页，37 卷旧 OCR 为 3,003 个逻辑页。混合 PDF 补做 19 页，隔离复跑 93 页，18 页横表旋正。旧 OCR 未保存整页首次定向的四向评分，不能据此认定逐页方向或表格字符已独立视觉验证。
2. **引擎与接口。** 对照锁定源码和脚本，预算从月率换算周结余及周跑道。公交在车载荷只作瞬时，逐线日客流、日运力另取证。服务覆盖只按资产识别和坐标几何初筛，真实连通、容量、v/c、曲线与生命线盲区按各面板核验。无源身份图只作参考，施工仍经审批、同工单证据及单写锁。
3. **跨册。** 已核返修后的 02/12/14 瞬时与日量边界、06/07 市政财政交接、08/09/13 服务几何与实际应急能力边界。08 将公园、休闲改为资产坐标及面板证据，明确幸福度因子属于兼容输入。现实工程定值和不可观测量按转换卡保留概念或留档。
4. **文档与代码。** `ARCHIVE_REVIEW.md`、能力真值表和主责手册已明确来源与边界。15 册和 INDEX 均保留本轮 `DRAFT`，原市长批准只覆盖上一离线版本。全量回归、同步和正式验收结果由主控对最终候选读回。
5. **轻量执行。** 规划席按 INDEX 加载对口分册，专项按已有脚本和 SOP 取证。TIA 以同工单逐路口回执为准。单图上游窗口无法满足全域证明时只作诊断，禁止以局部计数或截图替代。

**结论。** 本轮已核的静态源码及文档暂未发现未处理的 P0/P1 软件项。交付仍有独立验证边界。明确 7 项全文缺口。5 份 HTML 共 231 张图，17 张有人工转录记录，其中 4 张与当前原图 SHA-256 显式绑定，余 214 张尚未人工逐图核对。既有游戏 build 的真实字段与行为、模式及人工盲区、施工与回滚均由市长另行验收。本席未批准新一轮封板。

---

# 本机 26983845 档案、15 册和 19 席最终离线复验

存档模式 `UNOBSERVABLE_MANUAL_CHECK`。本席在最终候选只读核对源码、生成角色、文件与合成验收证据，未连接游戏及桥接，未读取存档原始快照。

1. **溯源防幻觉。** 独立读回 `_full_recheck/` 最终验收、登记和待核三表，两个 JSONL 的 SHA-256 均与验收回执一致。37 卷有 2,965 个唯一物理页和 3,003 个逻辑页，1,339 页新做全页 OCR，1,522 页凭四向与原图多行/数字比对复用旧全文，104 页复用已验证的全页证据。59 个 270° 分块有原图定位，41 个为本轮视觉复核，18 个引用原复核。34 个旧低置信分块逐项有最终裁决，其中 25 个无有意义文字、9 个目视正向。无未决方向。另有 33 个物理页保留文字、数字或表格内容待核标记，含 24 页数字词差异。引用精确数值须核原图。
2. **引擎与接口。** 安装观察记录 26983845（1.7.0f1）、主 depot 与 Base Locale 哈希；`upstream-lock.json` 的 `game` 保留 26404411 历史对齐，`observed_installation` 独立记录当前安装及运行期未验。分册分别校对官方原版范围、DLC 实际可用条件、锁定 MCP 字段、人工面板和项目代理。地价税、短租/长租管制与逐企业定向税补留在资料或诊断边界，分类税回读范围和净收支。场所当前访客/容量可由面板核对，仍无锁定快照字段和游客子群口径。
3. **跨分册冲突。** 已复验路网流量与队首、源快照与地图、服务几何与实际容量、预算月率与周跑道、货运供需代理、生命线和审批边界。高密等适用方案继续用同工单逐路口 TIA，现实工程条文不作为原版数值门禁。所需预演无工具或覆盖不足时交人工，落地挂接、碰撞和通达仍须回读。
4. **文档与实际路径。** 主控交付的同一候选离线回归为 158 项，157 通过、Windows 跳过 1 项 POSIX 执行位用例。同步校验覆盖 19 席和 4 个 SOP Skill；OpenCode 实际读取覆盖 36 个角色与 83 个工具动作，并读回 15 个分册续读规则。15 规划席无 CS2/执行写权限，仅 builder-ops 承担游戏写，红队例外只限本报告。离线证据不包含新版存档运行期或真实会话压缩。
5. **轻量模型可执行性。** 抽查专业判例、证伪条件、转交对象、同口径复测和 20/15 行限制。续接按 `[依据]` 回读绑定分册当题小节，旧摘要用于定位；找不到规则及其适用证据时按现有流程补证。工具预演范围、来源特定的排名指标及 Carto 外部参考标记均已对照源码返修。

**档案余项。** 5 份 HTML 共 231 张图，追加逐图查看 214 张。229 张完整转录或核对且绑定原图哈希；GB/T 51263-2017 第 28、36 图局部叠印，留存可辨转录与未辨区域。152 条阅读台账为 145 项完成、6 项待补和 1 项 2009 废止版排除，现行 2025 版已有全文。Freight MFD 原稿另列缺口，当前合计 7 项原件待补。ETH 开放全文按其独立题名和用途归档。

**结论。** 终版已核静态和离线路径未发现未关闭的 P0/P1 软件阻断。33 页及 2 图的局部文字仍依原件核验，不作游戏判据。INDEX 与 15 册维持 `DRAFT`。目标存档身份与模式、DLC 启用和 26983845 运行期字段、人工盲区、施工与回滚须由市长另行验收。本次未批准封板。

---

# Law 2023 与 26983845 交通回放模板独立离线复验

存档模式 `UNOBSERVABLE_MANUAL_CHECK`。本轮验收对象为本机 1.7.0f1 的交通对照模板、分册、专家方法和三端 SOP。模板保留空白实机回执。本席未接入游戏及桥接，也未读取存档原始快照。

1. **溯源防幻觉。** 会议方公开原刊为 Averill M. Law（2023），DOI `10.1109/WSC60868.2023.10407847`，出版页 1487–1500。独立核对本机原件 345,439 字节、SHA-256 `b1d59e196e6de4c2c3333421431d62b7ddd3a41f39312c2a17b93b41bfe48fd3` 及 14/14 页阅读记录，已对照 §3 有限窗口、§5 预热与相关性、§6 成对差与 §7 建议。原 PDF 留在本机，未取得再发布许可。
2. **引擎与接口。** 冻结同一基准，A1/A2 各由市长重新载入后原样运行，B1 在已批准工单与唯一写锁下仅改已启用的车辆数滑块。`cs2_line_policies` 核实当前政策，`cs2_set_line_policy` 仅改 `adjustment` 并保持 `active`，无 `dryRun` 时按原工单门禁或转人工。帧尾改值用最后见旧值和首次见新值的观察帧确认；两个原样分支和 B 同窗比较在役数，另核额外车辆实际经过目标停靠点，候车从 `includeStops=true` 的真实停靠项取证。随机种子及独立重复未经验证，差值仅作描述，不报告显著性、置信区间或长期稳态。
3. **跨分册冲突。** 01、02、15 的专家口径区分线路实际服务、原堵点、下游和替代入口。已证转移或恶化不得因局部候车下降而放行。基准波动过大、读数或作用机制缺证、B2 与 B1 冲突均保持证据不足。案例分支隔离于正式台账、时序、空间注册表和驾驶舱；停试或结束由市长核实恢复，正式采用另按原审批、写锁与冷却规则。
4. **文档与实际路径。** 读回模板、分册和五个相关角色，确认快照的实际分支身份、时钟、候车参数、案例输出路径和工具预演权限一致。三端交通 Skill 与真源逐字节相同。主控同一生成树报告：19 席和三端 Skill 同步通过，153 条档案检查零坏项，10 项纸面判读通过，`git diff --check` 通过；全量 158 项中 157 项通过，1 项 Windows 不适用的 POSIX 用例跳过。
5. **轻量模型可执行性。** 核对正常 A/B 路径与候车零来源不明、改值暂未生效、下游恶化、追加 B2 矛盾和停止恢复分支。各角色只取其权限范围内证据，各自遵守 20/15 行上限。先判可比，再判改动生效、护栏和预登记的最小改善；离线示例不填入实机结果栏。

**结论。** 两处原 P1 已复核关闭，最终离线范围未发现未关闭 P0/P1。验收覆盖可执行模板与离线回归。未确认经济模式、未执行真实回放或施工、未授予存档操作权限，INDEX 保持 `DRAFT`。

---

<a id="build-26983845-five-dimension-audit"></a>

# 26983845 全 15 册独立五维复核与离线返验

存档模式 `UNOBSERVABLE_MANUAL_CHECK`。本轮独立复核覆盖 01–15 册、共同采数与审批链及修复后的反例。基线提交 `b3fcf91`。全量测试绑定 Git tree `82fa94316e8ac26aa317ebacb63fcfc013016d8f`，后续只收口分册、README、INDEX 的审核状态并追加本报告。本轮未启动或载入游戏、接入桥接、读取存档原始快照或执行施工。

## 五维共同证据

1. **溯源。** 本机 Steam 安装清单为 build `26983845`（1.7.0f1），主 depot manifest `5551867107616082783`。`Cities2.exe`、`Game.dll`、`globalgamemanagers` 和 `Locale.cok` 的长度与 SHA-256 均与锁表一致。锁定 CS2MCP 源码为 `d035511273b912bf505aece3f31355f8d370f22d`。逐册按官方版本范围、本机基础百科、锁定接口源码和转换卡对应机制。现实标准数值及未经核实的 OCR 草稿留在档案。 [本机版本证据](../docs/research/cs2-build-26983845.md) · [上游锁表](../docs/upstream-lock.json) · [档案复核](../docs/standards/ARCHIVE_REVIEW.md)
2. **引擎与接口。** 查字段源头、归一化、工具预演范围与留证条件。离线确认原始字段、诊断代理和人工盲区的分界；实机运行兼容、存档资产和面板读数待逐项核验。施工权限仍归唯一写角色，报告只保留复核证据。 [能力真值表](../docs/capability-truth-matrix.md)
3. **跨册冲突。** 复验交通转移与应急路径、工业与水源/垃圾/电力、TOD 与学位及 TIA、预算与真实生命线。以受影响对象的当前证据和 T0–T5 裁决，保留 T1 对冷却的例外。
4. **文档与代码。** 沿快照、工单、专项门禁和接单回执复验正常、缺证以及兼容输入。全量 unittest 232 项，231 通过，1 项因 Windows 不适用 POSIX 执行位而跳过，0 失败，耗时 133.930 秒。同步校验通过 19 席、15 个规划局、4 个 SOP Skill，能力统计 36 项直读、21 项推算、24 项盲区。暂存差异格式检查通过，219 个受跟踪文件的隐私检查通过。
5. **轻量执行。** 从 INDEX 进入单册，在对应角色核输入、正常判断、反例、停止条件和接力对象。缺少可信量测时交授权席位或市长复核，回执保持本轮身份、实际确认范围和 20／15 行上限。

档案核验记录显示阅读与转换契约 153 项、异常 0 项，OCR 37/37 卷、HTML 5/5 份、PDF 67 份校验无坏件。两幅 HTML 图的未核阅 OCR 草稿仍隔离。沿用既有原件与精确数值待核标记，本轮复验档案索引与证据完整性。

## 15 册逐项复验

| 分册 | 来源接口、跨册反例、脚本与实机执行 |
| --- | --- |
| 01 路网 | `audit_road_hierarchy.py` 与锁定交通、车辆、路网图字段分列几何风险、真实排队米数和估算。按已知外联判割边隔离范围。与 02/03/13/15 核队首、旁路、应急通道及预演范围。实机沿同一路段回读曲线、回溢和独立外联。 |
| 02 轨交公交 | 对照 `source_contract.py`、`audit_multimodal_transit.py` 与线路 `stopList`。瞬时乘客载荷取同类线路，配置运力、日客流和在役车分别取证；只收有实际服务的客运站。与 03/14 核换乘和客货分离，实机记录同线同向停靠、零候车来源、离站与换乘。 |
| 03 慢行停车 | 按锁定 `cs2_vehicles` 口径核 `Crossing`、`None`、`Spawn`，不从瞬时车辆统计推导已停车数或巡游时间。以停车入口、过街节点和相邻起讫点联合 01/02/15 定位，实机记录停车面板、实际步行连接及拥堵外溢。 |
| 04 陆侧货运 | 对照货运线路和 `audit_multimodal_transit.py` 的走廊几何初筛。坏坐标和不可用路径保留未知；仅可信且在范围内的走廊可报未见冲突。与 09/11/14 核替代走廊和敏感区，实机观察货车、闸口、铁路接仓与装卸。 |
| 05 用地住房 | `audit_city_systems.py` 分流 TIA 准入和事后搬家潮告警。正式源快照不读未绑定的通用城市日志，新增量缺证保持未知。高密独立验完整街坊及 10%／15% 口径，各适用方案均验逐路口可信 v/c。与 07/08/15 联审，实机核同存档、同 revision 的人口、地块及路口证据。 |
| 06 财政 | 以锁定预算月率和 `finance_period.py` 核月转周。跑道和 OPEX 先按未舍入值判档，旧周率兼容。`forecast_trends.py` 在已确认 unlimited 时单列现金绩效，仍执行生命线阈值。与 07/08 比对扩容时序，实机查月收支、税费与维护。 |
| 07 市政 | `validate_snapshot_schema.py` 核 full 服务对象和字段完整性，`city_growth_check.py` 对实际欠供保留阻断。当前量、冬季实测、变电站和流向分列，缺证保留盲区。与 06/09/13 核水源、备用通道和财政，实机读回供电、给排水、垃圾与季节余量。 |
| 08 公共服务 | `check_service_coverage.py` 的有证零居民无需求点为 BOOTSTRAP；有人居住却无需求点及坏人口字段为 DATA_MISSING。与 05/07/13 区分覆盖初筛、真实路径、设施服务与容量，实机核学位、医疗、公园容量及通行。 |
| 09 生态韧性 | `find_buildable_zone.py` 按有效地形采样尺度、坡度和本地污染热点筛选，未知风向和源点要求人工复核。路网弦线及局部图只作初筛，与 01/07/13 查独立通道、水源和庇护。实机留水深、流向、风向与污染叠合图。 |
| 10 城市设计 | 依 `cs2_game_state.simulation` 的选速、实速、游戏时钟和暂停核模拟负荷，帧序与渲染帧率分列。先在同视角核画面；只有证据指向运网时交 01/02/15，保留滨水和重大形态项目的 T0。实机采同设置时钟对照。 |
| 11 产业资源 | 按资产及本机内容区分鱼池、开放水域渔区与畜牧；`source_contract.py` 只由相应可交易资源的赤字形成代理，与 04/06/07 核真实货流、电力及维护。实机读解锁、入驻、贸易、资源储量与利润，缺项保持未知。 |
| 12 旅游休闲 | 对照 1.7.0f1 免费更新、Park Adventures 条件及 `leisure_venue_capacity_visitors` 盲区。区分同场所访客／容量、全城游客和商业经营，与 02/08/14 核拥挤原因。实机查 DLC 启用、场馆实际容量、游客范围及经营面板。 |
| 13 公共安全 | `audit_city_systems.py` 的犯罪与非犯罪福祉负分为共现。实际避难按游戏资产与可用量，公园和无家可归收容分列；与 01/07/08/09/15 核绕行和生命线。实机核灾害设置、救援可达及庇护；未发生灾害只验静态证据。 |
| 14 航空水运 | 对照基础内容、Bridges & Ports、Boatway/Seaway 和线路字段。按 `audit_multimodal_transit.py` 拒绝将坏几何当作零冲突，载荷与吞吐分列。与 02/04/09/12 核陆水链，实机查可用轮渡资产、航道、停靠和陆侧回流。 |
| 15 交通控制 | 由锁定工具与交通回放模板核原生灯控、车道标示和工具预演范围。一次仅变一项，比较原堵点、下游和替代入口。与 01/02/03/04/13 确认联动，`forecast_trends.py` 维持冷却及 T1 例外，实机留基准、读回、停止与恢复证据。 |

## 共用门禁的返修对照

- 身份反例中，旧版允许通过 CLI 为未绑定的 source-aligned live/full 快照补齐身份；正式入口现要求原快照先保有四项身份，再与 CLI 核对，缺项、错型或冲突即阻断。完整、诊断、合成和旧格式对照维持约定行为。
- 生命线与需求覆盖反例中，实际欠供、缺失完整的 `services` 和已有居民却无需求点不再输出施工放行。明确零居民且确无需求点只给 `BOOTSTRAP`。经全城采集证实无既有网络时，只有曲线项目为 `NOT_APPLICABLE`；其余 23 个盲区仍记录。无时序时 `NO_DATA` 继续阻断。正式采集须保留同窗、无 `query/x/z` 的 `cs2_list_roads` 请求范围回执。
- 同一负现金在有限模式触发 T1，在无限模式仅记绩效。无限模式仍核实况生命线，独立样本中水储备 19% 触发 T1，21% 的对照通过已有阈值。零个适用健康指标维持 `NO_DATA`，经济模式或全解锁缺证按各自状态呈现。
- 逐项人工标记沿用现有 CLI。审批与接单须读取同身份、对象、游戏日期、读数单位或现场所见、原件与结论。对于复核异常、唯一的 CLI 标记或无可信读数，保持停工。TIA 另核同工单、同方案、同身份逐路口证据，可信 v/c 缺失时保持 DENY。
- 电力全额由外部供应且实际供足时保留外供依赖提示。实测欠供在单独 utility 和 full 路径均只计一次。地面污染网格全零且结构完整时为有效观察，缺层仍阻断正式体检。

## 实机验收取证

1. 在目标存档读回游戏运行 build、桥接版本与实际工具响应，记录存档槽、`save_id/run_id/synthetic:false/revision`、难度、全解锁及相关 DLC 启用。桥无法连通时保留截图诊断，冻结旧数据接力与施工。
2. 由授权采数席位保留同窗 19 个必需块、全域交通计数及原始查询范围，核零样本、局部样本与数据缺证，读回同轮 full、时序、审计图及驾驶舱。真实白纸图核外联、最低供电和给排水、垃圾、灾害设置与实际庇护适用性；触发生命线红线时先停工，由市长决定游戏内补齐。
3. 对表本册实机项，并核水电实际余量、服务可用性、货客运路径、实际曲线及人工面板盲区。适用 TIA 的方案取得逐路口同口径读数，任一可信 v/c 缺证保持 DENY。确认原件和通过结论之前沿用人工待核。
4. 需要实机施工或交通回放时另有明确批准，由唯一施工席持锁执行已核预演与变更。留基准槽、施工及通过／中止回执、同窗对照、实际恢复与锁释放证据。市长验收同一候选后决定本轮封板。

**复审裁定。** 01–15 册原有离线阻断项已由独立复验关闭，当前离线范围未发现未关闭的 P0/P1。当前状态为 **DRAFT / 五维复核及离线回归通过，待实机验收**。历史封板只对应原批准版本，26983845 的运行期字段、目标存档模式与 DLC、逐项人工证据和适用施工／恢复仍待市长验收。

---

<a id="landscape-public-space-review"></a>

# 第 10 册景观与公共空间专项独立五维复核

存档模式 `UNOBSERVABLE_MANUAL_CHECK`。基线 `705784f`，复验树 `5223141c6c5175e31a0e9d73183a0b10002f2d47`。本轮仅核手册、角色、SOP 与离线证据，未进入游戏或接入桥接。

1. **溯源。** 第 10 册 §2.1 复用第 03／09／12 册已立的慢行、地形水岸与公园证据边界。铺装效果、实际可走通路和游憩/养护面板分开验收，按当前存档核资产与 DLC。
2. **引擎与接口。** 第 10 局提出稀疏坐标、锚点、层位与首期依赖，视检席核同身份现状底图，主控把标注草图作为提案附件。候选标「拟建／未施工」。实景审计图及驾驶舱沿用原快照与回执。超出工具能力或缺所需预演的步骤交人工，并保留市长批准及工单边界。
3. **跨册冲突。** 以有岸全城、内陆全城及普通新区作对照。全城方案至少两张同底图、范围、朝向和比例的图，逐案读回 09／12／03 同编号结论。少一图、缺联审或首期关键资产／DLC／施工方式缺证时暂缓选案，直至补证或换用已核方案；无滨水等不适用项写明事实与理由。
4. **文档与代码。** 现有 `urban-design-perf-agent` 仍绑定第 10 册、只读，并产 ≤20 行提案卡。保留适用 TIA 的逐路口门禁、审批和唯一写者。三端 SOP 与真源逐字节相同，`sync_agents.py --check` 通过 19 席、15 个规划局、4 个 SOP，游戏写入角色仅 `builder-ops`。 报告前同树全量 unittest 共 232 项，231 通过，1 项 Windows 不适用 POSIX 执行位跳过，0 失败，耗时 116.203 秒。暂存差异格式与 219 个文件的隐私扫描通过。
5. **轻量执行。** SOP 由自然语言进入，硬约束初筛后产出滨水、绿廊、公园、广场、慢行和首期图示，分列现存、保留、首期拟建与远期预留。批准后按支撑证据、权限和可预演范围施工，按同视点、实际资产、入口接通及使用与维护面板复核。

**复审裁定。** 两处初查问题已关闭，未发现未关闭的 P0/P1。新的全城选案路径尚未在实际存档演练，当前保持 `DRAFT / 五维复核及离线回归通过，待实机验收`。

---

<a id="cs2-terraform-port-review"></a>

# `cs2_terraform` 隔离移植独立五维复核

存档模式 `UNOBSERVABLE_MANUAL_CHECK`。SeaRoc 基线 `94e114b`，候选源树 `cfa17a2af51e9e2852c04de91e4ff02a6da3a75c`。本轮未启动游戏、触达实机桥接、安装候选或修改生产工具配置。

1. **溯源。** 按锁定宿主 `d035511273b912bf505aece3f31355f8d370f22d` 和捐赠提交 `20bb131ba863e3e349b59d6dbdaec6a98aebb27f` 核对移植及 MIT 许可。候选仅纳入 `level` 高程平整。归档补丁覆盖 17 个源文件、测试与许可，SHA-256 为 `0a04421ec077abf18505fc6546488afe9a63fe8649d2203ba9ae4cfc80058ab8`。本席只读 `git apply --check --unidiff-zero` 通过。主控另从干净宿主重放，生成树与候选完全相同。 [上游锁](../docs/upstream-lock.json) · [变更日志](../CHANGELOG.md)
2. **引擎与接口。** 地形端点默认禁用，启用须单独开关和现有桥接鉴权。`dry_run` 默认开启，只预检参数、采样和笔刷范围。正式写入检查原城市与加载世代、暂停和工具空闲；换档、中断及截止后禁止后续笔刷入场。已入场的原生工作可能改变地面，保留 `applied:null` 及可能改动回执，暂停并核原存档再裁定。
3. **跨册与权限。** 持正式有效工单锁的 `builder-ops` 才能经专用守卫入口发地形请求。工单令牌留在进程本地，通过 stdin 交守卫，不随 HTTP 转发。实写前按 T0、同档同 revision、完整笔刷范围和基准档核批准条件。原有 83 个常驻工具的注册和生产权限、原 vendor 与已安装桥接保留。 [接入与试验范围](../docs/mcp-setup.md#7-地形平整隔离候选)
4. **代码与离线证据。** 26983845 的 `Game.dll` 对齐编译采用 Release 和 `SkipDeploy=true`，0 警告、0 错误，产物 SHA-256 为 `c69b45f57602edbb088de191d84c196bb9a239fb9ab9d493c4fd6abb754cb540`，C# 解析与生命周期 21/21。MCP 隔离候选注册 84 个工具，保留原 83 项元数据，11/11 测试通过。主控另走实际 Node stdio 和原 Python 守卫，以禁止 socket 的替身验证锁、默认预演、单次派发、点与目标错位、503 及令牌隔离。SeaRoc 回归 238 项中 237 通过、1 项 Windows 不适用 POSIX 执行位跳过。
5. **轻量执行。** 候选回执读回刷心前后高程、完整原生笔刷边界、尺寸和强度；拒绝把缺失、错位或退化边界当作成功预检。刷心采样只支持其所在点的结论。仅经另行批准在备份副本验收单 Mod 加载、默认预检无地形改动、一次受控平整的刷内与边缘效果、超时处置、基准档恢复及新 revision 复采。

**复审裁定。** 隔离移植与离线回归在所列范围通过，未发现未关闭的 P0/P1。生产状态保留既有 `DRAFT` 实机待验范围；游戏内加载、地形效果及恢复待验证。

---

<a id="cs2-city-facts-review"></a>

# `/city/facts` 读数候选与采集链独立五维审计

存档模式 `UNOBSERVABLE_MANUAL_CHECK`。日期 2026-12-22，对象为 `1492fb5` 之上的未提交工作树。本席只读静态核查，没有执行测试、脚本、编译或实机操作。补丁、DLL 和源码树的哈希未复算。

**结论：P0 2 条、P1 7 条、P2 6 条。P0 清零并复验前，`docs/manual/INDEX.md` 保持 `DRAFT`。** 两条 P0 都会让未核实的 T1 事项通过 `build_allowed`。P0-1 的第一条路径在现用桥上就能触发，P0-2 要等候选桥部署并完成对表才会触发。

## 一、P0

### P0-1　给排流向和水源污染没核就能放行划区
- **依据**：`docs/manual/INDEX.md:43` 把给排流向列为 T1。09 册 `:92` 要求取水口在上游、排污口在下游，污染水体不得建抽水站。07 册 `:11` 把饮用水源污染列为 T1。
- **路径 A（现用桥即可触发）**：`scripts/source_contract.py:340-341` 只要用水和污水量为 0，就把 `water_intake_sewage_flow` 判为 `NOT_APPLICABLE`。首期泵站和排污口已建成、还没有居民时，设施存在而用量可以为 0，体检转为 `NORMAL` 并允许划区，上下游关系始终没人核。用量是否恰为 0 取决于所建设施，这一点是推测；代码路径确定，`test_city_facts.py:503` 的夹具就是这种状态。
- **路径 B（候选桥）**：`scripts/city_facts.py:218-220` 解除该盲区时不看流向。桥已返回取水点、排污点和水流方向（`RequestHandlers.Facts.Utility.cs:604-606,646-648`），没有规则使用。
- **路径 C（候选桥）**：`scripts/city_facts.py:388-391` 对取水超标的泵站只报 `high`，`:379-387` 对少量喝到脏水的楼只报 `medium`，两者都不阻断施工。
- **改法**：`NOT_APPLICABLE` 改为以泵站和排污口都不存在为条件。解除盲区须同时有 `outlets.items`、位置和流向，并有上下游规则；判不出时留给人工。取水超标按 T1 阻断。
- **复测**：无泵无排污口的空图应为不适用；两者已建、用量为 0 时应保持人工核对；泵站取水超标时 `build_allowed=false`。

### P0-2　冬季夜间缺电已经算出，仍解除盲区并放行
- **位置**：`scripts/audit_city_systems.py:1266-1273` 只给 `ELECTRICITY_WINTER_NIGHT` 提示；`scripts/city_facts.py:264-268` 的待答问题不含夜间缺口；`test_city_facts.py:323-330` 把这个结果固定为预期。
- **触发**：非光伏 60 MW、光伏额定 200 MW、冬季峰值 150 MW。按阴天光伏折减后备用为 40%，没有任何问题项。桥的说明写明夜间光伏为 0，夜里实际缺 90 MW，储能够不够撑一夜读不出来。
- **影响**：冬季电力属 T1。该盲区原本由人核对，现在输出 `BRIDGE_OBSERVED`，不再问人。
- **改法**：夜间缺口大于 0 时保留 `UNOBSERVABLE_MANUAL_CHECK`，提示核对储能一夜的放电量；确认供不上时按 T1 阻断。
- **复测**：非光伏加净购电能覆盖峰值时应解除；上例应保持人工核对并阻断。

## 二、P1

### P1-1　新判断与分册阈值冲突，且分册没有回写
- 冬季备用为负时，07 册 `:44,99` 判 critical。代码在净购电能补上缺口时只给提示，补不上时降为 `high`（`scripts/audit_city_systems.py:652-663`），两种情况都没有 20% 余量检查。
- 变电站负载超过 95% 时，07 册 `:98` 判红灯。代码在游戏未标瓶颈时降为 `medium`（`:703`）。
- 服务覆盖低于 50%、预计就读需求超过学位等新规则在 08 册没有对应条款。05/06/07/08/09 册仍把冬季峰值、学位、垃圾处理和风向写成只能人工核对。
- **影响**：规划局只读分册，会与体检摘要得出相反结论。
- **改法**：由市长裁定 T1 口径，再同步脚本和分册；放宽 T1 的条目在裁定前按原阈值执行。

### P1-2　垃圾负载 T1 指标有读数却被略去
- **位置**：`scripts/city_facts.py:538-541` 只在溢流时写入处理能力；`scripts/record_metrics.py:67-69,76-79` 因此不登记 `garbage_load_pct`，还写成“快照没有可用读数”。
- **触发**：每月产生 98 t、处理 100 t，负载 98%，体检不报问题，时序也没有该指标。
- **影响**：07 册 `:59,117` 的 95% T1 前馈和 80/85/95 分级都不会触发，而盲区已解除。
- **改法**：始终登记真实负载，是否溢流另行判断。若改以填埋余量为准，须先改分册，并如实写明略去原因。

### P1-3　供需缺口推算冒充实测进口占比
- **位置**：`RequestHandlers.Facts.Economy.cs:565` 用（需求 − 产量）/ 需求计算 `importSharePercent`，`:650-653` 注明这是推导值、可能偏高。`scripts/city_facts.py:607-609` 去掉推算标记后写入，`scripts/audit_city_systems.py:757-764` 以“进口占比”报出并标 `OBSERVED`。
- **影响**：06 册 `:46` 规定这种代理只能作预警。`import_dependence_exact_share` 盲区因此被错误解除。
- **改法**：保留推算标记并维持盲区，或改用 `measuredNetImport` 且写明平滑和滞后。

### P1-4　含水层、沃土、渔场的位置未知却解除盲区
- **位置**：`scripts/city_facts.py:230` 只要求全城资源合计，`:424-432` 只看剩余比例和受污染比例。
- **影响**：09 册 `:93` 要求按 300/150/300 m 核污染源距离，资源不可见时保持人工核对。体检的五维距离检查仍为空（`scripts/audit_city_systems.py:1455`），盲区却显示已解除。
- **改法**：用地下水和资源栅格生成位置并执行距离规则后再解除，否则留给人工。

### P1-5　污染缓冲在两处被放宽
- 登记气候分区后，`scripts/city_facts.py:471-475` 用全图平均风向代表每个污染源，空气污染源随即不再适用 1000 m 保守缓冲（`scripts/audit_city_systems.py:1018-1019`、`scripts/find_buildable_zone.py:457-465`）。桥的说明要求选址用最近的 `windGrid` 格。山谷地形的偏差幅度是推测。
- `scripts/city_facts.py:451-453` 把工业分区建筑一律按 400 m 退界。09 册 `:79` 对重工业要求 800 m。
- **改法**：按污染源位置取局部风向，风速过小或缺格时维持 1000 m；无法区分重工业时按 800 m 或留给人工。

### P1-6　对表登记不留人工证据，没有面板的数字也算已核
- **位置**：`scripts/city_facts.py:170-203` 只保存桥自己的读数，没有面板读数、核对人和原件引用。一次登记对同版本的所有存档生效，最多解除 17 项盲区。
- `:636-638,734,744` 标明“没有面板”的数字无法由人比对，其中全年用电倍率是冬季 T1 判断的输入。SOP 没有说明这些项如何处理。
- `docs/agents/builder-ops.md` 没写接单时如何核对 `BRIDGE_OBSERVED`。
- **改法**：`confirm` 必填面板读数和证据引用。无面板项单独标为“按代码计算，未核”，影响 T1 的须另有验证办法。builder 接单时核对登记记录。

### P1-7　LIFELINES_FIRST 的划区拦截覆盖不足
- `CHANGELOG.md:13`、`docs/agents/builder-ops.md:16`、`docs/agents/snapshot-analyst.md:32` 称钩子和桥守卫会拒绝划区。钩子只在 Claude 配置里；OpenCode 没有钩子或插件，`scripts/sync_agents.py:229-230` 给 builder 放行全部 `cs2_*`，而 `README.md:16` 推荐用 OpenCode。
- `scripts/work_order_lock.py:126-133` 在摘要缺失、损坏或 revision 不同时返回“不拦截”。完工后递增 revision、还没重新体检时，拦截已经失效。
- **改法**：划区改为必须有同存档、同 revision、`build_allowed=true` 且 `NORMAL` 的摘要，缺任何一项就拒绝。OpenCode 补同等拦截，或在文档写明只靠角色规则。
- **复测**：同 revision 且 `NORMAL` 时放行；摘要缺失、revision 不同或 `LIFELINES_FIRST` 时拒绝。

## 三、P2

- **P2-1** `docs/capability-truth-matrix.md:190` 列出 safety 分区，`scripts/city_facts.py:232-233` 并不要求。公园覆盖也没有判断规则（`:402`），而该盲区的人工提示包含公园。改为一致。
- **P2-2** `docs/capability-truth-matrix.md:207` 仍称道路几何一律 `ENDPOINTS_ONLY`，与 `:195` 和代码不符；`:197` 的“零通行”没有对应条件；`docs/agents/snapshot-analyst.md:89` 仍写盲区一律人工核对，与 `:30` 矛盾。
- **P2-3** `docs/skills/cs2-city-checkup/SKILL.md:22-23` 第 3 步先跑 full，第 4 步才说要先登记时序。照做会先得到 `NO_DATA`。应对调两步。
- **P2-4** `docs/agents/snapshot-analyst.md:29` 没说对表清单如何交给市长。清单远超 20 行回执上限，`table` 命令也没有输出文件参数；同时没写比对期间须保持暂停。
- **P2-5** `README.md:36` 的示例把道路、两个低密街坊和水电排污放进同一首期，与 `:95` 和 `LIFELINES_FIRST` 冲突。
- **P2-6** `CHANGELOG.md:9` 称“经三轮独立复核返修”，仓库内未找到复核记录。应附证据位置或删去。

## 四、五维核查范围

1. **溯源**：源码和补丁各有 24 个分区登记。锁表的 83/84/85 工具数、宿主提交 `d035511`、桥版本 `0.9.0-searoc.2` 与文档一致。采集脚本所用的 500/300/3000/200/100 条及 1000/2000 m 上限与锁定源码相符；读数端点上限 5000 条、稳定门槛 2304 帧与文档相符。
2. **引擎边界**：v/c、高压环网、逐线日客流、货运起讫和用地多边形均未被说成可读，候选部分标明待实机。越界见 P0-1、P1-3、P1-4。
3. **跨册**：TIA 仍由独立回执判定，`NOT_APPLICABLE` 和 `BRIDGE_OBSERVED` 不能替代；冷却类型和月数一致；身份、帧号和合成标记有校验。冲突见 P0 和 P1-1、P1-2、P1-5。
4. **文档与代码**：采集、对表、时序登记的命令、参数和采集退出码 0/1/2 与脚本一致。不符处见 P1-7 和 P2。
5. **轻量执行**：桥不可用、采集不完整、版本变化和读数为 0 都有停止点。缺口见 P1-6、P2-3、P2-4。

**复审要求。** P0 修复后由授权执行者在同一版本上跑所列对照用例、全量 unittest 和 `sync_agents.py --check`，再交独立复验。候选桥的加载、字段和对表仍待实机。

> 以上正文由独立红队席给出，该席没有追加写文件的工具，由主会话原文代录。以下返修对照由主会话整理，不代替独立复验。

## 五、返修对照（主会话整理）

| 条目 | 处理 | 回归用例 |
| --- | --- | --- |
| P0-1 | 有泵站或排污口即不再判不适用；同时有地表取水口和带排放点的排污口时一律留给人工核上下游；取水超标为 critical | `test_surface_intakes_and_outfalls_are_left_for_a_person_to_compare`、`test_dirty_water_blocks_construction_when_it_is_more_than_a_local_fault`、`test_finished_lifelines_lead_on_to_zoning_in_both_modes` |
| P0-2 | 冬夜 `非光 + 净购电` 盖不住峰值时盲区保留，附储能核对提示 | `test_winter_verdict_does_not_depend_on_the_hour_of_the_capture` |
| P1-1 | 外购须留两成余量才算有保障，否则留给人工；满载未标瓶颈改为 high；口径回写 06、07、08、09 册 | `test_winter_shortage_and_what_bought_power_can_excuse`、`test_a_full_transformer_is_severe_only_where_the_game_sees_a_bottleneck` |
| P1-2 | 填埋余量不足 3 个月时登记负载并按 80/85/95 分级，略去时写明真实原因 | `test_garbage_load_is_recorded_whenever_it_decides_anything` |
| P1-3 | 保留解除：读数与玩家在外部连接面板看到的是同一算法；体检标 `DERIVED_BY_GAME_FORMULA`，停算本地闭环率，06 册和真值表写明是推导值 | — |
| P1-4 | `aquifer_fertile_fishing_zones` 不再由读数解除 | `test_values_the_engine_does_not_have_stay_manual` |
| P1-5 | 风向改用污染源所在格的地表风，缺失或过弱按 1000 m；工业分区沿用分册 `industry` 400 m，游戏没有重工业标志 | `test_air_pollution_uses_the_wind_at_the_source_and_keeps_the_wide_buffer_without_it` |
| P1-6 | 登记必填核对人与证据位置；无面板项在登记文件 `no_panel` 和体检 `derived_inputs` 单列；施工接单核对登记文件 | `test_readings_clear_blind_spots_only_after_a_human_comparison` |
| P1-7 | 划区须有同存档、同 revision、放行且 `NORMAL` 的摘要，否则拒绝；OpenCode 无钩子，写明由施工席自核 | `test_zoning_needs_a_passing_audit_of_this_revision_on_both_write_channels` |
| P2-1 至 P2-6 | 真值表、角色说明、体检 SOP 顺序、对表清单输出、README 示例和日志措辞均已修正 | — |

## 六、独立复验结论

同一红队席在返修后的工作树上静态复验两轮，结论由主会话转录。

- P0-1、P0-2 关闭，P0 在静态范围内清零。
- P1-2 至 P1-7、P2-1 至 P2-6 关闭；其中 P1-3 保留解除、P1-5 工业分区沿用 400 m 两处理由成立。
- P1-1 仍开：两处放宽 T1 口径需市长裁定。一是足额净购电且留有两成余量时，冬季本地缺口只提示不阻断；二是变电站负载超过 95% 但游戏未标瓶颈时由 critical 降为 high。
- 主会话在复验版本上执行全量 unittest：296 项，295 通过，1 项因 Windows 不适用 POSIX 执行位跳过，0 失败；`sync_agents.py --check` 通过；候选桥编译 0 错误，MCP 服务端测试 13 项通过。
- 候选桥的加载、字段和对表仍待实机，`docs/manual/INDEX.md` 保持 `DRAFT`。

## 七、市长裁定（2026-12-22）

- P1-1 关闭：市长同意两处口径。足额净购电且留有两成余量时，冬季本地缺口只提示、不阻断；变电站负载超过 95% 但游戏未标瓶颈时定为 high。登记在 07 册「候选桥电力读数」。

<a id="cs2-planning-review"></a>

# 规划到施工链路复核记录（2026-12-22，主会话整理）

范围：总规文件、施工执行器、补缺口、路口通畅核实、规划输入、路网规则口径、候选桥 `0.9.0-searoc.3`。复核席只读，主会话整理，原文不在此重录。

| 轮次 | 复核方式 | 意见 | 处理 |
| --- | --- | --- | --- |
| 第一轮 | 6 名独立复核者分头实跑对照输入 | 55 条：P0 0、P1 20、P2 35 | 全部返修 |
| 第二轮 | 2 名独立复验者重走全流程、重放反例 | 11 条：P0 0、P1 5、P2 6 | 全部返修 |
| 第三轮 | 独立红队席五维静态审计 | 18 条：P0 0、P1 7、P2 11 | 返修后由同一席复验，P0、P1 清零 |

复验后新提的 7 条 P2 中，6 条已由主会话修正并补用例，未再独立复验。剩 1 条待市长裁定：路网红灯使 `build_allowed=false`，而治堵工单又要体检放行才能施工，两者互相等待，目前只能由市长在游戏里手工改。

需要市长知悉的项目规则：

- 补缺口按“逐单批准”执行。市长对“补缺口的工单也会被拦”答复“可以”，主会话按允许逐单批准理解；路网和拥堵红灯不在其列。
- 高密与地标的逐路口核实，在拿不到 v/c 时用市长签字的路口通畅核实。显示指数 50 和驶入方向 25 两条线未经实机校准；途经的空路口整体确认一次。
- 过境捷径由 critical 改为 high，短路段回溢只认人工实测，地图自带道路的结构问题最高 high。

验证：全量 unittest 和 `sync_agents.py --check` 通过；候选桥三层补丁在全新克隆依次重放，源码树一致，编译 0 警告 0 错误，5150 个引用全部可解析，MCP 服务端测试 21 项、桥离线回归 50 项、地形离线 22 项通过。没有任何实机结果，`docs/manual/INDEX.md` 保持 `DRAFT`。

## 市长裁定（2026-12-22）

- 路网红灯下的治堵单可由市长逐单批准施工，上面待裁定的一条关闭。体检摘要新增 `traffic_fix_allowed`、`traffic_fix`；执行器要求批准写明本轮 revision、红灯代码和准修的方案要素；拆除另按逐项清单。身份、模式、盲区、TIA 和划区限制不变，财政红灯时暂缓。

<a id="cs2-rollback-review"></a>

# 读档回滚复核记录（2026-12-22，主会话整理）

范围：`scripts/rollback_slots.py`、守卫、钩子和执行器的相关改动，候选桥 `0.9.0-searoc.4`。复核席只读，主会话整理。

| 轮次 | 复核方式 | 意见 | 处理 |
| --- | --- | --- | --- |
| 第一轮 | 2 名独立复核者分看脚本与桥，实跑反例 | 10 条：P0 2、P1 2、P2 6 | 全部返修 |
| 第二轮 | 1 名独立复验者重放反例并走完整流程 | 第一轮 9 条关闭，桥的弹窗恢复速度一条只确认到源码；新提 P2 5 条 | 主会话修正并补用例，未再独立复验 |

两条 P0 都会丢存档：玩家的快速存档写进基准槽或保留档后，会被下一次存档无提示盖掉；任何一次成功恢复都会解除保留档固定，使别的城市唯一一份回滚前进度可被覆盖。

另由主会话补上：执行器在新桥上核对城市血统号，不再只比城市名。

过程中的一次越界：第一轮的一名复核者在副本里编译时漏带 `-p:SkipDeploy=true`，把新 DLL 写进了游戏的 Mods 目录，随后恢复。主会话核对 `CS2MCP.dll` 的 SHA-256 与事前记录一致（前缀 `ee03a48929b2`），当时游戏没有运行。候选桥已改为默认不部署。

限制：没有任何实机结果。首次绑定在采集里没有血统号时仍只能比城市名；桥看不到玩家手工改动；OpenCode、Codex 没有钩子，直接调用写工具时不受回滚未定的拦截。

<a id="cs2-network-review"></a>

# 成片路网、公交预演、面板对账与几何检查复核记录（2026-12-22，主会话整理）

范围：候选桥 `0.9.0-searoc.5`，`scripts/city_plan.py`、`plan_executor.py`、`city_facts.py`、`capture_snapshot.py` 的相关改动。复核席只读，主会话整理。

| 轮次 | 复核方式 | 意见 | 处理 |
| --- | --- | --- | --- |
| 第一轮 | 4 名独立复核者分看桥、执行器、对账和几何检查，实跑反例 | 无 P0；P1 5 条，另有 P2 若干 | 裁决后由 4 名实施者返修 |
| 第二轮 | 2 名独立复验者重放反例并另找新例 | 前轮意见除 3 条外均关闭；剩余与新提的共 P1 3 条、P2 5 条 | 第二次返修：桥由一名实施者改，脚本由主会话改 |
| 第三轮 | 1 名独立复核者只看第二次返修的差异 | 误放和漏报 5 条，最重的是高架被接成平交路口仍报完工 | 主会话按根因修正：施工次序和接合统一看高度 |
| 第四轮 | 3 名独立复核者分看编制次序、完工核对、高度净空 | 15 条：P1 7 条、P2 8 条，无 P0 | 主会话归为四个共同原因修正 |
| 第五轮 | 1 名独立复核者做收口复核，只追究误放和误拦 | 6 条：P1 2 条、P2 4 条，都是修对了却验收不过，或到施工才发现修不了；没有发现漏报和误拆 | 主会话修正并补用例，复核者的反例重放均已消除；这一次的修正没有再请人复核 |

首轮的五条 P1：小角度岔路被当成贴铺而拒绝；几条新路只互相接通、没接到现有路却报完工；跨谷高架接匝道被误报没接上；一期建成的多车道匝道在二期被当成快速路；轨道节点折角过大没有检查。

后几轮的问题归到四个共同原因：

- 高度口径不一。自己修的路，开工前按地面加抬升算，建成后按快照两端连线算，还与桥的算法不同。现在全程用桥 `NetworkTopology.HeightAt` 的公式。
- 施工次序和接合只看平面距离，会把高架正下方的街道提前修，逐段施工时高架被吸下去接成平交。现在只为同层的路提前，刚从本路岔出的支路不算。
- 完工核对只看每段路自己的端点。现在工单写明方案认定的每处接合，`verify` 逐处核对，分列 `unmet`、`crossed`、`islands`、`unchecked`。
- 游戏在两个节点之间只留一条路、桥只吸附端点，方案里该断开的地方没有断开。现在展开时自动补断点，重合的网格边只修一次。

已知取舍：短而陡的切向三次匝道成片施工会被桥拒绝，回执提示改用 `--no-batch`；高差离半层不到 1 m 的相交处不列入核对；与现有道路贴着并行只警告；三次曲线有极少数情形要手工调控制点。

限制：没有任何实机结果。净空自动抬高、轨道节点能否接通、小角度岔路和路口合并后的线形，依据都是反编译与离线重放；假桥不模拟游戏的净空、坡度和碰撞校验。

<a id="manual-provenance-review"></a>

# 手册出处核对与补档修订复核记录（2026-12-23，主会话整理）

范围：`docs/manual` 15 册、标准与论文档案、阅读台账、转换卡。核对、写作、复核由不同的人做，复核席只读，主会话裁决并整理。没有任何实机结果。

| 步骤 | 做法 | 结果 |
| --- | --- | --- |
| 出处核对 | 逐条分类 15 册约 1,900 条，抽 341 处引用回原文核 | 约 15% 出自标准或论文，248 处引用成立；台账的“100% 全文阅读”是编写时自报 |
| 重读与补档 | 旧档案 146 份逐章重读；新收标准类 80 份、论文 79 篇并通读 | 提出 368 条候选规则，数字用脚本回原文核 |
| 写作 | 每册只有一名写者 | 460 条输入：采用 351、合并 102、不收 7 |
| 第一轮复核 | 9 名独立复核者回原文核约 800 处，另查跨册与脚本一致 | 119 条：高 9、中 59、轻 51，全部接受并改完 |
| 第二轮复核 | 3 名新的复核者重验修订版并每册另抽约 8 条，1 名扮成只读一册的规划员试答 45 问 | 前轮意见均已处理，但两类旧说法没清干净；新提 46 条：高 1、中 17、轻 28，全部改完，另顺手清掉 7 处同类说法。这一次的修正由主会话逐条对照前后文，没有再请人复核 |

第一轮的 9 条高级别意见：

- 04、10、12、13 册把 TIA 写成必须有 v/c，漏了市长签字的路口通畅核实。游戏不显示 v/c，照旧文字做，适用方案会全部被拒。
- 10 册两处把失败熔断写成第 3 次，规则和脚本都是满 2 次。
- 14 册两处写选址工具会自动剔除污染栅格和保留走廊，正式快照上并不会，须叠图核对。
- 01 册把高架下匝道的 140/100 m 套到隧道出洞接地点，已按停车视距倍数改写。

前 8 条是旧稿就有的问题，跨册比对时才查出来。第二轮的高级别意见是 12 册把旅游法写作“可以”的直达线或中转站当成景区开放的前置条件。两类没清干净的旧说法是：低福祉与犯罪共现就先补福利办公室；污水处理厂也要沿河放下游（游戏里它把净化后的水回补水网，只有排污口要放下游）。

过程中发现抽取文本会漏行：GB/T 21334-2017 表 1 漏了高速出入口 5 km 一条，写者据此误判原文没有；Burri 2019 的文字层只有页眉，已补做识别。此后凡判断“原文没有”都要看页图。

限制：

- 旧有 66 篇论文这次多数只重读了摘要、讨论、结论和被引用的段落，台账按选读登记。大部头标准和指南同样是选读，没有全读的章节逐份列在台账里。
- 20 项标准和 25 篇论文没有合法免费全文。部分法规取自政府网站转载件，现行状态没有在国家法律法规数据库逐条核验。
- 停牌单独放一个进口、环岛原位换大、净化升级后的出水、机场噪声范围等机制只有百科依据，须实机确认。
- 脚本常量没有改。已知差距：填埋场 1000 m 低于国标建议，机场没有专用缓冲键。复核时另列的两处（取水口不分上下游、诊所半径两个脚本不一致）随后已改，见变更日志。

# 道路线形与立交造型条款复核记录（2026-12-24，主会话整理）

来由：市长 2026-12-24 要求主干道不画折线、改用直线和弧线，立交不能直拉匝道通车就算完，并写进手册或角色文件。范围：01 册 §0、§3.2、§3.3、§4.1、§6–§9，10 册 §2.1，转换卡 7.1 三行，五个角色文件，两个技能文件。复核席只读，两轮；没有实机结果。

- 第一轮：半径下限与国标极限值打架、匝道只取一个车速档、10° 渐离与 3° 折角矛盾、折角算法漏报、8 m 对齐会画出折角、弧线接头使体检误报、预制立交出不了平面图，共 7 组，核实后全部改掉。
- 第二轮：误报认定过松等 5 条，已改。改后没有再请复核席看第三遍。
- 主会话实测：贝塞尔画法公式与 `city_plan.py` 的半径函数一致；按手册画的弧在接头处没有折角，按 8 m 对齐后出现 3.6° 折角；折角算法对 7 组正反例都判对；700 m 直路中间加一段弧，`ARTERIAL_INTERSECTION_SPACING_LOW` 由 0 条变 3 条。

遗留：`city_plan.py validate` 不查道路节点折角，`audit_road_hierarchy.py` 把只接两段主干路的节点算作路口，两处脚本都没有改，条款里写了人工做法。预制立交压在现有高速上、高速类道路加绿化没有实测。

# 首次实机验收问题整改复核记录（2026-12-24，主会话整理）

来由：市长 2026-12-24 要求盯住实机验收暴露的问题，逐条改手册、角色、脚本和桥。验收城市「特拉普」，候选桥 `0.9.0-searoc.5`，单城样本。153 条问题合并成 40 多个主题，处理结果见 `docs/acceptance-backlog.md`。复核席都只读；实机施工由验收会话做，本记录只引用它的回执。

| 环节 | 做法 | 结果 |
| --- | --- | --- |
| 手册、角色、技能 | 按验收记录的读数改，实测值标明单城样本 | 独立复核提 11 条，全部改完 |
| 执行器、校验、体检、采集脚本 | 四组分头实现，再由独立复核席实际运行应放行和应拦截的对照输入 | 提 23 条，成立的全部返修；统一复验代码意见 22 条都已改好，另有 2 条低级别文案也已改 |
| 主干路间距误报 | 用真实城市快照独立重算 | 告警由 158 条降到 4 条，两边一致 |
| 桥补丁 searoc.6 | 从基线重建同一棵树；编译 0 错 0 警告，回归通过 | 未装机，没有实机结果 |
| 匝道合流、分流口 | 用验收会话 74 组真预演标定界限；其中 71 组有结论 | 被拒的 39 组全部报出，通过的 32 组误报 8 组。独立复核提 15 条：坡地误报、对向匝道误报、施工条款写不清怎么执行等，都已改；口子旁几米又分出第三条匝道时会漏报，没有改；双车道匝道和匝道接主线不查，已在条款里写明 |
| 短暂停（`--brief`） | 市长 2026-12-24 批准缩短停顿。两组实现，各配独立复核，返修后统一复验，再对补改单独复核 | 第一轮 7 条、复验新提 2 条、补改复核 3 条（其中 2 条会误放），全部处理；补改的每处修复撤掉后，对应用例都会失败。只在离线假桥上验证，实机待试点 |
| 写回主仓库 | 施工锁释放、验收会话让出窗口后一次写入 | 分两批。第一批主仓库全量 677 项，跳过 1 项，其余全过；第二批（短暂停和匝道口修订）全量 724 项，跳过 1 项，其余全过 |

东原互通第一次改建失败，是离线校验 0 错误、游戏却拒绝的实例：两条匝道从接点起一高一低，路面互相切到。照实测规则加并排段后，37 段整批预演一次通过并建成，通车后观察到次日 10 点，新匝道没有排队。

遗留：执行器不会拆路，改建仍走零散工单；高密分区逐路口签字是否放宽待市长定；无桥岛屿能不能派服务车没有实机核实；换装 searoc.6 要等施工告一段落。
