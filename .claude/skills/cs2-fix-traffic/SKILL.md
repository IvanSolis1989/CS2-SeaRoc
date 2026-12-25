---
name: cs2-fix-traffic
description: 立体治堵闭环：先体检定位拥堵，按客货分离→立体分流→停车拦截→公交分流→路口渠化分层治理，先慢深思再原子施工与复测。
---
# cs2-fix-traffic — 立体治堵闭环 SOP

## 何时用
- 用户说"堵得不行，帮我治堵""这个路口/主干道老是排队""把通勤理顺"。
- 用户要求确认“是不是这项改动带来的改善”、从同一基准复测或做配对回放时，使用 `docs/traffic-replay-template.md`。单次交通审计仍用于定位问题。

## 流程
1. 先读 `logs/lessons-learned.md` 热生效教训；snapshot-analyst 采数并运行交通套餐（`SUITES["traffic"]` = schema + mode + road_hierarchy + multimodal_transit + forecast），确认模式已锁定与 `save_id`/`run_id`/`synthetic`/`revision` 输入和 CLI 一致（缺失或不一致硬阻断 `IDENTITY_*`）。
   - 交通套餐**只诊断**，`traffic`/`economy`/`utility`/`probe` 均不得产出施工放行 `build_allowed`；如需施工门禁结论，明确改用 `--profile full`（`economy` = city_growth + city_systems + forecast / `utility` = buildable + service_coverage + city_systems + forecast 亦仅作专项诊断）。**仅 `--profile full` 且快照含全部 19 个 `FULL_REQUIRED_BLOCKS`（`state`、`city_overview`、`budget`、`demand`、`services`、`labor`、`roads`、`buildings`、`terrain`、`gridmaps`、`zoning`、`notifications`、`traffic`、`vehicles`、`road_graph`、`transit_stops`、`transit_lines`、`production`、`resources`）且计数元数据一致可输出放行；缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE`，任一专项 `health_ok=false` 判 `STEP_HEALTH_FAIL`/`CITY_HEALTH_NOT_OK` 阻断 build；`service_coverage` 仅确认零居民且无需求点为 BOOTSTRAP；有居民却无需求点或人口缺证为 DATA_MISSING 并阻断。**
   - 趋势口径：`run_audit.py`/`forecast_trends.py` **显式 `--run-id <run_id>` 时严格只保留该 run_id 行；缺省不传 `--run-id` 时同 `save_id`+`synthetic` 的多 run 历史行全部参与斜率**（summary/map_receipt/decisions 仍绑定当前 `run_id`）；时序出现外来 `save_id`/`synthetic` 行、匿名行或与当前 `revision` 不一致行一律硬阻断，不得静默过滤放行；demo 也须显式完整 `run_id`。`economy_mode` 画像跨 revision 持久、`profile.revision` 仅最近确认（不得因与 summary revision 不同而阻断），但 current snapshot/summary/map/timeseries/decisions 必须同当前 revision，跨 revision 改动须新 run 全量重扫并归档旧时序。
   - full 体检因路网红灯不放行时，看摘要的 `traffic_fix`：它列出红灯、位置和处理方向。`traffic_fix_allowed=true` 时，会诊出方案后由市长逐单批准，可以在红灯下施工，不必等 `build_allowed=true`。市长在面板上认定的堵点，用 `--manual-check-abnormal traffic_v_c_queue_lanes_speed` 登记后同样进清单。其他门禁（身份、模式、盲区、TIA）照旧要过，不得划区，财政红灯时暂缓。总规里要修的路排在后面分期时，把它加进已完成的一期再报批；拆路、改路和路口控制走零散治堵单。
   - 盲区（v/c、排队米数、日客流等）只能人工逐项查看游戏面板后，才可精确传 `--manual-check-confirm METRIC`（可重复、禁止 `all`/通配、`synthetic` 不自动豁免）；不得为凑绿灯批量清空，且不可覆盖 T1/breached/身份阻断/TIA 拒绝。若 `road_centerline_geometry=ENDPOINTS_ONLY`，必须人工截图复核后单独 `--manual-check-confirm road_centerline_geometry`，不能由其它指标清单替代。
2. 按优先级逐层排查，禁止无脑拓宽或盲加匝道：
   客货分离 → 立体人车分流/三维分层（`z_layer` 为**相对地形抬升米数**，非绝对海拔；`cs2_road_graph` start/end 含 x,y,z，按地形高差容差判定，跨层/超差/缺数据标 `AMBIGUOUS_LAYER`/`OUT_OF_TOLERANCE`/`UNKNOWN`，不硬贴标签：+20m/+10m 跨水桥与高架、0m 地面超街区/轻轨、-10m 地下连廊/环道、-20m 常规地铁、-30m 快轨/货运隧道）→ 停车/P+R 拦截 → 轨交与接驳分流 → 路口渠化与立交优化。新建或改线的干路、匝道和跨线桥同样按 `docs/manual/01-highway-and-grid.md` §3.2、§3.3 成形：弧线顺接，不画折线，不直拉一条匝道接通了事。
   - 判读按 `docs/manual/15-traffic-control-and-lanes.md` §2.5：瓶颈表和表外长排队都看；低而稳的流畅度不当拥堵；迁入潮中的堵点先停划区观察。
   - 开工前在提案卡写定验收指标、复测时段和通过线，附目标堵点的车流来源和新路能分走哪股；开工后改口径须市长批准。
   - 同一堵点持续且平面分流用过，可升级到地铁、轻轨、高架、下穿，触发与门禁见 `docs/manual/01-highway-and-grid.md` §4.3。改建立交或主干路先出新旧对比图给市长，点头后一次一座。
3. 涉及既有主干路/立交/滨水/拆改现有设施/新总规，主控先暂停并给人类市长 2 个备选；不拆设施（自长建筑可拆）、无既有主干路/立交/滨水/绿地改动的低风险微调走 System 1 快反射直达施工；新增/改造轨交、立交、跨河桥隧、主干路或高密住宅/大型公建走 System 2 稀疏会诊（road-network + transit-rail + active-parking，按需 freight）。
4. 时序上记录本次干预（道路、桥梁、立交用 `road_grade`，轨道和公交用 `transit_grade`，都冷却 3 月；`tax_fare` 2 月），冷却期内只观察，不因短期阵痛反复回滚；T1 存亡红线输出 `T1_REDLINE_OVERRIDE` 立即处置。
   - 交通改造合并高密住宅、地标、枢纽或商业加密时，按 `docs/tia-admission.md` 在审批前取得同一方案的 TIA 回执，由 `builder-ops` 在接单时核对。
5. 施工由 builder-ops 唯一执行（红灯下的治堵单先核对市长批准，写明 `codes`、准修的位置和操作、批准人与依据；一份摘要只做一单，完工后 revision 加一重采 full 体检，确认红灯消除、没有转移到邻近路口，再定下一单）：先取原子工单锁 `python scripts/work_order_lock.py acquire --owner builder-ops --save-id <save_id> --run-id <run_id> --wo-id <wo_id> --synthetic false --revision <revision>`（锁字段 `owner/token/save_id/run_id/wo_id/synthetic/revision/pid/timestamp`，`revision` 必须为正整数 ≥1，缺失/非法拒绝；释放 `python scripts/work_order_lock.py release --token <token>`，查询 `python scripts/work_order_lock.py status`，空闲无锁，桥接写 POST 同样校验 revision）；先路后楼两阶段（Phase A 铺路验收并回读真实 `road_id`/路肩坐标 → Phase B 再挂建筑/划区），5 槽滚动基准档 `pre_wo_slot_1..5`；正式 `logs/` 只写真机 `synthetic:false` 产物，demo 隔离在 `logs/demo/` 且显式完整 `save_id`/`run_id`/`synthetic:true`。工具边界：[CS2-BRIDGE-GUARD] 非 builder-ops 不得直接 HTTP/socket/curl/Python/PowerShell/WebFetch 访问桥接；所有获授权 HTTP 只能经 `scripts/bridge_guard.py`（只读 GET 白名单仅限授权只读角色 snapshot-analyst/carto-visual-inspector；builder-ops 写 POST 必须持有效 `logs/work-order.lock`（owner/token/save_id/run_id/wo_id/synthetic/revision 完整且 token 匹配）并限制在已知 mutating paths）；桥接地址覆盖 `127.0.0.1:8642`、`localhost:8642`、`[::1]:8642`、`127.1:8642` 或 `CS2_BRIDGE_URL`；CS2 实时接口优先只经白名单 MCP。此为协作式执行边界，不声称能阻止恶意任意代码，残余 OS 层风险另报；不是 OS 防火墙或隔离。
6. 复测 KPI（flowPercent/bottlenecks/deadlocks/公交 usage 等），更新 `logs/city-log.md` 与空间注册表（写入须 `--save-id`/`--run-id`/`--revision <正整数>`，demo 加 `--synthetic=true`，正式写加 `--confirm-live`，切换身份用 `--reset`，同 save 新 revision 用 `--reset` 或 `--accept-revision`；`check X Z --z-layer <层>` 须做跨层检查并报告同层/跨层冲突），刷新地图与驾驶舱（`render_dashboard.py` 即使仅画像 profile-only 也必须显式完整 `--save-id`/`--run-id`/`--synthetic`/`--revision`，不得省略 run_id；economy_mode 画像按 `save_id`+`synthetic` 持久，跨 run/revision 复用不因 `profile.run_id` 或 `profile.revision` 不同失效/阻断）。道路中心线仅端点（`road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`，仅缺曲线控制点 b/c，不是缺 y）时，曲线/噪声/穿区判断不得以弦线绿灯，必须人工截图复核并单独确认 `road_centerline_geometry`；人工改动后递增 `revision`，按新 `save_id`/`run_id`/`synthetic`/`revision` 全量重扫并作废旧 revision 空间项。

## 同基准对照验收
1. 选定对照时，在批准前用 `docs/traffic-replay-template.md` 登记冻结基准档、允许的一项改动、对象与对照范围、共同游戏日期及窗口、主指标和护栏。测试分支的真实操作仍按上述流程核对模式、审批、健康证据和唯一写锁。
2. 每支从经核实的同一基准恢复，A1/A2 原样运行，B1 仅执行已获准的一项。同一游戏窗口复测原堵点、下游及替代接入。每支的身份、配置回读、实际生效证据、样本和案例回执归入案例目录；正式台账、空间注册表和驾驶舱按第 6 步处理已获批准的正式工程。
3. 主控先审可比性、改动是否实际生效和是否向下游转移，再审原样波动与 B 的差值。随机种子及独立重复未证实时按描述性结果判读。结束或停试后由市长恢复并确认预定安全状态。正式存档采用另按批准工单与适用冷却处理。
## 验收
- 新路满 1 游戏日起评，同一时刻且包含原问题时段，否则记“待复测”；绝对量和按含迁入中人口归一的量都报。撤灯或换控制方式一次一个路口，复原用 `default`。
- 施工前后 KPI 对照有证据；仅 `full` 且 19 个 `FULL_REQUIRED_BLOCKS` 齐全可给 `build_allowed`，缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE`、专项 `health_ok=false` 阻断 build，未被其它套餐替代；`service_coverage` 确认零居民且无需求点为 BOOTSTRAP；已有居民却无需求点或人口缺证为 DATA_MISSING 且未放行；工单锁命令含正整数 `--revision` 且字段完整；无盲区假绿灯，任何 `--manual-check-confirm` 均有逐项人工面板证据且无批量通配；几何保真为 `ENDPOINTS_ONLY/UNOBSERVABLE` 的项已人工截图复核并单独确认 `road_centerline_geometry`；输入与 CLI 身份/版本一致、demo 有完整 `run_id`、显式 run_id 严格单 run 与缺省多 run 历史口径未矛盾、外来/匿名/异 revision 时序行被硬阻断、跨 run/revision 画像持久且 profile revision 不误阻断、profile-only dashboard 也带完整 run_id；失败熔断 ≤2 次；城市台账已追加；身份与 demo/正式目录未混用。
