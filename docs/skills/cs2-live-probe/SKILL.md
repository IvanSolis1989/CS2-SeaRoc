---
name: cs2-live-probe
description: 进游戏首次只读对表：未锁定存档前先做只读探测、身份绑定、源码能力对表与人工面板确认，含 BRIDGE_OFFLINE 纯截图参谋降级，不施工、不写档。
---
# cs2-live-probe — 首次进游戏只读对表 SOP

## 何时用
- 刚进入/切换到一个存档，尚未确认 finite/unlimited 与解锁状态；
- 首次接入真机或需要确认真实 CS2MCP 返回是否与源码对齐，排查字段漂移；
- CS2MCP 桥接失联，需要 `BRIDGE_OFFLINE` 纯截图参谋降级。

## 硬边界
- 只读：snapshot-analyst 只调用只读工具；禁止调用任何施工/设置/存档写工具。
- 不改档、不加速、不关弹窗；模式未锁定前不派发任何建设类子 Agent。
- `BRIDGE_OFFLINE` 期间：禁止 `builder-ops` 施工，禁止追加 `logs/metrics/timeseries.jsonl`，禁止复用旧 `audit_*.json`/旧快照/旧地图当现状，禁止伪造替代 JSON。
- [CS2-BRIDGE-GUARD] 桥接边界：非 builder-ops 不得直接 HTTP/socket/curl/Python/PowerShell/WebFetch 访问桥接；所有获授权 HTTP 只能经 `scripts/bridge_guard.py`（只读 GET 白名单仅限授权只读角色 snapshot-analyst/carto-visual-inspector；builder-ops 写 POST 必须持有效 `logs/work-order.lock` 且 token 匹配，并限制在 `bridge_guard.py` 已知 mutating paths）。桥接地址覆盖 `127.0.0.1:8642`、`localhost:8642`、`[::1]:8642`、`127.1:8642` 或 `CS2_BRIDGE_URL`；CS2 实时只读优先只经白名单 MCP 工具。此为协作式执行边界，不声称能阻止恶意任意代码，残余 OS 层风险另报；不是 OS 防火墙或隔离。
- 探测套餐 `probe` 只诊断（schema+mode），永远不产生 `build_allowed` 或 `gap_fill_allowed`；仅 `--profile full` 可输出施工门禁语义的 `build_allowed`，traffic/economy/utility/probe 均只诊断。

## 身份契约（首次进入必须显式确认识别）
- 每次采数/确认识别 `save_id`（存档槽稳定 ID，禁止用城市显示名代替）、`run_id`（本轮采集/审计唯一 ID；demo 也必须显式完整值，不得省略/占位/自动生成）、`synthetic`（真机 `false`，仅显式离线 demo 为 `true`）、`revision`（人工修改或施工后递增）。快照输入与 CLI 的 `--save-id`/`--run-id`/`--synthetic`/`--revision` 必须逐项一致，缺失或不一致硬阻断（`IDENTITY_*`）。
- 首次确认真机：`save_id` 缺失/歧义或与画像不一致 → `UNOBSERVABLE_MANUAL_CHECK`，由人类市长确认存档身份后写入 `logs/save-profile.json`；禁止按同名城市继承旧模式/冷却/地图。`economy_mode` 画像按 `save_id`+`synthetic` 持久，`run_id` 记确认轮次，跨 run 复用不因 `profile.run_id` 不同而失效，**跨 revision 复用不失效**；`profile.revision` 仅记录最近一次确认时的 revision，**不得因 `profile.revision` 与当前 `summary.revision` 不同而阻断**；current snapshot/audit_summary/map_receipt/timeseries/decisions 必须同当前 revision，跨 revision 改动须新 run 全量重扫并归档旧 revision 时序。切换真机存档必须重新人工确认。
- 正式 `logs/` 只放 `synthetic:false` 真机产物；离线 demo 统一放 `logs/demo/`（`synthetic:true`），两套身份不得混用；缺失、不一致、`synthetic↔live` 混用，或时序出现外来 `save_id`/`synthetic` 行与匿名行一律硬阻断。
- 写入类脚本身份契约：`spatial_registry.py` 的写子命令（`init`/`add-anchor`/`add-corridor`/`add-district`）与 `session_ledger.py` 的 `record`/`init` 必须显式 `--save-id <save_id> --run-id <run_id> --revision <revision>`（revision 正整数 ≥1），demo 用 `--synthetic=true`（同样完整 `run_id`），正式 live 写必须 `--confirm-live`（否则 fail closed）；已绑定身份切换须显式 `--reset`（清空旧状态后重绑），同 save 新 revision 须显式 `--reset` 或 `--accept-revision`，默认拒绝并保持文件不变；只读 `list`/`layers`/`check` 无需身份。`builder-ops` 工单锁 `scripts/work_order_lock.py acquire --owner builder-ops --save-id <save_id> --run-id <run_id> --wo-id <wo_id> --synthetic false --revision <revision>` 必须携带正整数 revision，锁记录 `owner/token/save_id/run_id/wo_id/synthetic/revision/pid/timestamp`，`release --token <token>`，`status` 只读，空闲不得留锁。

