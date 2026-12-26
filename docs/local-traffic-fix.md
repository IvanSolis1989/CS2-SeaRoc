# 现状短段治堵的局部准入

未实机验证。用于已锁定无限资金的存档。市长点名的单段既有道路原位同宽换型，长度不超过 100 米，给批准方向增加车道并保留反向车道。工单只含一个道路替换步骤，保留两端节点、接续、灯控、过街和相邻设施。新建道路、改线、拆设施、改高速、推进模拟和划区沿用各自的入口。

1. 用原有方案审批、对比图和编单流程，明确点名本段和换型方向。批准文件的 `local_traffic` 记录 `op_id`、`scope`（`single_road_replacement`）、`evidence` 和 `target`。`evidence` 对应批准原话或出处。`target` 绑定道路实体及其版本、批准方向上的有序端点、原路型、目标路型和 `invert`。独立 TIA 回执须绑定实际工单、方案哈希及同一次轮次。
2. 在同一暂停帧采集道路实体、资产宽度、方向、两端连接、灯控、过街、保护对象和供电给排水连续性。死锁、缺水、缺电和倒灌四项须实际读到 0。能用 `local_traffic_observe.py` 读取的直接核对，桥缺字段时保留独立同帧实证及来源。相同的预制件接口、同宽或没有告警，均不足以证明附属网络等效。
3. 用 `local_traffic_run.py --preview-only` 留下真实原始预演。把原始预演与现场证据一同交 `local_traffic_admission.py admit`。成功后由专用运行命令开工。程序持局部施工锁，存滚动基准档，在同锁同帧重做真预演。只有确证无警告、拆除清单完整且无额外拆除，才发送一次换型。
4. 施工后仍保持暂停。回读车道方向、节点接续、灯控、过街、设施保留和四项停手线。桥无响应或证据待核时用 `--verify-only` 现场回查。市政接续待独立后验时，按 `local_traffic_finalize.py --describe` 提供的模板登记，再用 `--post-evidence` 核验本工单并记结果。发送后的未定工单不能再次发送；先保留现场与基准档。

```text
python scripts/local_traffic_observe.py --input 采集输入.json
python scripts/local_traffic_run.py --preview-only --order 工单.json --tia-receipt TIA.json --evidence 现场证据.json
python scripts/local_traffic_admission.py admit --wo 工单.json --tia-receipt TIA.json --evidence 完整证据.json --out 局部回执.json
python scripts/local_traffic_run.py --order 工单.json --tia-receipt TIA.json --evidence 完整证据.json --admission 局部回执.json
```

`完整证据.json` 保存前两步得到的现场读数、局部独立证据和原始 `preview`。现场核查只记录有来源的结果。`--verify-only` 加在第四条命令上。验收时用同四份文件调用 `local_traffic_finalize.py`，另加 `--post-evidence 后验证据.json`。

正式发送后首次回读若因通信失败或工具忙而中断，用 `--verify-only` 保留后续现场读数并交主控复核，工单维持结果未定。这个状态下保留基准档，禁止重发。两端的过街状态读不到时保留缺证，节点只有两臂不足以证明现场没有过街。

局部回执只适用于签批的工单身份、载入实例、实体版本、道路资产和方向。原有全城审计是普通施工和划区的依据。局部换型之后，先完成交通复测，再按补划工单本身的审批和放量条件检查是否可继续。

## .9 起的原生证据流程

1. 采数员用 `python scripts/local_traffic_observe.py --input 采集输入.json --road-utilities` 保存完整现场观察。`road_utility_observation` 来自 `/city/road-utility-evidence`，该端点限采数员的只读访问。观察保留道路实体及版本、两个端点、低压、给水和污水的各自流网、原生未取整长度和暂停身份。把完整观察原件放在证据文件的 `observation` 字段，保持嵌套原生回执和身份不变。
2. 用 `local_traffic_run.py --preview-only` 取得游戏真正执行验证的预演记录。结构项 `roadUtilityStructure` 需对应原道路和目标资产、实体版本、`invert`、同帧及实际端点，并保留原、目标的原生长度。本步骤只预演，三网保留证据可后补。四项停手线、受限施工锁、身份和批准仍须齐全。
3. 正式 `admit` 同时核三网在役流图、`gameValidated` 的原始预演以及逐类独立的保留证据。回执中的 `CONNECTED` 只证明本段两半流边；`solverFreshness` 和 `preservation` 不提供求解时效或换后保留结论。仅同宽、同资产连接类别，或预演出现目标临时结构，不足以签发局部准入。正式施工前仍以同锁重跑真预演，核原生长度、实体与四项停手线。
4. 正式换型后保持暂停。先用 `local_traffic_finalize.py --describe` 取得 `utility_observation_input`，单独保存为换后采集输入。采数员在同一载入实例运行 `local_traffic_observe.py --input 换后采集输入.json --road-utilities --after` 保存现场观察。实际新道路及其有序端点由回读识别。施工员使用 `local_traffic_finalize.py` 的 `--utility-observation 换后观察.json` 与 `--post-evidence 独立后验证据.json` 验收。三网均需同一实际新实体上的原生接续，仍须独立确认各网保留、对照原接点，并实时重核保护对象、道路控制和四项停手线。换型前的回执、换后原生状态未知或告警均不能结案。

原生证据流程对应锁定的 `1.7.0f1` 和右侧通行。原生长度不取整，超过 100 米即拒绝。读不到时按未核处理。`.9` 已实机读取现状三网和预演结构，完整换型闭环仍未实机验证。

## .10 候选的预演影响明细

`.10` 为同一个 `--preview-only` 入口增加 `result.roadReplaceImpact`。回执绑定预演帧和目标道路实体，记录游戏临时对象对应的原实体、对象类型、所有权及预演标志。清单同时覆盖原修改计数以及可能影响施工范围但未纳入旧计数的对象。

只有明细完整、计数一致，并能逐项核对为本段道路或确属该段的附属对象时，才能通过影响范围检查。触及其他正式道路、节点、控制设施、建筑，或遇到无法确认、缺项和截断，均阻断。正式换型前使用同一核对规则重新预演。

影响范围回执只覆盖游戏真预演的原生临时对象。三网的在役接续、受保护支路和建筑的换后服务保留仍须各自取得证据。仅有旁路主网可通时，须另核原路直连建筑和接点。

采数员沿用 `--road-utilities`。`.10` 在 `attachments.roadBuildings` 补录逐栋原生消费和当前接入来源。游戏有专用接入组件时优先核专用边，空边或失效就报告缺证。没有该组件时才核道路共用支路。`attachments.roadPhysicalTaps` 补录接点的原生所有者、资产和网络层，足以定位接点时仍须分别核服务归属、换型后保留和求解时效。

正式准入还核对原生直连建筑和接点清单是否完整。把每条网对清单中每个对象的独立核实写进该网的 `proof.attachments`，记录对象类别、实体与版本、结论及证据出处。结论为 `PRESERVED` 或有独立证据支持的 `NOT_APPLICABLE`。空绑定只是缺证。修后用 `--describe` 的模板逐项核对实际新路上的接入。接点由游戏重建时，模板应填同一用途的实测新实体及证据。少项、断接或无法匹配时保持暂停待核。
