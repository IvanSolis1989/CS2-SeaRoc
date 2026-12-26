---
name: cs2-city-checkup
description: 全城只读体检：一键采集/校验/全套体检/时序前馈/出 2D 审计图/刷新市长驾驶舱，identity 隔离与 TIA 施工前判定，不改动城市。
---
# cs2-city-checkup — 全城只读体检 SOP

## 何时用
- 用户说"给城市做个全面体检""看看哪里堵/哪里缺服务/财政稳不稳""出一张审计图和驾驶舱"。
- 定期巡检、施工后复测、加载新存档后的基线体检。

## 身份隔离与目录纪律
- 每轮采数/审计/报告绑定同一组 `save_id`/`run_id`/`synthetic`/`revision`；`save_id` 按存档槽稳定 ID，禁止按城市名复用画像。快照输入与 CLI 的 `--save-id`/`--run-id`/`--synthetic`/`--revision` 必须逐项一致，缺失或不一致硬阻断（`IDENTITY_*`）。
- 正式 `logs/`（`logs/save-profile.json`、`logs/snapshot/`、`logs/metrics/timeseries.jsonl`、`logs/maps/`、`logs/dashboard.html`、`logs/spatial-registry.json`）只允许 `synthetic:false` 真机产物，保持干净。
- 离线 demo 必须隔离在 `logs/demo/`（`synthetic:true` 独立命名空间），并显式提供完整 `save_id` 与 `run_id`（不得省略/占位/自动生成）；demo 产物不得写入正式 `logs/`，不得混入真机时序/画像/工单/驾驶舱。
- 身份缺失、任一身份/版本字段不一致、`synthetic↔live` 混用，或时序文件出现外来 `save_id`/`synthetic` 行、缺少身份字段的匿名行，一律硬阻断（`IDENTITY_BLOCKED`/`TIMESERIES_IDENTITY_UNKNOWN`），不出绿灯报告。
- 版本与画像政策：`economy_mode` 画像按 `save_id`+`synthetic` 持久，跨 revision 复用不失效；`profile.revision` 仅记录最近一次确认时的 revision，**不得因 `profile.revision` 与当前 `summary.revision` 不同而阻断**；current snapshot/audit_summary/map_receipt/timeseries/decisions 必须同当前 revision，跨 revision 改动须新 run 全量重扫、归档旧 revision 时序，旧产物不得接力。
- [CS2-BRIDGE-GUARD] 桥接边界：非 builder-ops 不得直接 HTTP/socket/curl/Python/PowerShell/WebFetch 访问桥接；所有获授权 HTTP 只能经 `scripts/bridge_guard.py`（只读 GET 白名单仅限授权只读角色 snapshot-analyst/carto-visual-inspector；builder-ops 写 POST 必须持有效 `logs/work-order.lock` 且 token 匹配，并限制在 `bridge_guard.py` 已知 mutating paths）。桥接地址覆盖 `127.0.0.1:8642`、`localhost:8642`、`[::1]:8642`、`127.1:8642` 或 `CS2_BRIDGE_URL`；CS2 实时接口优先只经白名单 MCP 只读工具。此为协作式执行边界，不声称能阻止恶意任意代码，残余 OS 层风险另报；不是 OS 防火墙或隔离。

