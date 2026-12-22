---
name: cs2-plan-district
description: 新区开荒与全城总规：先查可建地块和地形约束，全城选案前完成景观骨架联审，按 System 2 会诊、TIA 施工前判定和审批分期实施。
---
# cs2-plan-district — 新区与全城总规 SOP

## 何时用
- 用户要求规划新区或全城，例如「开一片新区，先出方案再动工」「从空白地图规划全城」「给这座城市做一套新的整体布局」。

## 身份隔离与目录纪律
- 全流程绑定 `save_id`/`run_id`/`synthetic`/`revision`；`save_id` 取存档槽稳定 ID，禁止按城市名复用画像/模式/冷却。快照输入与 CLI 的 `--save-id`/`--run-id`/`--synthetic`/`--revision` 必须逐项一致，缺失或不一致硬阻断（`IDENTITY_*`）。`economy_mode` 画像按 `save_id`+`synthetic` 持久，跨 revision 复用不失效；`profile.revision` 仅记录最近一次确认，**不得因 `profile.revision` 与当前 `summary.revision` 不同而阻断**；current snapshot/summary/map/timeseries/decisions 必须同当前 revision，跨 revision 改动须新 run 全量重扫并归档旧 revision 时序。
- 正式 `logs/` 只放 `synthetic:false` 真机快照/审计/地图/台账/空间注册表，保持干净；离线 demo 一律隔离在 `logs/demo/`（`synthetic:true`），并显式提供完整 `save_id` 与 `run_id`（不得省略/占位/自动生成），不得混入正式 `logs/` 或真机时序。
- 身份缺失、不一致、`synthetic↔live` 混用，或时序出现外来 `save_id`/`synthetic` 行、匿名行，一律硬阻断，不进入会诊/审批/施工。
- 写入类脚本身份契约：`spatial_registry.py` 写子命令（`init`/`add-anchor`/`add-corridor`/`add-district`）与 `session_ledger.py` `record`/`init` 必须显式 `--save-id <save_id> --run-id <run_id> --revision <revision>`（正整数 ≥1），demo 用 `--synthetic=true`（同样完整 `run_id`），正式 live 写须 `--confirm-live`；已绑定身份切换须显式 `--reset`（清空旧状态后重绑），同 save 新 revision 须显式 `--reset` 或 `--accept-revision`，默认拒绝并保持文件不变；只读 `list`/`layers`/`check` 无需身份。`builder-ops` 工单锁 `python scripts/work_order_lock.py acquire --owner builder-ops --save-id <save_id> --run-id <run_id> --wo-id <wo_id> --synthetic false --revision <revision>` 必须含正整数 revision，锁记录 `owner/token/save_id/run_id/wo_id/synthetic/revision/pid/timestamp`，`release --token <token>`，`status` 只读，空闲无锁。
- [CS2-BRIDGE-GUARD] 桥接边界：非 builder-ops 不得直接 HTTP/socket/curl/Python/PowerShell/WebFetch 访问桥接；所有获授权 HTTP 只能经 `scripts/bridge_guard.py`（只读 GET 白名单仅限授权只读角色 snapshot-analyst/carto-visual-inspector；builder-ops 写 POST 必须持有效 `logs/work-order.lock` 且 token 匹配，并限制在 `bridge_guard.py` 已知 mutating paths）。桥接地址覆盖 `127.0.0.1:8642`、`localhost:8642`、`[::1]:8642`、`127.1:8642` 或 `CS2_BRIDGE_URL`；CS2 实时接口优先只经白名单 MCP 只读工具。此为协作式执行边界，不声称能阻止恶意任意代码，残余 OS 层风险另报；不是 OS 防火墙或隔离。

