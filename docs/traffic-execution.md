# 交通控制工单

交通组织局使用已保存的信号组读数生成草案。审核员与市长可以逐个核对组内成员、原偏移、拟改偏移和锁定状态。草案准备方式见 [已有信号组配时](traffic-timing.md)。

## 批准和办理

- 规划分块使用 `traffic_controls`，经过现有合并、方案校验、分期批准和编单。条目写版本化路口、明确的控制参数和步骤编号。已有信号组的偏移条目同时保存全组差异和原读数的场景、会话、载入代及帧，它们一起进入批准指纹。
- 施工席使用现有的锁、基准和点名入口。暂停后复用编单的已读原生身份和当前桥响应。桥只接收批准的同一条操作，执行器存下发送记录后提交一次。全组读回必须和已批准的拟改状态逐项相符，才记完成。
- 原生返回部分执行、读回有差异或无法确认时，工单保留未定。重跑先读回，正式发送次数为零。某一步骤已发送但后续方案改名或改参数，旧未定记录也保留。

以下是批准与编单后的施工席入口示例。替换为实际已批准工单、期次和编号。

```powershell
python scripts/plan_executor.py compile --plan <方案> --approval <批准文件> --phase <期次> --snapshot <本轮快照>
python scripts/release-tools/z3/run.py <期次> <步骤编号> --wo <编好的工单>
python scripts/plan_executor.py verify --role snapshot-analyst --wo <编好的工单>
```

## 当前可证范围

- 已有 TLE 信号组的非领头成员偏移使用市长已批准的配置差异流程。一次只改点名成员的偏移和锁定状态。原生场景或组内任何成员的当前配置不符合批准的原值时，本步零正式发送。变更后核对全组组态，运行趋势和交通改善仍要由后续实际样本评价。
- Traffic 车道连接、专用转向、优先权以及 TLE 保护左转和独立行人相位五项，只在测试档构建和主城构建放行。Traffic 直接写它的保存数据，TLE 两项使用市长批准的配置差异，写后读回判定，不通过就撤销（见[写入做法](traffic-transaction.md)）。主城怎么办见[主城怎么用](traffic-next.md#主城怎么用)。装普通构建时这五项只能读取和诊断。
- 信号其他选项的读回保留配置最大时长与生效绿灯时长的区别。诊断条目无正式发送凭据。
- 继续采用施工流程原有四项线路的读数和同载入接续。编单同帧沿用原读数。手动暂停较晚时，当前交通工步复用执行器的四项现场读数，同帧缓存避免重读。分析结果、估算配时和城市综合分数用于计划和对照。

**关联范围的限制**　若原生报告的死锁总数大于零，但位置明细缺失或被截断，现行执行器只能识别明细里能归属的对象。未列出的故障是否影响此单仍然未知，此时执行器可能发送。不能据此把未列出的对象记为已核无关。本版未增加全城否决条件。

桥支持范围按本仓适配实现和版本核对。上游机制参考 [Traffic](https://github.com/krzychu124/Traffic) 与 [Traffic Lights Enhancement](https://github.com/bruceyboy24804/Cities2-TrafficLightsEnhancement)。

## 草稿

`traffic_control_draft.py` 读现有草案及已保存的原生交通 GET 回执。输入 JSON 使用 `schema_version=1` 和 `cases` 数组，每项给出 `id`、`phase`、版本化 `node`、`observation` 文件和单项 `changes`。同一批回执来自同一独立载入。输出含原值、拟改值和影响范围，供交通组织局用正常分块与批准流程办理。

```powershell
python scripts/traffic_control_draft.py --plan $DraftPlan --cases $SavedCases --part-out $StagedTrafficPart
```

测试工单的基准和批末进度仍走现有存档工具。已有同次原生读数为隔离身份、场景和载入提供凭据，游戏端在实际保存前再核对这些请求参数。程序收到明确拒绝便关闭未定登记。传输结果不明仍走原来的 `wait` 读取，不重发。

离线回放验证工单行为和重载后的只读对账。重载会改变原生载入身份，旧工单不能再发送。重载验收须核对实际载入的存档、版本化目标和对应控制读数。五项已在测试档实测通过，主城构建还没有实机运行过。

主城不用手写 `cases`：`traffic_live.py suggest` 按路口坐标和目标生成配方，`traffic_live.py draft` 出草稿和分块。

## 同目录三档

同目录模式将「特拉普-正式保留」「特拉普-交通测试」「特拉普-备用恢复」绑定到三个各自的原生存档编号。五项实验修改只从原始「特拉普-交通测试」档执行。测试槽和归档使用 `pre_traffic_slot_1` 至 `pre_traffic_slot_5`、`pre_traffic_restore_hold` 和 `post-traffic-r…`。它们与正式槽和三个用户档分开。

测试的完整体检摘要放在 `logs/traffic-test/snapshot/audit_summary.json`。台账、备份、时序、空间登记和施工回执同样保存在 `logs/traffic-test/`。施工席仍使用同一个 `logs/work-order.lock`，标准点名入口按编单的隔离模式取锁、存基准和记录回执。

```powershell
python scripts/rollback_slots.py status --traffic-test
```

恢复需要原测试档处于获准原生场景、目标测试槽的实际 checkpoint GUID 与台账一致，并按原恢复流程办理。恢复结果以原生载入编号和实际读回为准。读回的测试产物用于验收，若需继续试验，须回到指定原测试档及其当前工单身份。旧物理独立目录模式仍沿用原物理槽和本地台账。