## 流程
1. 主控用自然语言确认范围与城市（如"做一次全城体检，重点看交通和财政"），不要求用户提供脚本名。
2. 已锁定存档且有工单锁时，由 `builder-ops` 用 `capture_snapshot.py --brief` 短暂停采集，不必请市长暂停；否则请市长暂停游戏后，snapshot-analyst 用 `python scripts/capture_snapshot.py --save-id <save_id> --run-id <run_id> --revision <revision>` 采集源码对齐快照，由脚本分块取全、核对总数并落盘。full 必须含全部 19 个 `FULL_REQUIRED_BLOCKS`（`state`、`city_overview`、`budget`、`demand`、`services`、`labor`、`roads`、`buildings`、`terrain`、`gridmaps`、`zoning`、`notifications`、`traffic`、`vehicles`、`road_graph`、`transit_stops`、`transit_lines`、`production`、`resources`），各 limit-list 块 `totalMatches`/`returned`/数组长度一致、`road_graph.roadsMatched`=`len(roads)`；同一稳定采集窗口须用无范围筛选的 `traffic.area:null`、`traffic.roadsInArea` 核对图中不重复公路段总数。单图半径或返回量无法覆盖全域时只作诊断。快照仍须声明 `coverage={scope:"full",complete:true}`（**仅是范围声明，缺块/自报 full → `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行**）；携带 `save_id`/`run_id`/`synthetic:false`/`revision` 存 `logs/snapshot/raw_*.json`，并与 CLI 参数一致。
3. 采集完整后先用 `python scripts/record_metrics.py --input logs/snapshot/raw_latest.json` 登记本轮时序，再跑 full；脚本负责归档旧 revision 行并转记未满的冷却。手工补充时追加带 `save_id`/`run_id`/`synthetic` 身份与当前 `revision`、`interventions` 的本轮指标，demo 行同样带完整 `run_id` 且只写 `logs/demo/metrics/timeseries.jsonl`；时序出现缺少身份的匿名行、外来 `save_id`/`synthetic` 行或与当前 `revision` 不一致的行必须硬阻断并先修正/归档来源，不得静默过滤后放行。`service_coverage` 无需求点口径：现有人口明确为 0 且确无需求点 → `BOOTSTRAP`（NOT_APPLICABLE，仅冷启动基线，不伪造 100% 覆盖）；已有居民却无需求点，或人口字段缺失、无效 → `DATA_MISSING`（health_ok=false）阻断 build。跨 revision 依据原始回执登记仍生效的干预及原游戏日期。先补齐有效时序再形成施工用 full 摘要；若已先跑诊断，写入本轮真实样本后重跑 full 并读回摘要。没有适用指标时保留 NO_DATA，确认 mode=unlimited 时现金只作绩效。检查 `IN_COOLDOWN` 与 `T1_REDLINE_OVERRIDE`（T1 存亡红线立即处置）。
4. 运行一键体检 `python scripts/run_audit.py --profile full --input <raw.json> --save-id <save_id> --synthetic false --revision <revision> --state-profile logs/save-profile.json --timeseries logs/metrics/timeseries.jsonl`（交通/经济/市政/探测可分别用 traffic/economy/utility/probe；套餐步骤以 `SUITES` 为准：traffic 不含 city_systems）。**仅 `full` 且 `FULL_REQUIRED_BLOCKS` 齐全可输出施工放行语义的 `build_allowed`；traffic/economy/utility/probe 只诊断，不得产出 `build_allowed=true` 或作为施工依据；缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE`，任一专项 `health_ok=false`（含 `service_coverage` DATA_MISSING）判 `STEP_HEALTH_FAIL`/`CITY_HEALTH_NOT_OK` 阻断 build。** 产出 `logs/snapshot/audit_*.json` 与总索引 `logs/snapshot/audit_summary.json`。**run_id 统一口径：显式 `--run-id <run_id>` 严格只过滤该 run_id 行；缺省不传 `--run-id` 时用快照的 `run_id` 绑定当前回执，同 `save_id`+`synthetic`+revision 的多 run 历史行参与斜率；summary/map_receipt/decisions 仍绑定当前 run_id**（demo 仍必须显式完整 `run_id`）。
5. 快照带 `city_facts` 且对应分区已按当前游戏和桥版本对过表时，该盲区输出 `BRIDGE_OBSERVED` 并附读数，不用再确认；没对过表的先按 `cs2-live-probe` 对表登记，登记后重跑第 3 步和第 4 步，因为指标口径变了。其余盲区必须保持 `UNOBSERVABLE_MANUAL_CHECK` 并附人工面板提示；只有人类逐项核验且证据表明通过后，才可对当前 blind ID 精确传 `--manual-check-confirm METRIC`（可重复、一次一个，如 `--manual-check-confirm traffic_v_c_queue_lanes_speed`），使该项标 `MANUAL_CONFIRMED`。施工审批和接单须核对同一存档身份、日期、范围、读数单位或所见、证据引用和判定；异常、证据不足或仅标记均停工。看过面板确认异常的，用 `--manual-check-abnormal METRIC[:类别]` 登记，不传确认参数。禁止 `all`/`*`/通配；`synthetic` 不自动豁免；未列出的盲区仍阻断；`--manual-check-confirm` 不可覆盖 T1/breached/身份阻断/TIA 拒绝。**严禁为凑绿灯批量清空盲区或未经面板核对编造确认。** 当 `road_centerline_geometry=ENDPOINTS_ONLY` 时，必须人工截图复核后单独传 `--manual-check-confirm road_centerline_geometry`，不能由 v/c、冬季峰值等其它指标清单替代或顺带清除。
6. 若存在 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`（仅缺曲线控制点 b/c，start/end 含 x,y,z，不是缺 y），曲线几何/穿区判断不得以弦线绿灯，必须交人工截图复核并在图/回执中标注待复核，同时逐项确认 `road_centerline_geometry`。
7. 唤醒 carto-visual-inspector 生成 2D 审计图到 `logs/maps/`，再刷新 `logs/dashboard.html`（`render_dashboard.py` 即使仅画像 profile-only 也必须显式完整 `--save-id`/`--run-id`/`--synthetic`/`--revision`，不得省略 `run_id`）；刷新前核对 summary/map_receipt/decisions 属于当前 `save_id`/`run_id`/`synthetic` 且与当前 `revision` 一致；时序行须身份完整且同 `save_id`+`synthetic`+当前 `revision`，缺省保留多 run 历史参与斜率、显式 `--run-id` 仅作 forecast 单 run 切片。**economy_mode 画像按 `save_id`+`synthetic` 持久，跨 run/revision 复用不得因 `profile.run_id` 或 `profile.revision` 与当前不同而失效/阻断。**
8. 主控只读总索引与图，向用户汇报（把严重问题分成可补、可治堵、暂缓、补不了四类，附原因和位置；`gap_fill_allowed`、`traffic_fix_allowed` 不是批准，也不放行划区）：模式、问题总数/严重度、Top5、盲区（`UNOBSERVABLE_MANUAL_CHECK` + 人工面板提示）、已人工确认指标清单（`manual_confirmed_metrics` 及面板证据）、建议唤醒的规划局。`policy_warnings` 有 `SERVICE_COVERAGE_DOWNGRADED` 时，照原文报代理覆盖率、偏远位置和游戏读数（08 册 §4.2），不说成覆盖达标。

## 告警图标和读数提醒
- 游戏挂的告警图标按类别合并成 `GAME_ICON_*`，带数量、对象和位置：缺电 `NO_POWER`、缺水或污水不通 `NO_WATER` 为 high，其余（毁损、未接线、污染、缺接入、缺燃料、买原料运费过高、缺客户等）为 medium，认不出的归 `GAME_ICON_OTHER`。照结论里的处置做，位置不全时到画面里点开图标核对；升级中不算，红灯和垃圾读数已经报过的不重复列。
- `GAME_ICONS_UNCHECKED` 是快照没有图标清单；`CITY_READINGS_UNCHECKED` 点名哪些读数缺了。两者都是没有检查，不是没问题。
- 这类结论和各分册的新提醒不解除盲区、不放行施工。注明“分区未对表”的读数，动工前到面板核一遍。指标为 null 也是没查过，不按 0 汇报。

## TIA 施工前判定（体检不替代门禁）
- 体检/审计只提供证据，不替代施工前 `tia_admission` 判定。
- 对口规划局先判 TIA 适用性。所有适用方案须逐路口取得同口径的人工 v/c 证据且 ≤0.85，拿不到时用市长签字的路口通畅核实。含高密住宅才核 ≤2 完整街坊及 10% 警戒、15% 上限，零人口按项目初始上限。缺所需证据或超限即 DENY；事后搬家潮告警独立。
- `--manual-check-confirm` 只改 observability 的盲区确认状态，不能替代或覆盖 `tia_admission` 判定；TIA 拒绝（`TIA_ADMISSION_BLOCKED`）必须由施工前 TIA 门禁解除。

## 验收
- `audit_summary.json` 全部步骤有状态；仅 `full` 且 19 个 `FULL_REQUIRED_BLOCKS` 齐全可给出 `build_allowed`，缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行，traffic/economy/utility/probe 未被当作施工放行，专项 `health_ok=false` 已阻断 build；`service_coverage` 确认 0 居民且无需求点才 BOOTSTRAP；已有居民却无需求点或人口缺证为 DATA_MISSING 且未放行；盲区未被当成 0/绿灯，任何 `MANUAL_CONFIRMED` 均有逐项人工面板证据且无批量通配；`ENDPOINTS_ONLY` 已单独确认 `road_centerline_geometry`（未被其它指标清单替代）；显式 `--run-id` 严格单 run、缺省同 save_id+synthetic 多 run 历史口径已说明且 summary/map/decisions 绑定当前 run_id；外来/匿名/异 revision 时序行已硬阻断；输入与 CLI 身份/版本一致且 demo 有完整 `run_id`；economy_mode 画像跨 run/revision 持久，不因 profile.revision 与 summary revision 不同而阻断；地图与 dashboard 已刷新且 profile-only 也带完整 run_id；主控未直接读原始 JSON；正式 `logs/` 无 demo 污染。
