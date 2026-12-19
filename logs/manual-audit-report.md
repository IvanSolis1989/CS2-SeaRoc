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
