# 既有绿波组的单路口配时调整

交通组织局用桥已保存的信号组观测和明确指定的原生偏移步数，生成配时差异和规划分块。审核员可以逐路口核对组内全部成员、原偏移、拟改偏移和锁定状态。计划条目保存完整的 `configuration_diff.before` 和 `configuration_diff.proposed`，其中只有点名成员的偏移和锁定状态可变。场景、会话、载入代和观测帧随 `configuration_source` 一起进入方案指纹。执行器沿用这份已审批的差异。

## 离线准备

使用授权角色通过现有只读入口保存的 `/next/traffic/signals` 响应，保留 schema、status、版本化节点、场景、原生帧、载入代和会话字段。以主控指定的新草拟阶段和新条目编号出分块。选定目录下已有交通局分块时，保留原件，由交通组织局在草稿副本中合并。

```powershell
python scripts/traffic_timing.py --observation signal-before.json --node 102:3 --offset-steps 21 --plan stage/plan.json --phase 2 --id GW-02 --part-out stage/plan.parts/traffic-control-agent.json
python scripts/plan_parts.py check --plan stage/plan.json --part stage/plan.parts/traffic-control-agent.json --snapshot saved-snapshot.json --phases 2
```

第一条命令在标准输出列出供审核的资料，`--part-out` 可选，接受指定目录中的新分块文件。状态为 `REVIEW_REQUIRED`，原批准记录和正式工单继续由各自入口维护。组或成员读数不完整、节点版本与原观测不符、目标是首领节点或偏移越界时，草稿会指出拒绝原因。计算模式、组状态、相位读数和不可观测字段随它们的原值保留。完整组中其余成员的配置计划保持原值；实际交通效果需按原有口径复测。

## 模型秒值与原生步数

可选 `--optimizer traffic-optimize.json --corridor eastbound-demo` 在审阅报告附上同存档、同载入、同帧、同版本化节点的模型参考。执行参数仍来自明确填写的 `--offset-steps`。模型参考仅解释计量，走廊的相位锚点及配时可比性另由交通局核对。

PDX #128911 发布包 1.3.1.0 中程序集版本为 1.2.0.0 的 DLL 在 `Utils.SyncRoute.SecondsPerStep` 使用约 1.0666667 个配时秒每步。模型的 22.5 秒约等于 21.09375 步，最近的整数 21 步约可表达 22.4 配时秒，舍入偏差约 −0.10 秒。模型周期 80 秒约合 75 步。若候选步数达到原生周期上界，报告会标范围无效；例如 75 步原生周期内，79.9 秒转换后最接近 75 步，已超出 0–74 的范围。演示和可选参考的结果均不自动填入工单。 [TLE 上游项目](https://mods.paradoxplaza.com/mods/128911/Windows) [SUMO 信号协调模型](https://github.com/eclipse-sumo/sumo/blob/main/docs/web/docs/Simulation/Traffic_Lights.md)

## 交接

现有交通组织局分块经 `plan_parts check`、正式合并、审核及市长批准后，由施工席走正常工单。市长批准的既有组偏移适用差异确认方式，按获批原组状态和拟改组状态对应同一步，单发后逐成员回读。结果未定时沿用原防重和停手规则。相位、周期、组成员和路口接线调整各走原有审批和原生能力。

`python scripts/traffic_timing.py --demo` 输出合成两口的完整对照，以及已同值锁定、错节点版本、偏移越界和桥读数不可用的拒绝例。
