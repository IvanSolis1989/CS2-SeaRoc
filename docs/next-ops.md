# SeaRoc Next 运营变化流

`next_ops.py` 消费已经落盘的体检摘要、正式工单回执和待拍板卡。可随既有观察席的产物更新，游戏维持自身运行状态。该入口没有 CS2、桥接或写锁依赖，输出到标准输出。

```powershell
python scripts/next_ops.py --help
python scripts/next_ops.py
python scripts/next_ops.py --watch --interval 5
python scripts/next_ops.py --audit-dir D:/replay/snapshot --orders-dir D:/replay/work-orders --approval-dir D:/replay/plans --decisions D:/replay/pending-decisions.json
```

单次运行返回一个 JSON 对象。`--watch` 首次输出当前状态，之后在事件、队列、趋势或输入错误有变化时输出一行 JSON。`Ctrl+C` 结束。未升级的同一告警可以更新趋势，变化行中的 `events` 可以为空。观察器退出后只可从仍在磁盘上的摘要重建历史。

|输入|默认路径|用法|
|---|---|---|
|体检总索引|`logs/snapshot/audit_summary*.json`|读取摘要的同载入交通序列、紧急计数、核表异常和专科索引。保留历史请保留各轮摘要。|
|专科结果|总索引引用的同目录 `audit_*.json`|采用独立记录了同一原生载入和帧、运行身份一致，且文件未晚于该索引的详情。无法配对时回用摘要自身保存的严重项或预测级别。成套归档应保留原文件名和修改时间。|
|工单及批准|`logs/work-orders/*.json`、`logs/plans/*.approval.json`|读取步骤状态、发送证据、退回原因、停止原因及批准记录。匹配依据为工单和批准记录登记的计划指纹、存档、方案号和分期。|
|待拍板卡|`logs/pending-decisions.json`|读取原卡片标题、背景、建议及身份。|

### 输出

- `events` 是运营卡。每项提供 `title`、`severity`、`detail`、`action`，以及责任局 `owner`、`sources`、归并 `scope`、对象 `object` 和完整度 `completeness`。新紧急项立即出现。watch 对同类、同载入且同实体版本的重复告警保留首次、最近、峰值和观察数，升级、原因变化或明确恢复时再出卡。能核定位坐标时可归入 64 米坐标格，其它对象留在全城或无对象明细组。
- `unbound_details` 按专科文件显示缺原生帧、缺载入或身份时点不匹配的待核发现。只纳入同一存档及演练模式的资料，运行和修订按详情自身标记。`listed_count` 及 `by_source_severity` 仅统计文件实际列出的关注项，截断页的条数仍按实列。`events` 的 `OPS_UNBOUND_DETAILS` 提供一条资料提示，类型为 `diagnostic`，没有当下帧，也不参与告警升级或销警。
- `traffic_trends` 保留同载入的交通计数及有来源的人口值。仅以较新模拟帧与该载入的上一帧读数计算差值。同一帧反复运行不会添加观察。
- `work_orders` 给出批准记录匹配待办（`approval_record_matched`）、待查批准或拍板、已知被挡、已发未定、历史待对账、读回、仅回执。批准记录匹配的工单仍显示方案内容指纹待核（`plan_digest_status: UNVERIFIED`），施工资格由正常施工入口判定。真正已发未定的步骤单独提示，重编后保留旧发送记录的步骤集中对账，两者都须先查原址。`timing` 展示已知发现、定因、可办、发送、读回、效果阶段，以及编单、运行停止、暂停、等待授权和模拟等待。没有源字段的耗时返回 `null`，停手时刻只用于对应步骤的发送到运行停止时长。
- `input_errors` 给出可见的文件解析或身份错误。普通单次运行在此集合非空时仍输出 JSON，并返回退出码 1。

### 证据边界

只有同载入、较新、完整摘要的明确交通零值才销该项历史警。新地点长队首次记为 `low_flow_watch` 时，已确认的长队计数可以为零，原警保留，趋势列出待观察数。截断、缺读、缺帧和别的载入仍保留原卡。没有可追溯原生载入的结果按存档、修订、运行隔离。当前预测输出通常缺原生帧，预计状态留在原卡，待有同帧证据后再确认恢复。工单编译、发送、停止和回读分开，单独的 z3 成功行没有完整身份时应随原工单核对。直接到场核对、审批、施工及保护由原流程完成。

借鉴 Alertmanager 的显式键聚合和明确恢复语义。当前输入是本地领域 JSON，先用标准库轮询已知文件并按修改标记缓存，可直接随仓库执行。参考 [Prometheus Alertmanager](https://github.com/prometheus/alertmanager) 和 [Watchdog](https://github.com/gorakhargosh/watchdog)。

```powershell
python -m unittest discover -s scripts/tests -p test_next_ops.py
```
