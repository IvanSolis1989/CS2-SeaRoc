# SeaRoc Next · 路口与走廊优化

本模块在原有 SeaRoc Next 上增加离线路口诊断、配时计算、车道与相位对照、交通局分块和同桥适配。读取与写入在同一个游戏桥内完成。原有 .8 + Next 未部署交通补丁时，历史报告和演示仍可使用。车道连接、专用转向、让行、保护左转和独立行人五项写入已在测试档实测通过；主城构建还没在游戏里跑过。主城用法见[主城怎么用](#主城怎么用)。

## 先看演示

在仓库根目录运行。输出在指定的新目录，打开 HTML 可切换路口、显示相位和查看绿带。演示不需要游戏、模组或网络。

~~~powershell
$out = Join-Path $env:TEMP ("SeaRoc-Traffic-" + (Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory -Path $out | Out-Null
python -X utf8 scripts/traffic_optimize.py --demo --out "$out/model.json"
python -X utf8 scripts/traffic_report.py --input "$out/model.json" --out "$out/index.html"
python -X utf8 scripts/traffic_timing.py --demo
~~~

演示设两个协调路口和一个回溢反例。两个路口取 80 秒周期，下游偏移 22.5 秒，模型估计单向绿带 20 秒。第三口排队占 88/95 米，单独提示处理下游。模型秒、TLE 配时步和墙钟时间分开。已核发行版每步约 1.0666667 模拟秒。若参考 22.5 秒，最近整数为 21 步，约 22.4 模拟秒。这个数只表示取整效果，不能直接写入任意信号组。

## 独立测试档的离线回放

### 同一账号，用当前城市另存三份

这套方案沿用当前 Windows 账号、游戏资料目录和城市路网。只区分存档资产和测试回退位置。不会新建 Windows 用户或搬移整个用户目录。本轮只做离线开发；以下是真正启动试验时的操作说明。

1. 在游戏暂停、当前施工已收尾时，使用菜单的「另存为」连续建立三份**本地**存档。依次命名为「特拉普-正式保留」「特拉普-备用恢复」「特拉普-交通测试」，最后一份留作测试。已有同名文件时先保留原件。请勿在资源管理器直接复制改名，内部存档标识可能重复。
2. 等保存完成后正常退出，不再覆盖其他档。测试人员备份现有桥和模组组合，按另行确认的窗口准备实验环境。用户无需手填编号、路径或工单参数。
3. 实验包准备好后，进主菜单点「载入游戏」，只选「特拉普-交通测试」。不要用「继续」。测试人员从新桥只读存档清单识别三份档案，按[三档配置](traffic-profile.md)生成实验配置。测试期间不打开正式保留档、备用档或主城原件。每次改变控制后，用测试回执、测试归档和[重载比对](traffic-reload.md)复核效果。需要重读测试归档时走游戏菜单。
4. 在同一次游戏启动中，从菜单载入本次生成的测试归档，核对五项结果。退出程序后，桥不再持有本次归档的生成记录，不能用重启后的读数代替这一步。
5. 测试结束后退出实验环境，按结果恢复或更新原组合，再从菜单手选「特拉普-正式保留」。另存会改变「继续游戏」指向，测试结束后同样不要点它。测试产生的路口改动不会自动合入正式城市。

| 用途 | 保存位置 |
| --- | --- |
| 正式工程 | 原有五个 `pre_wo_slot_1` 至 `pre_wo_slot_5` 和 `pre_restore_hold` |
| 测试工程 | 专用 `pre_traffic_slot_1` 至 `pre_traffic_slot_5` 和 `pre_traffic_restore_hold` |
| 测试后的观察 | `post-traffic-…` 归档只用于复核，不继承原测试档的写资格 |

三个存档仍共享模组、游戏设置和平台同步环境。实验版只约束经本桥发出的请求；它不能阻止玩家手动覆盖、其他模组自行运行或平台同步。测试中不覆盖任何保留档。软件回放不能替代在游戏内验证真实存档、动态交通和模组共存。

### 离线复跑

在仓库根目录运行下列命令，使用临时合成资料和替身传输。无需启动游戏、安装模组或读取真实城市。第一条命令的标准输出为 JSON，测试进度从标准错误输出。

~~~powershell
python -X utf8 scripts/tests/test_traffic_offline_chain.py
python -X utf8 -m unittest discover -s scripts/tests -p "test_traffic*.py"
~~~

| 操作 | 提交范围 | 模拟重载后对照 |
| --- | --- | --- |
| 车道连接 | 一条指定驶入车道和目标驶出车道，保留未改目标。删除共用车道的去向时自行车一并删除 | 持久连接与实际可驶连接 |
| 专用转向 | 指定进口车道只保留所选转向的可用出口 | 方向、目标集合、其他进口是否受影响 |
| 进口优先权 | 对应端点和指定车道的优先权 | 已存规则、实际通行标记和原有车道去向 |
| 保护左转 | 独立测试档内已有、未入组的适用信号路口 | 预设、原移动覆盖范围和实际相位信号 |
| 独立行人相位 | 独立测试档内有过街的适用信号路口 | 行人信号掩码、各过街移动和车流冲突 |

每项分别经过草稿、分块合并、测试批准、编单、配置差异预览、单发、读回判定及换编号比对。判不通过时脚本自动撤销并读回。测试批准只存在于临时夹具。报告中的 `simulated_dispatches` 是模拟发出次数，`live_operations` 是游戏操作次数。成功时仍应看到 `native_execution_verified=false` 和 `real_save_reload_verified=false`。实际游戏的工具调度、相位重建、存档序列化和重新载入效果留待独立环境验收。

普通构建不放行五项写入，只有测试档构建和主城构建放行。已保存的旧工单和预演凭据不能当作重载后再次发送的授权。详见[桥的隔离范围](traffic-bridge.md)、[写入做法](traffic-transaction.md)和[重载比对](traffic-reload.md)。

## 实机五项：只跑现成命令

桥直接写 Traffic 的保存数据，写完读回，通不通过由脚本判。不通过就当场撤销，读回原样后步骤退回待办，改好判定脚本后重跑同一条命令，不用重启游戏。要改草稿的，从菜单重新载入原档再来，也不用重启。只有回执是 `STEP_UNKNOWN`（桥自己也撤不回来，或现场读不到）才需要从菜单重新载入「特拉普-交通测试」原档，从第 0 步重做，做法见“停下时怎么办”。

配方在 [traffic-direct-write.json](examples/traffic-direct-write.json)，只记坐标。每次载入后实体号都会变（同一个信号路口在 r127 是 215375，在 r129 是 215377，而 r129 的 215375 是别的路口），编号一律由 `traffic_live.py` 现认，不手抄。

**谁跑**：带 `--live`、`--execute` 的只读命令和 `capture_snapshot.py` 由 snapshot-analyst 跑；草稿、合并、编单、批准登记和重载对照是离线命令；取锁、刷新、施工、撤销和存档由 builder-ops 跑。在实机工作树 `CS2-Traffic-cc-1229` 的根目录用 PowerShell 7 运行，`logs/traffic-test` 从零建立，不沿用别的工作树里的旧工单和回滚台账。**逐条运行**：看到 `state=ok`、`UNDONE` 或 `REFRESHED` 再跑下一条，否则先看“停下时怎么办”。除第 0 步开头限时放开的约 40 秒外全程暂停，当前工具保持默认工具（按 Esc）。用 Git Bash 跑时，带 `--path` 的命令前加 `MSYS_NO_PATHCONV=1`，否则路径会被改写。

### 变量（每个会话先设一次）

~~~powershell
$rev  = 130                                   # 本轮 revision，比上次大
$save = "searoc-accept-02"; $run = "traffic-direct-r$rev"
$T    = "logs/traffic-test"; $plans = "$T/plans"; $obs = "$T/readings/r$rev"
$snap = "$T/snapshot/raw_traffic-direct-r$rev.json"
New-Item -ItemType Directory -Force $plans, $obs, "$obs-saved", "$obs-reloaded" | Out-Null
~~~

### 0. 先放开约 40 秒，再只读核对

刚读档时部分统计还没重算，直接采会得到 `CAPTURED_INCOMPLETE`，`coverage_complete` 不是 `True`，后面每一步都停在 `AUDIT_BLOCKED`。每次载入原档后由 builder-ops 限时放开一次，到点自动停住，不存盘。桥按存档标识认原档，走这几十秒不影响写入判定。

~~~powershell
$lock = python -X utf8 scripts/work_order_lock.py acquire --save-id $save --run-id $run --wo-id "$run-settle" --synthetic false --revision $rev --traffic-test | ConvertFrom-Json
python -X utf8 scripts/bridge_guard.py --role builder-ops --method POST --path '/sim/run?hours=0.25&speed=1' --lock-token $lock.token --execute
Start-Sleep 50
python -X utf8 scripts/bridge_guard.py --role builder-ops --method GET --path '/state' --lock-token $lock.token --execute   # simulation.paused 为 true 才往下走，否则等几秒再读
python -X utf8 scripts/work_order_lock.py release --token $lock.token
~~~

停住后再采数和核对：

~~~powershell
python -X utf8 scripts/bridge_guard.py --role snapshot-analyst --method GET --path '/ping' --execute
python -X utf8 scripts/capture_snapshot.py --save-id $save --run-id $run --revision $rev --out $snap
python -X utf8 scripts/run_audit.py --input $snap --save-id $save --mode unlimited --state-profile "$T/save-profile.json" --timeseries "$T/metrics/timeseries-r$rev.jsonl" --out "$T/snapshot/audit_summary.json" --out-dir "$T/snapshot/audit"
Get-Content "$T/snapshot/audit_summary.json" -Raw | ConvertFrom-Json | Select-Object save_id, revision, mode, identity_ok, pipeline_ok, coverage_complete
python -X utf8 scripts/traffic_live.py locate --snapshot $snap --observations $obs --stage lanes
python -X utf8 scripts/traffic_live.py locate --snapshot $snap --observations $obs --stage initialize
~~~

- `/ping` 的能力清单里要有 `nextTrafficDirectWriteV1`，没有就是桥没换对。
- `run_audit.py` 退出码是 1 属正常，那是全城健康项没过，不影响这几步。只看随后打出的六项：`save_id` 和 `revision` 是本轮的，`mode` 是 `unlimited`，`identity_ok`、`pipeline_ok`、`coverage_complete` 都是 `True`。`--save-id`、`--mode` 和本轮专用的时序文件缺一样，从 DW-YIELD 起每一步都会停在 `AUDIT_MISMATCH` 或 `AUDIT_BLOCKED`。时序文件还不存在也没关系，不要改用上一轮的 `timeseries.jsonl`。
- `locate` 要给出 4 个路口编号，`runtime_profile` 是 `isolated_traffic_v1`。逐条运行它列在 `read` 里的命令，读数会存进 `$obs`。
- 打开 `signals-signals.json`：`configuration` 为空且有 `bootstrapProposal`，才能做第 6 步。给出的是 `bootstrapRefusal` 就把整段发给开发会话。

### 1. 编车道工单，先只刷新一次

~~~powershell
$name = "traffic-direct-r$rev-lanes"; $wo = "$T/work-orders/$name-p1.json"
python -X utf8 scripts/traffic_live.py draft --snapshot $snap --observations $obs --stage lanes --out $plans
python -X utf8 scripts/plan_parts.py merge --plan "$plans/$name-base.json" --snapshot $snap --out "$plans/$name.json"
python -X utf8 scripts/city_plan.py approve --plan "$plans/$name.json" --phases 1 --approved-by "市长" --evidence "<市长原话>"
python -X utf8 scripts/plan_executor.py compile --plan "$plans/$name.json" --phase 1 --snapshot $snap
$lock = python -X utf8 scripts/work_order_lock.py acquire --save-id $save --run-id $run --wo-id "$name-p1" --synthetic false --revision $rev --traffic-test | ConvertFrom-Json
python -X utf8 scripts/plan_executor.py traffic-refresh --wo $wo --op DW-CONNECT --lock-token $lock.token
python -X utf8 scripts/work_order_lock.py release --token $lock.token
~~~

批准前先看 `$plans/$name.review.json` 里的 7 项改动。刷新回 `REFRESHED` 就行；`refreshed_differences` 不为空时记下来，不算失败，写入时会以刷新后的样子为基准。

### 2 至 5. 让行、车道连接、专用右转、四条左转专用车道

~~~powershell
python -X utf8 scripts/release-tools/z3/run.py 1 DW-YIELD --wo $wo
python -X utf8 scripts/release-tools/z3/run.py 1 DW-CONNECT --wo $wo
$lock = python -X utf8 scripts/work_order_lock.py acquire --save-id $save --run-id $run --wo-id "$name-p1" --synthetic false --revision $rev --traffic-test | ConvertFrom-Json
python -X utf8 scripts/plan_executor.py traffic-undo --wo $wo --op DW-CONNECT --lock-token $lock.token
python -X utf8 scripts/work_order_lock.py release --token $lock.token
python -X utf8 scripts/release-tools/z3/run.py 1 DW-CONNECT --wo $wo
python -X utf8 scripts/release-tools/z3/run.py 1 DW-RIGHT --wo $wo
python -X utf8 scripts/release-tools/z3/run.py 1 DW-LEFT-1 DW-LEFT-2 DW-LEFT-3 DW-LEFT-4 --wo $wo --stop-on-refusal
~~~

| 步骤 | 通过的样子（脚本已按此判） |
| --- | --- |
| DW-YIELD | 该进口车道和它的右转、左转、掉头都变成让行，其余不变 |
| DW-CONNECT | 该车道只剩右转，旁边车道的直行还在。撤销一次要回 `UNDONE`，再写一次仍通过 |
| DW-RIGHT | 该进口车道只剩右转 |
| DW-LEFT-1 至 4 | 四个进口最左车道只剩左转和掉头，旁边车道保留直行。做不成就跳过第 6 步的保护左转，独立行人照做 |

共用车道删掉汽车去向，自行车也一并失去这个去向，Traffic 做不到只留自行车。

**信号路口的右转再收窄一次**，保护左转才成立。原来右转车能拐进靠里的出口车道，和同绿的对向左转真的交叉，这几条连接也正是游戏自己标为不安全的。四个进口的最外侧车道改为只留直行和进最外侧出口车道的右转。先重跑 `--stage kerb` 列出的读数命令，再编单施工：

~~~powershell
$stage = "kerb"; $name = "traffic-direct-r$rev-$stage"; $wo = "$T/work-orders/$name-p1.json"
python -X utf8 scripts/traffic_live.py locate --snapshot $snap --observations $obs --stage $stage   # 再跑它列出的那条读数命令
python -X utf8 scripts/traffic_live.py draft --snapshot $snap --observations $obs --stage $stage --out $plans
python -X utf8 scripts/plan_parts.py merge --plan "$plans/$name-base.json" --snapshot $snap --out "$plans/$name.json"
python -X utf8 scripts/city_plan.py approve --plan "$plans/$name.json" --phases 1 --approved-by "市长" --evidence "<市长原话>"
python -X utf8 scripts/plan_executor.py compile --plan "$plans/$name.json" --phase 1 --snapshot $snap
python -X utf8 scripts/release-tools/z3/run.py 1 DW-KERB-1 DW-KERB-2 DW-KERB-3 DW-KERB-4 --wo $wo --stop-on-refusal
~~~

四步有一步做不成，就跳过保护左转，其余照做。这一段在独立行人写完之后补做也可以。

### 6. 信号路口：初始化、独立行人、保护左转

三个阶段依次为 `initialize`、`pedestrian`、`protected`，步骤编号依次为 `DW-TLE-INIT`、`DW-TLE-PED`、`DW-TLE-LEFT`。每个阶段都要重新读数、重新出草稿，因为后一步的批准内容取自前一步写完的配置。下面这段换 `$stage`、`$op` 跑三遍：

~~~powershell
$stage = "initialize"; $op = "DW-TLE-INIT"
python -X utf8 scripts/traffic_live.py locate --snapshot $snap --observations $obs --stage $stage   # 再跑它列出的那条读数命令
$name = "traffic-direct-r$rev-$stage"; $wo = "$T/work-orders/$name-p1.json"
python -X utf8 scripts/traffic_live.py draft --snapshot $snap --observations $obs --stage $stage --out $plans
python -X utf8 scripts/plan_parts.py merge --plan "$plans/$name-base.json" --snapshot $snap --out "$plans/$name.json"
python -X utf8 scripts/city_plan.py approve --plan "$plans/$name.json" --phases 1 --approved-by "市长" --evidence "<市长原话>"
python -X utf8 scripts/plan_executor.py compile --plan "$plans/$name.json" --phase 1 --snapshot $snap
python -X utf8 scripts/release-tools/z3/run.py 1 $op --wo $wo
~~~

独立行人要有一个所有过街同时放行、车流全停的相位。保护左转要求没有 `LeftDemotedToPermissive`，每条左转有一个放行相位，相位里没有让行车流，同绿的车流在几何上不交叉。前面撤回过保护左转、要在同一次载入里重做时，重新读数后给 `draft` 加 `--proposal "traffic-direct-r$rev-protected-b"`，`$name` 也用这个编号，旧草稿不覆盖。

### 7. 另存成果档，重载一次，按几何比对

~~~powershell
$lock = python -X utf8 scripts/work_order_lock.py acquire --save-id $save --run-id $run --wo-id "$name-p1" --synthetic false --revision $rev --traffic-test | ConvertFrom-Json
python -X utf8 scripts/rollback_slots.py archive --isolated-traffic-order $wo --lock-token $lock.token
python -X utf8 scripts/work_order_lock.py release --token $lock.token
python -X utf8 scripts/traffic_live.py locate --snapshot $snap --observations "$obs-saved"          # 逐条运行列出的命令
~~~

用游戏菜单载入刚存的 `post-traffic-r…` 档，保持暂停，不退出程序。再采一次快照，按新编号读一套同样的证据。这次不用放开时间：快照只用来认路口编号，回 `CAPTURED_INCOMPLETE` 也能用，比对看的是后面读的那套证据：

~~~powershell
python -X utf8 scripts/capture_snapshot.py --save-id $save --run-id "$run-reloaded" --revision $rev --out "$T/snapshot/raw_$run-reloaded.json"
python -X utf8 scripts/traffic_live.py locate --snapshot "$T/snapshot/raw_$run-reloaded.json" --observations "$obs-reloaded"   # 逐条运行列出的命令
foreach ($pair in @("lanes DW-YIELD", "lanes DW-CONNECT", "lanes DW-RIGHT", "pedestrian DW-TLE-PED", "protected DW-TLE-LEFT")) {
  $stage, $op = $pair -split " "
  python -X utf8 scripts/traffic_reload.py --wo "$T/work-orders/traffic-direct-r$rev-$stage-p1.json" --op $op --saved "$obs-saved" --reloaded "$obs-reloaded"
}
~~~

五项都是 `VERIFIED` 才算重载后仍有效。证据文件夹里固定是 `state_before.json`、`saves.json`、`road_graph.json`、`lanes-*.json`、`signals-*.json`、`state_after.json`。初始化不单独比对，它的配置会被后两步改掉。保护左转重做过的，`protected` 那一项的 `--wo` 改用重做的工单。读回里的 `protectedLeftProven` 在有常放右转的路口总是 `false`，它把互不接触的右转也算违规，以脚本判定为准。

### 停下时怎么办

| 停止码 | 现场 | 接着做 |
| --- | --- | --- |
| `REQUEST_REFUSED` | 没写入，步骤仍是待办 | 看原因。`active_tool_not_default` 按 Esc 后重跑同一条命令 |
| `TRAFFIC_NOT_EFFECTIVE` | 写过，已撤销并读回原样 | 把 `failures` 发给开发会话。只改判定脚本的，改好后重跑同一条命令；要改草稿的，从菜单载入原档，`$rev` 加 1，从第 0 步重做 |
| `PREVIEW_UNAVAILABLE`、`PREVIEW_FAILED` | 没写入 | 看回执里的状态和原因，连同 `failedReadings`、`errorMessage` 原样转给开发会话 |
| `STEP_UNKNOWN` | 没能确认已撤回 | 先撤销一次。仍是 `STEP_UNKNOWN` 就重新载入原档，从第 0 步全部重做。命令和做法见下 |

遇到 `STEP_UNKNOWN`，先在同一次载入里撤销一次，`$op` 填停下的那一步，`$wo` 和 `$name` 仍是它所在的工单：

~~~powershell
$lock = python -X utf8 scripts/work_order_lock.py acquire --save-id $save --run-id $run --wo-id "$name-p1" --synthetic false --revision $rev --traffic-test | ConvertFrom-Json
python -X utf8 scripts/plan_executor.py traffic-undo --wo $wo --op $op --lock-token $lock.token
python -X utf8 scripts/work_order_lock.py release --token $lock.token
~~~

回 `UNDONE` 就接着做。仍是 `STEP_UNKNOWN`，或接着做时桥仍因写入口锁着而拒绝：

1. 不存盘，用游戏菜单载入原始的「特拉普-交通测试」，保持暂停，不用重启游戏。
2. 不要载入回执里的 `pre_traffic_slot_1` 至 `pre_traffic_slot_5`，也不要用 `rollback_slots.py restore`。桥只准在原档里写交通设置，载入滚动槽后每一步都会被拒。滚动槽里还留着前面写成的步骤，草稿也编不出来。
3. 把 `$rev` 加 1，整段重跑“变量”，再从第 0 步全部重做。前面写成的步骤都不在原档里，要重写。实体号会变，旧工单、旧读数和旧批准都不能接着用。

Traffic 弹出“无法载入路口数据”时，立即撤销刚做的那一步，不要存盘。每次的预览、回执、判定和撤销原件都留在工单步骤的 `traffic_attempts` 里。

## 主城怎么用

主城装的是**主城构建**的交通桥（`EnableCityTraffic=true`，见[构建表](traffic-bridge.md)）。它只多放行五项交通写入。修路、建筑、划区、线路、存档和回滚照旧。主城工单和测试档工单不能混用。

**2026-12-30 已在主城跑通一次让行的写入、读回和撤销。** 其余四项还没在主城写过，建议（不是条件）先做简单的一处，读回通过再做保护左转。

命令都是 Bash 写法，在主仓根目录运行。变量只在同一段里有效，所以每段自带。`<…>` 处照实填。

### 总流程

谁跑：**采数员**（snapshot-analyst）跑带 `--live`、`--execute` 的只读命令和采快照；**施工员**（builder-ops）编单、取锁、刷新、施工、撤销、存档；**离线**命令（出配方、草稿、合并、批准登记）主控或采数员跑。

1. **快照**：本次载入已有快照和体检的，直接用那份（`save_id`、`run_id`、`revision` 都用它的），不为交通重采。没有或换过载入才新采，见下文。
2. **认路口、读数**（采数员）。逐条运行输出里 `read` 列的命令。

~~~bash
S='logs/snapshot/raw_<run_id>.json'; O='logs/snapshot/traffic-r<revision>'
python -X utf8 scripts/traffic_live.py locate --snapshot "$S" --observations "$O" --at=<x>,<z>
~~~

3. **出配方**（离线）。把输出的 `report` 和 `warnings` 整份报市长，一个路口批一次。`report` 首行是路口坐标和目标，下面逐步写改什么、有什么代价；已经到位的项写“已经是这样，不用改”。

~~~bash
S='logs/snapshot/raw_<run_id>.json'; O='logs/snapshot/traffic-r<revision>'
python -X utf8 scripts/traffic_live.py suggest --snapshot "$S" --observations "$O" --at=<x>,<z> \
  --goal protected_left --pedestrian --out 'logs/plans/recipes/traffic-r<revision>-<简称>.json'
~~~

4. **出第一阶段草稿**（离线）：照抄上一步输出的 `next`。
5. **办这一阶段**：照抄 `draft` 输出的 `commands`，按组顺序跑。`merge`、`approve`（离线）之后是施工员的 `compile`、`traffic-refresh`（只有车道阶段有）、`run.py`。参数都填好了，只有市长原话要填。施工时游戏停着，和别的批次一样用短暂停，做完放开。
   - `approve` 那一行开头是 `MAYOR=''`，把市长批这个路口的原话填进引号里。没填就跑，Bash 直接报“请先填市长批这个路口的原话”，`approve` 不执行。原话里的英文单引号换成中文引号。
   - 输出是 JSON，那一行里的 `\"` 照抄时写成普通双引号 `"`。
6. **下一阶段**：这一阶段写成后，先跑 `commands` 里列的重新读数命令（采数员），再跑它给的下一阶段 `draft`。回到第 5 步，直到做完。

每条命令看到 `ok` 或 `state=ok` 再跑下一条，停下了看下面的表。`traffic-refresh` 除外：它只是写之前先看一眼游戏重算车道会有什么差异，不是开工条件。回 `REFRESHED` 最好；回 `REFRESH_UNVERIFIED`，或 `refreshed_differences` 不为空，记下来照样接着跑 `run.py`，写成没写成以写后读回为准。

### 报批

- 市长批的是这个路口的**整份配方**：全部阶段、每条车道去掉和保留的去向、信号改动、告警，一次报清。`report` 和 `warnings` 也写在配方文件里。
- 各阶段 `approve --evidence` 引同一句原话。配方文件名 `draft` 已经填好。
- 只有后一阶段草稿的改动超出已批配方（步骤或改法不同）才再问。重出的草稿也一样：换新编号重新登记，改法没超出已批配方就引原话，不用再问。
- 市长点名要做的路口直接办，不用先拿队首证据。

### 装的桥和快照

`locate`、`suggest`、`draft` 回“现在装的桥不能写交通设置”时，要换成主城交通桥并重启游戏，不用重读、重起草。要直接看桥：

~~~bash
MSYS_NO_PATHCONV=1 python -X utf8 scripts/bridge_guard.py --role snapshot-analyst --method GET --path '/ping' --execute
MSYS_NO_PATHCONV=1 python -X utf8 scripts/bridge_guard.py --role snapshot-analyst --method GET --path '/state' --execute
~~~

`/ping` 的 capabilities 里要有 `nextTrafficCityV1`，`/state` 的 `session.trafficRuntimeProfile` 要是 `city_traffic_v1`。

没有现成快照时才新采。只有采快照和施工那几十秒停住游戏，读数、起草、等批期间城市照跑。

~~~bash
rev=<比上次大的 revision>; save='<主城存档标识>'; run="traffic-city-r$rev"
python -X utf8 scripts/capture_snapshot.py --save-id "$save" --run-id "$run" --revision $rev --out "logs/snapshot/raw_$run.json"
python -X utf8 scripts/run_audit.py --input "logs/snapshot/raw_$run.json" --save-id "$save"
~~~

`run_audit.py` 退出码 1 一般是全城健康项没过，不影响。新体检会换掉 `audit_summary.json`，按旧 `revision` 编好的别的工单要用新快照重新 `compile`。

### 能办的目标

| `--goal` | 做什么 | 前提 |
| --- | --- | --- |
| `protected_left` | `lanes` 左转专用车道和右转收窄、`initialize` 灯口初始化（需要时）、`protected` 保护左转。加 `--pedestrian` 多一步 `pedestrian` 独立行人 | 有红绿灯，靠右行驶。左转在最左车道。最左车道带直行时，同进口另有车道直行。右转能到最外侧出口车道 |
| `exclusive_pedestrian` | 初始化（需要时）、独立行人 | 有红绿灯和人行横道 |
| `yield`、`stop` | 一个进口的全部车道让行或停车。加 `--approach N`（或 E、S、W，或进口坐标 `--approach=x,z`） | 进口不受红绿灯控制 |
| `right_only`、`left_only` | 进口最右或最左车道只留右转或左转。加 `--approach` | 该车道不是唯一的直行车道 |
| `protected_left_off` | 关闭保护左转 | 现在开着 |
| `pedestrian_off` | 关闭独立行人 | 现在开着 |
| `priority_default` | 让行、停车恢复默认。加 `--approach` | 现在有让行或停车 |
| `drop_turn` | 去掉一个转向，比如禁左。加 `--turn left`（或 `right`、`straight`、`uturn`）和 `--approach`。`--lane 2` 只改左起第 2 条车道；不给就改该进口全部含这个转向的车道 | 每条改到的车道去掉后还有去向 |

- 只算社会车辆能用的车道和出口。公交专用道、公交专用出口不算“有别的车道接手”。
- 有两条右转车道时，内侧那条能直行就去掉右转；只能右转就也只进最外侧出口车道；两样都不行就整份不做。
- **车道去向没有现成的一键恢复。** 本次载入里可以撤销。重开游戏后只能读回批前基准档，或请市长在游戏里用 Traffic 自己的界面改（本项目没实测过）。
- `drop_turn` 之后整个进口没有这个转向时，`warnings` 写明“改完这个进口不能再……”。
- `stop`、三个改回目标（`protected_left_off`、`pedestrian_off`、`priority_default`）和 `drop_turn` 只做过离线核对，还没在游戏里跑过。
- 做不成时给中文原因，不生成配方。配方只看读数能不能这样改，能否生效以写后读回为准。

禁左这类写法（南进口，其他同第 3 步）：

~~~bash
S='logs/snapshot/raw_<run_id>.json'; O='logs/snapshot/traffic-r<revision>'
python -X utf8 scripts/traffic_live.py suggest --snapshot "$S" --observations "$O" --at=<x>,<z> \
  --goal drop_turn --turn left --approach S --out 'logs/plans/recipes/traffic-r<revision>-<简称>.json'
~~~

### 停下时怎么办

| 停止码或回执 | 现场 | 接着做 |
| --- | --- | --- |
| `REQUEST_REFUSED`、`PREVIEW_UNAVAILABLE`、`PREVIEW_FAILED` | 没写入，步骤仍是待办 | 看原因。`active_tool_not_default` 按 Esc 后重跑同一条命令 |
| `GAME_NOT_PAUSED` | 没写入 | 先把游戏停住，重跑同一条命令 |
| `SIM_ADVANCED` | 城市走过、没停住，或预览后换过载入，这一步没发送 | 确认游戏停住，重跑同一条命令 |
| `REFRESH_UNVERIFIED`，或 `refreshed_differences` 不为空 | 刷新只是先看差异，没有写设置 | 记下来，接着跑 `run.py`。以写后读回为准 |
| `TRAFFIC_CITY_PROFILE_REQUIRED` | 装的不是主城交通桥，交通步骤没发送 | 换主城交通桥并重启游戏。同批普通步骤照常 |
| `STOP_LINE` | 目标路口正有死锁，没发送 | 先按死锁规则处理，消了再跑同一条命令 |
| `AUDIT_MISMATCH` | 体检摘要和工单的 `revision` 对不上，没发送 | 用最新快照重新 `compile`。之后取锁用的 `--run-id`、`--revision` 换成 `compile` 输出里的 |
| `AUDIT_BLOCKED` | 本轮体检没确认采集完整、身份一致和经济模式 | 停住游戏重采快照、重跑体检，再按上一行重新 `compile` |
| `TRAFFIC_NOT_EFFECTIVE` | 写过，已撤销并读回原样 | 把 `failures` 发给开发会话。前面已做成的步骤和阶段仍留着，不想要就按“撤销”倒序撤 |
| `TRAFFIC_CONFIGURATION_SCENE_MISMATCH` | 换过载入，或读数后路口改过路型，没发送 | 重新读数、出草稿，换新编号重新登记；改法没超出已批配方就引原话，超出才问市长。换过载入的要先重采快照、重出配方 |
| `STEP_UNKNOWN`，或回执说桥已锁交通写入口 | 这次写没写成没定下来 | 见下 |

带 `--stop-on-refusal` 时停在第一个没成的步骤，后面的步骤没发。处理完重跑同一条 `run.py`，做成的不会重发。

重做同一阶段的草稿，要给 `draft` 加 `--proposal <新编号>`。不加时回“已经有了”，或回 `PHASE_ALREADY_IN_USE_OR_INVALID`（这一阶段已经登记过批准）。

**结果没定下来**时：

1. 先把停下的那一步撤一次：

~~~bash
T=$(python -c 'import uuid;print(uuid.uuid4().hex)'); python -X utf8 scripts/work_order_lock.py acquire --save-id '<save_id>' --run-id '<run_id>' --wo-id '<工单名>' --synthetic false --revision <revision> --token $T && python -X utf8 scripts/plan_executor.py traffic-undo --wo 'logs/work-orders/<工单名>.json' --op <步骤编号> --lock-token $T; python -X utf8 scripts/work_order_lock.py release --token $T
~~~

2. 仍未定就停交通写入。修路、建筑、划区和存档照常。桥锁住的是交通写入口，等多久都不会放开，不要反复重试。
3. 要解开：施工员停住游戏，先存当前进度，再载入刚存的这份，施工不会丢。载入后重新读数，核对这个路口。

~~~bash
T=$(python -c 'import uuid;print(uuid.uuid4().hex)'); python -X utf8 scripts/work_order_lock.py acquire --save-id '<save_id>' --run-id '<run_id>' --wo-id '<工单名>' --synthetic false --revision <revision> --token $T && python -X utf8 scripts/rollback_slots.py save --lock-token $T; python -X utf8 scripts/work_order_lock.py release --token $T
~~~

记下回执里的槽名，再载入它：

~~~bash
T=$(python -c 'import uuid;print(uuid.uuid4().hex)'); python -X utf8 scripts/work_order_lock.py acquire --save-id '<save_id>' --run-id '<run_id>' --wo-id '<工单名>' --synthetic false --revision <revision> --token $T && python -X utf8 scripts/rollback_slots.py restore --slot <槽名> --lock-token $T --execute; python -X utf8 scripts/work_order_lock.py release --token $T
~~~

只有决定放弃本批成果，才 `restore` 开工前的基准档。那会丢掉它之后的全部施工。

### 撤销

每个阶段 `draft` 输出的“施工员撤销”那条命令，按后做先撤的顺序撤完这一张工单。游戏要停着。没发出或已撤回的步骤会回 `TRAFFIC_NOT_DISPATCHED`，不用管。

同一路口跨工单，也要从最后一张往前撤。例如先撤 `protected`，再撤 `lanes`。

撤销只在写入的那次载入里有效。重开游戏或读档之后要改回：红绿灯相位用 `protected_left_off`、`pedestrian_off`，让行和停车用 `priority_default`，照上面的总流程再办一次。车道去向见“能办的目标”下的说明。

### 重新载入后怎么核对

换过载入后，做成的步骤不会重发，也不当作仍然有效。要按几何比对，须在载入前先另存并留一套证据。施工员另存：

~~~bash
T=$(python -c 'import uuid;print(uuid.uuid4().hex)'); python -X utf8 scripts/work_order_lock.py acquire --save-id '<save_id>' --run-id '<run_id>' --wo-id '<工单名>' --synthetic false --revision <revision> --token $T && python -X utf8 scripts/rollback_slots.py archive --lock-token $T; python -X utf8 scripts/work_order_lock.py release --token $T
~~~

`archive` 另存一份 `post-wo-…`，不占基准槽。游戏保持暂停，采数员留证据（逐条运行输出的命令）：

~~~bash
python -X utf8 scripts/traffic_live.py locate --snapshot 'logs/snapshot/raw_<run_id>.json' --observations 'logs/snapshot/traffic-r<revision>-saved' --recipe 'logs/plans/recipes/<配方>.json'
~~~

请市长在游戏菜单里载入刚存的 `post-wo-…` 档，保持暂停，不退出程序。然后采快照、再留一套证据、逐步比对。这次的快照只用来认路口，回 `CAPTURED_INCOMPLETE` 也能用。

~~~bash
python -X utf8 scripts/capture_snapshot.py --save-id '<save_id>' --run-id '<run_id>-reloaded' --revision <revision> --out 'logs/snapshot/raw_<run_id>-reloaded.json'
python -X utf8 scripts/traffic_live.py locate --snapshot 'logs/snapshot/raw_<run_id>-reloaded.json' --observations 'logs/snapshot/traffic-r<revision>-reloaded' --recipe 'logs/plans/recipes/<配方>.json'
~~~

~~~bash
python -X utf8 scripts/traffic_reload.py --wo 'logs/work-orders/<工单>.json' --op <步骤编号> --saved 'logs/snapshot/traffic-r<revision>-saved' --reloaded 'logs/snapshot/traffic-r<revision>-reloaded'
~~~

回 `VERIFIED` 才算重载后仍有效。初始化那一步不单独比对。没留证据的，重新读数看车道和相位，或到路口看。

### 要知道的事

- 主城从此依赖 Traffic 和 TLE 两个模组。停用或去掉任一个，它保存的设置会丢。
- 共用车道删掉某个去向，自行车也一起失去这个去向。
- 读数后路口改过路型（换路型、加宽、升级），要重新读数、起草。改过连接的路口，之后改路型或拆改相邻道路，也要重新读数核对。
- 游戏重开、读档或回滚后实体号会变。还没施工的旧草稿要重出。
- 独立行人相位会拉长信号周期。
- 经桥存档不能用「特拉普-正式保留」「特拉普-备用恢复」「特拉普-交通测试」这三个名字。

## 从发现到复测

| 环节 | 数据和动作 | 结果边界 |
| --- | --- | --- |
| 发现 | [优化器](traffic-optimize.md) 读取已有路口观测；可持续观察落盘文件变化 | 低流畅度、排队、回溢、死锁分别保留；一次观测不证明长期效果 |
| 建模 | [输入转换](traffic-inputs.md) 整理版本化路口、进出车道、过街、信号组和有来源的转向需求 | 不把流畅度指数当车辆数，不从路段总量猜左转量，旧图缺项仍可诊断 |
| 设计 | 比较车道转向、冲突、行人独占、保护左转、有效绿和协调偏移 | 方案时长是计算值。冲突路口应单独处置，不将理论绿带当成实测收益 |
| 审阅 | [配时差异](traffic-timing.md) 从目标节点、原生组和成员表生成交通局分块 | 原组、全部成员、偏移步数与偏移锁状态随方案一起展示。只生成草稿，不代签 |
| 执行 | 沿用 plan_parts、city_plan 和 plan_executor 的既有审批、工单锁、批前基准及点名执行 | 既有组内非主节点偏移可按市长批准的配置差异流程开发执行。写入仍须有实际项目批准。结果未定先读原址，不能盲发 |
| 验收 | 同桥读回实际控制、保留原回执，再用后样比较同一口径的队列和驶入指数 | 调用返回、控制配置相符、实际通行改善三项分开。效果不佳只报建议，不自行反复调参 |

## 可执行范围
- [TLE 信号](traffic-signals.md) 的现有组成员偏移调用发行程序集公开方法 SetMemberOffset。批准时提供原值、拟改值、全部受影响成员。发送后逐个对照，保持原有配置差异范围。整组周期仍只作诊断。
- **五项写入**（只在测试档构建和主城构建放行）。Traffic 的车道连接、专用转向、进口优先权直接写 Traffic 的保存数据，写前留底，写后读回，判不通过当场撤销，不再做原生预演。保护左转、独立行人相位由另一份限定授权覆盖，按原配置、拟改配置和影响范围办理，回读生成后的信号计划。两项结构变化不能借已有信号组偏移的批准办理，须单独批准。
- [工单与验收](traffic-execution.md) 沿用原有分块、批准、锁、基准和送后读回。离线回放使用临时构造的观测与模拟传输，分别报告请求结果、读回和重载差异。本轮没有启动游戏、对真实城市发送操作或测试真实存档。此处的代码与样例不代表主城已经换装。
- [Traffic 车道](traffic-lanes.md) 比较现场车道与已保存连接。写入只在测试档构建和主城构建放行。其他原生路口功能沿用已有入口。
- [可选桥补丁](traffic-bridge.md) 只装在同一座 CS2MCP 内。Traffic 与 TLE 各自按实际加载的程序集识别。不要把缺模组、错误版本、无可用相位或旧场景解释为道路、车道或红绿灯不存在。没有改变旧工单的审批条件。

上游资料可参考 [Traffic 修改车道的生成顺序](https://github.com/krzychu124/Traffic/blob/541052af35b3d60ed1004e1fd65a2560a894fe59/Code/Mod.cs#L87-L107)、[TLE 续作](https://mods.paradoxplaza.com/mods/128911/Windows) 和 [TLE 源码](https://github.com/bruceyboy24804/Cities2-TrafficLightsEnhancement)。发布版本、源码分支和程序集版本可能不同。离线验证不等于两款 MOD 已在本城共同运行。