## 流程
1. 主控先用自然语言确认目标（例如"先看看这个存档现在什么状态、能不能按规划院流程开工"），不要求用户写脚本名。
   - 存档前先查有没有缺资产：看游戏的 `CS2MCP.log` 和 `Player.log` 有无认不出的预制件编号，或读建筑清单时整个端点报错。有缺失就停下告诉市长：这时另存或存基准档，会把缺失包的分区清掉，以后补装也回不来；先由市长装齐资产包再读原档。验收用城市只用原版资产。
   - 设置里 `usedMods` 有 Anarchy 时，桥读不出它有没有生效。施工前先预演一段必然违规的路，应被拒绝；没被拒绝就请市长关掉再施工。
   - 市长不在或不想手动暂停时，由主控派 `builder-ops` 持锁用 `capture_snapshot.py --brief` 采集：自己停下，采完恢复原来的速度。
2. 请市长在游戏里暂停（刚读档时先放开时间约 40 秒再暂停）。snapshot-analyst 运行 `python scripts/capture_snapshot.py --save-id <save_id> --run-id <run_id> --revision <revision>` 只读采集整城，产出 `logs/snapshot/raw_latest.json` 和带时间戳的存档；回执 `CAPTURED_INCOMPLETE` 时按 `problems` 处理后重采，不手工补块。
   - 回执 `city_facts:true` 时，本轮快照带有游戏信息面板的数字。该「游戏版本 + 桥版本」尚未对表时，回执 `panel_readings:true` 就先跑 `python scripts/city_facts.py reconcile --input logs/snapshot/raw_latest.json --out logs/snapshot/facts-check.md --evidence-out logs/snapshot/facts-check.json` 自动对账，整区一致的经市长同意后用 `confirm-batch` 一次登记，其余只请市长看清单里剩下的行；没有这项读数时，用 `python scripts/city_facts.py table --input logs/snapshot/raw_latest.json --out logs/snapshot/facts-table.md` 生成对表清单，保持暂停，请市长在一座各方面都有实际数据的城市里逐项比对，一致的分区用 `python scripts/city_facts.py confirm --input logs/snapshot/raw_latest.json --section <分区> --checked-by <核对人> --evidence <截图或清单位置>` 登记。登记后同版本快照的对应盲区自动解除；版本变化后登记失效，须重新对表。
3. 运行一键探测套餐（probe = schema+mode；`--save-id`/`--run-id`/`--synthetic false`/`--revision` 与输入一致；完整命令：`python scripts/run_audit.py --input logs/snapshot/raw_latest.json --profile probe --save-id <save_id> --run-id <run_id> --synthetic false --revision <revision> --state-profile logs/save-profile.json --out logs/snapshot/audit_summary.json --out-dir logs/snapshot`）：校验快照契约 + 判定模式画像；probe 仅诊断、不产生 `build_allowed`。经济模式未知时回报 `UNOBSERVABLE_MANUAL_CHECK` 并请人在游戏内核对『选项/难度』。模式已确认而全解锁未见证据时单独保留未知，规划依赖对应资产时再核对解锁和 DLC。后续 full 体检必须含全部 19 个 `FULL_REQUIRED_BLOCKS`（`state`、`city_overview`、`budget`、`demand`、`services`、`labor`、`roads`、`buildings`、`terrain`、`gridmaps`、`zoning`、`notifications`、`traffic`、`vehicles`、`road_graph`、`transit_stops`、`transit_lines`、`production`、`resources`）且计数一致，缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行，专项 `health_ok=false` 阻断 build；`service_coverage` 明确现有人口为 0 且无需求点才为 `BOOTSTRAP`；已有居民却无需求点或人口缺证为 `DATA_MISSING` 并阻断。
   - 若需在审计 observability 中记录该盲区已人工查面板，仅在核对后精确传 `--manual-check-confirm game_economy_mode_unlock_all`（逐项、不可用 `all`/通配批量清空）；`synthetic` demo 也不自动豁免；该标记不可覆盖 T1/breached/身份阻断/TIA 拒绝。