## 流程
1. 读 `logs/lessons-learned.md`；确认经济模式已锁定且身份/版本一致；snapshot-analyst 采数并跑 full 体检（明确现有人口为 0 且确无需求点 → `BOOTSTRAP`/NOT_APPLICABLE，仅表示覆盖检查处于冷启动；已有居民却无需求点或人口缺证 → `DATA_MISSING`、health_ok=false 阻断 build）。**仅 `--profile full` 且含全部 19 个 `FULL_REQUIRED_BLOCKS`（`state`、`city_overview`、`budget`、`demand`、`services`、`labor`、`roads`、`buildings`、`terrain`、`gridmaps`、`zoning`、`notifications`、`traffic`、`vehicles`、`road_graph`、`transit_stops`、`transit_lines`、`production`、`resources`）且计数元数据一致可给出施工放行 `build_allowed`；缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行；任一专项 `health_ok=false` 判 `STEP_HEALTH_FAIL`/`CITY_HEALTH_NOT_OK` 阻断 build；traffic/economy/utility/probe 只诊断，不得作施工依据。** run_id 统一口径：显式 `--run-id <run_id>` 严格只保留该 run_id 行；缺省不传 `--run-id` 时同 `save_id`+`synthetic` 多 run 历史全部参与斜率（summary/map/decisions 仍绑定当前 run_id；demo 仍须显式完整 `run_id`）。
   - 首轮 full 用当前 revision 的实测时序。若先跑诊断，补齐本轮适用指标后重跑 full 并读回摘要。零居民空图没有供电、供水或排污设施时，full 摘要输出 `build_scope=LIFELINES_FIRST` 和 `bootstrap_requirements`：总规照常选案，首期工单只含道路和所列生命线，完工后递增 revision 全量重扫，`build_scope=NORMAL` 后再批划区和建筑。首批划区的工单同批安排小学、中学、诊所、小公园和公交站，并按服务半径分散布点；居民入住后缺这些服务，体检按严重问题阻断。已有居民却缺生命线仍按严重问题阻断。
2. 选址与地形分级（`find_buildable_zone`）：
   - ≤6% 核心平地：常规密度/核心建设用地；
   - 6%–12% 等高线顺坡低密台地：仅低密台地/顺坡布局，禁止大开挖；
   - >12% 生态禁建护坡：不建设，保留生态与排水廊道。
   同时核对水域/污染栅格/保留走廊（`spatial-registry.json`）、污染源下风向（风向未知时人工提供源按 `max(基础缓冲,1000 m)`，污染源不可见保持 `UNOBSERVABLE_MANUAL_CHECK`）。正式快照候选按同 revision 人工叠合注册表走廊、污染热点和人工源证据，不向原始快照加键。边长按地形采样单元检查，区划另查 8 m 格与临街。核对 `z_layer`（相对地形抬升米数，非绝对海拔；`cs2_road_graph` start/end 含 x,y,z 按地形高差容差判定，跨层/超差/缺数据不硬贴标签；`check X Z --z-layer <层>` 必做跨层检查并报告同层/跨层冲突）。
3. 主控走 System 2 慢深思，两波会诊均含轨交局：
   - 第一波硬约束：road-network-agent + **traffic-control-agent** + **transit-rail-agent** + landuse-housing-agent + utilities-grid-agent；
   - 第二波按需专项：active-parking / freight-logistics / economy-fiscal / public-services / eco-resilience / urban-design-perf / industry-resources / tourism-leisure / public-safety / aviation-maritime，TOD/轨道加密时 transit-rail-agent 继续参与；输出 ≤20 行提案卡。
   - 全城总规在选案前完成景观联审。由 `urban-design-perf-agent` 按 `docs/manual/10-aesthetics-policy-perf.md` §2.1 牵头，`carto-visual-inspector` 核对同身份现状底图。主控按已核锚点交付至少两个基于同一底图的候选草图，标清滨水、绿廊、公园、广场、慢行连接和首期建设，区分现状保留、拟建与远期预留。候选图标「拟建／未施工」，随提案单列。
   - 对同一候选编号分别收齐 09 的生态/污染约束、12 的游憩/容量/养护和 03 的慢行/入口/过街意见。第 10 局合并差异、首期依赖和待核位置，图与联审齐备、首期关键依赖已核实再提交选案。缺图、意见缺失或关键路径依赖未确认的资产、DLC 或施工方式时，先补证或采用已核实的替代方案。
4. TIA 施工前判定。对口规划局按方案确定适用性和受影响路口，`snapshot-analyst` 按 `docs/tia-admission.md` 调用 `audit_city_systems.py --tia-only` 并交回执摘要。适用方案要求逐路口人工 v/c ≤0.85；其中高密住宅须同时通过完整街坊、人口增量与 0 人口冷启动上限。审批及接单都须与 full 体检核对同一工单、方案、存档身份和 revision。
   - 任一缺失、未人工确认（`UNOBSERVABLE_MANUAL_CHECK`）或超限即 DENY；脚本事后 `max(1200,20%)` / `max(2400,35%)` 搬家潮告警不是准入绿灯。
   - `run_audit.py --manual-check-confirm METRIC` 仅用于逐项人工查面板后标记对应 blind observability，不可用 `all`/通配批量清空，`synthetic` 不自动豁免，且**不可覆盖 TIA 拒绝（`TIA_ADMISSION_BLOCKED`）、T1/breached、身份阻断**；TIA 的 v/c 人工证明须按施工前判定单独留证。严禁为凑绿灯批量确认。
