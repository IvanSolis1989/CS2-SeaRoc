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