4. 若模式未锁定，主控暂停并请用户确认 finite/unlimited 与 unlock_all，再写入 `logs/save-profile.json`（绑定 `save_id` 与 `synthetic:false`，`run_id` 记确认轮次，`revision` 记最近确认版本）；可补 `active_region_packs`、`gameplay_mods`、`city_archetype`。画像跨 run/revision 持久复用，dashboard 不得因 `profile.run_id` 或 `profile.revision` 与当前不同而判失效/阻断；`render_dashboard.py` 即使仅画像 profile-only（无 audit_summary/map/decisions）也必须显式完整 `--save-id`/`--run-id`/`--synthetic`/`--revision`（不得省略 run_id）；切换真机存档时必须重新人工确认，不得复用旧画像。
   - **空图**（零居民、没有自建道路和分区；地图自带的外部高速和接口不算）：对表完成后直接转 `cs2-plan-district` 流程第 2a 步（算本图承载力 → 问市长意向书 → 概念图确认 → 编案），不要先铺路。
5. 回报 ≤20 行：身份与模式/解锁结论、源码对表异常、盲区清单、建议下一步。
   - 后续体检/前馈注意：`run_audit.py`/`forecast_trends.py` **显式 `--run-id <run_id>` 时严格只保留该 run_id 行；缺省不传 `--run-id` 时同 `save_id`+`synthetic` 的多 run 历史行全部参与斜率**（summary/map_receipt/decisions 仍绑定当前 `run_id`）；外来/匿名/异 revision 时序行硬阻断，demo 仍须显式完整 `run_id`。
   - 源码对齐几何：桥返回曲线控制点时按真实曲线计算，无需复核几何。旧桥的 `cs2_road_graph` 道路 start/end 含 x,y,z，`ENDPOINTS_ONLY` 仅缺曲线控制点 b/c（不是缺 y）；出现 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE` 须人工截图复核并单独 `--manual-check-confirm road_centerline_geometry`，不能由其它指标清单替代，人工修改后按新 `revision` 全量重扫。

## BRIDGE_OFFLINE 纯截图参谋 SOP
1. 触发：CS2MCP 桥接/DLL 不可达、ping/state 失败或游戏补丁后失联。live probe 首行输出 `BRIDGE_OFFLINE`，状态与身份仍记录 `save_id`/`run_id`/`synthetic:false`/`revision`（若 `save_id` 未知保持 `UNOBSERVABLE_MANUAL_CHECK`）。
2. 人工截图清单（请人类市长按游戏内『选项/难度』及对应面板提供清晰截图）：选项/难度面板、城市概览、电力、水务、教育、预算、交通、道路、污染（可加地图/分区总览）。
3. 复用现有 `carto-visual-inspector` 读取人类提供的本地截图（不扩编、不调游戏写工具），只输出：
   - 截图中可见事实与手工测量（标明截图来源/页面/坐标刻度）；
   - 所有截图中不可见或无法量测的值一律 `UNOBSERVABLE_MANUAL_CHECK`（含 v/c、排队米数、盲区容量、精确财政/趋势等），并附人工核对提示；
   - 禁止编造替代 JSON、禁止把截图数据写成快照/audit/时序、禁止绿灯化盲区。
4. 降级期冻结：不派发 `builder-ops`、不施工、不追加 `logs/metrics/timeseries.jsonl`、不复用旧 audit/地图/画像结论作为当前依据。
5. 恢复后：重新建立新 `run_id`（并按需更新 `revision`），全量只读重扫（新快照 + schema + probe/full），不得把离线期截图数据直接拼进实时趋势；旧 revision 空间注册项复核作废。

## 验收
- 画像文件含已确认模式及 `save_id`/`synthetic:false` 身份（`profile.revision` 仅最近确认，不作与 summary revision 的阻断条件）；`sync_agents.py --check` 权限隔离通过；live probe 只读无任何施工/写档操作（仅模式确认画像与明确的身份写入脚本除外），无批量盲区确认；probe 未产出 `build_allowed`，输入与 CLI 身份/版本一致，bridge 仅经 `scripts/bridge_guard.py` 守卫（不直接 curl/socket，且未宣称 OS 隔离）；写入类脚本身份命令含 `--save-id`/`--run-id`/`--revision`，工单锁字段含正整数 `revision`。
- `BRIDGE_OFFLINE` 回执明确状态、人工截图清单、可见事实/`UNOBSERVABLE_MANUAL_CHECK` 清单，且确认未施工、未写时序、未复用旧 audit；恢复后有新 `run_id` 与全量重扫记录。
- 若输出 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`，已人工截图复核并单独确认 `road_centerline_geometry`（未被其它指标清单替代）；demo 有完整 `run_id` 且隔离在 `logs/demo/`；跨 run/revision 画像持久不失效、profile revision 不误阻断、profile-only dashboard 也带完整 run_id，current 产物 revision 一致，缺块/自报 full 与专项 `health_ok=false` 均未放行。