5. 人类市长审批：全城或新片区总规、拆改、滨水/绿地/留白、水坝海岸/地形平整必须暂停并给至少 2 个备选。全城总规须随案核对已联审的景观骨架图及首期范围。适用 TIA 的方案通过施工前判定后才可批准施工。选案后的景观施工按批准工单与已核实工具能力分期，需人工操作的步骤在工单中标明。
6. 批准后：先取工单锁 `python scripts/work_order_lock.py acquire --owner builder-ops --save-id <save_id> --run-id <run_id> --wo-id <wo_id> --synthetic false --revision <revision>`（`revision` 正整数 ≥1；释放 `python scripts/work_order_lock.py release --token <token>`；查询 `python scripts/work_order_lock.py status`；锁字段 `owner/token/save_id/run_id/wo_id/synthetic/revision/pid/timestamp`）→ Phase A 铺路网并回读真实 `road_id`/路肩坐标验收 → Phase B 再挂建筑与划区；5 槽滚动基准档；桥未提供曲线控制点、`road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`（start/end 含 x,y,z 不是缺 y）时曲线/噪声/穿区不得以弦线绿灯，必须人工截图复核并单独 `--manual-check-confirm road_centerline_geometry`（不能由其它指标清单替代）；施工后复测 KPI、更新台账/空间注册表（写入须 `--save-id`/`--run-id`/`--revision <正整数>`）/地图/驾驶舱（`render_dashboard.py` 即使仅画像 profile-only 也必须显式完整 `--save-id`/`--run-id`/`--synthetic`/`--revision`，不得省略 run_id；economy_mode 画像按 `save_id`+`synthetic` 持久，跨 run/revision 复用不因 `profile.run_id`/`profile.revision` 不同失效）。人工修改/施工后递增 `revision`，按新 `save_id`/`run_id`/`synthetic`/`revision` 全量重扫，旧 revision 审计/地图/空间项作废。
7. 时序记录新轨交/立交干预（冷却 3 月）或学校（冷却 6 月），冷却期只观察；T1 存亡红线输出 `T1_REDLINE_OVERRIDE` 立即处置。时序行必须带 `save_id`/`run_id`/`synthetic` 与当前 `revision`，外来/匿名/异 revision 行硬阻断（缺省多 run 历史参与斜率、显式 `--run-id` 才单 run 切片）；demo 行同样完整 `run_id` 且只写 `logs/demo/`；跨 revision 时旧 revision 时序行归档，不混入当前 revision。

## 验收

- 全城总规选案记录须能读回各候选的同底图景观骨架图、09/12/03 联审结果和首期范围。景观工单完工后，另留同视点复拍、实际资产、入口及步道接通证据；设施使用与养护按适用面板核验。
- 身份一致且正式 `logs/` 无 demo 污染；输入与 CLI 身份/版本一致、demo 有完整 `run_id`、显式 run_id 严格单 run 与缺省多 run 历史口径一致、外来/匿名/异 revision 时序行被硬阻断；仅 `full` 且 19 个 `FULL_REQUIRED_BLOCKS` 齐全可给 `build_allowed`，缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行、专项 `health_ok=false` 阻断 build；`service_coverage` 确认零居民且无需求点才是 BOOTSTRAP；已有居民却无需求点或人口缺证为 DATA_MISSING 且未放行；工单锁含正整数 revision 字段且命令完整；模式已锁定；地块分级与禁建红线有证据；人类审批记录在案；TIA `tia_admission` 施工前判定有 v/c 人工证明；先路后楼两阶段回执；几何保真待复核项已人工截图确认并单独确认 `road_centerline_geometry`；跨 run/revision 画像持久、profile revision 不误阻断、profile-only dashboard 带完整 run_id；盲区均标 `UNOBSERVABLE_MANUAL_CHECK`，任何 `MANUAL_CONFIRMED` 均有逐项面板证据且未覆盖 T1/TIA/身份门禁。
