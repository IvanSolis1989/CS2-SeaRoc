# 旧版车道逐字段检查记录（已停用）

以下保留 C7E77845 候选的历史分析，不得作为现行施工许可或验收条件。市长已撤销逐字段比较，旧路与设施挂接按[施工指南的 .8 现地证据](construction-handoff.md#8-现地证据)办理。

模式 unlimited。本表只适用于当前游戏构建的普通既有车道更新。核对基准为 Game.dll 的 MVID `a60b6406-9c42-47a2-b6fe-fc4cb2d36e3d`。每行的“写回”都指预演产生的临时车道会不会在正式应用时把这个字段写入旧车道。后续系统仍可重算运行值。

## 适用边界

`ApplyNetSystem.HandleTempEntitiesJob.Execute`（0x06000C12，IL_061D–06D6）对保留的原车道调用 `Update`（0x06000C18），更新标记、处理临时实体，不直接复制下面四组数据。先核版本、原件与所有者关系、临时标志和路网结构。删除、替换、合并、父对象改建以及无原件的新车道另判。不能拿普通更新分支为上述操作放行。

临时车道没有义务复刻现实交通。原路流畅度 95% 或相邻路 41%–81% 都不是某一条车道的 `m_FlowOffset`。本轮没有原件与临时车道这两个字段的配对实读。流量作业以道路的车道列表取实体，查询排除 Temp 并不能保证所有间接引用都不会碰到临时实体，也不能保证两者数值相等。

## CarLane

| 字段 | 写回 | 比较口径 | 运行值或配置来源 |
|---|---|---|---|
| m_AccessRestriction | 否 | 核有效通行限制 | LaneDataSystem.UpdateLaneDataJob.Execute IL_02bc、0430 |
| m_Flags | 否 | 核全部标志，含方向与通行规则 | LaneSystem.CreateEdgeLane、CreateNodeLane，LaneDataSystem、LaneOverlapSystem |
| m_DefaultSpeedLimit | 否 | 比基础限速，非有限数拒绝 | LaneSystem.GetCompositionData IL_0026–002b、CreateEdgeLane IL_0421、CreateNodeLane IL_0dc8 |
| m_SpeedLimit | 否 | 比生效限速，不能用实测车速代替 | LaneDataSystem.UpdateLaneDataJob.Execute、AddOptionData IL_00ff、0118 |
| m_Curviness | 否 | 比，同时核实际曲线 | CreateEdgeLane IL_0431、CreateNodeLane IL_0dfd |
| m_CarriagewayGroup | 否 | 比车行道分组 | CreateEdgeLane IL_044f、CreateNodeLane IL_0ebf |
| m_BlockageStart | 否 | 不比临时默认值，核原车道阻挡起点前后一致 | LaneDataSystem.AddBlockageData |
| m_BlockageEnd | 否 | 不比临时默认值，核原车道阻挡终点前后一致 | LaneDataSystem.AddBlockageData |
| m_CautionStart | 否 | 不比临时默认值，核原车道警戒起点前后一致 | AddBlockageData、UpdateLaneData2Job.Execute |
| m_CautionEnd | 否 | 不比临时默认值，核原车道警戒终点前后一致 | AddBlockageData、UpdateLaneData2Job.Execute |
| m_FlowOffset | 否 | 预演和回读均不比较瞬时流量偏移 | TrafficFlowSystem.UpdateRoadFlowJob.UpdateLaneFlow IL_002b–006e 写值，008c 通知寻路 |
| m_LaneCrossCount | 否 | 普通车道逐项核完整冲突表；无表、空表或 MasterLane 仍比计数。节点保留的车道回读也核计数 | LaneOverlapSystem.UpdateLaneFlagsJob.Execute IL_0b01、0c23、0ca9 |

## LaneSignal

| 字段 | 写回 | 比较口径 | 来源 |
|---|---|---|---|
| m_Petitioner | 否 | 不比当前申请通行者 | 导航 UpdateLaneSignalsJob.Execute、TrafficLightSystem.ClearPriority |
| m_Blocker | 否 | 不比当前阻挡者 | TrafficLightSystem.GetNextSignalGroup、IsEmpty |
| m_GroupMask | 否 | 比信号组 | TrafficLightInitializationSystem.InitializeTrafficLights IL_00c0 |
| m_Priority | 否 | 不比即时请求优先级 | 导航请求、ClearPriority IL_002e |
| m_Default | 否 | 比默认优先级 | InitializeTrafficLights IL_00c8 |
| m_Signal | 否 | 不比当前灯色 | TrafficLightSystem.UpdateLaneSignal IL_007a–014d |
| m_Flags | 否 | 比 CanExtend 和 Physical，拒绝未知位 | InitializeTrafficLights IL_00e2–00fb |

## ParkingLane

| 字段 | 写回 | 比较口径 | 来源 |
|---|---|---|---|
| m_AccessRestriction | 否 | 不拿临时默认值比，核生效限制与原件读回 | ParkingLaneDataSystem.UpdateLaneDataJob.Execute IL_0182–019D |
| m_AdditionalStartNode | 否 | 有额外接入时核完整路径与实际版本化连接 | LaneSystem.CreateEdgeLane、LaneConnectionSystem.FindLaneConnectionJob.FindLaneConnection、FindParkingConnection |
| m_Flags | 否 | 比车位结构和真实进出条件，分开处理接驳、政策与出租车实时通知位 | CreateEdgeLane、CreateObjectLane、LaneConnectionSystem、ParkingLaneDataSystem、ResourceAvailabilitySystem |
| m_FreeSpace | 否 | 不比瞬时余位，另核车位尺寸、间隔、方向、曲线、冲突和原有车辆 | ParkingLaneDataSystem.CalculateFreeSpace 0x06004223 |
| m_ParkingFee | 否 | 不比临时收费，回读原件收费应保持 | GetParkingStats 0x0600421E IL_03A8–0444 |
| m_ComfortFactor | 否 | 不比临时舒适度，回读原件值应保持 | GetParkingStats IL_0301–0345 |
| m_TaxiAvailability | 否 | 不比出租车实时可用性 | ResourceAvailabilitySystem.ApplyTaxiAvailabilityJob、RefreshTaxiAvailabilityJob |
| m_TaxiFee | 否 | 不比临时出租费用，回读原件费率应保持 | ParkingLaneDataSystem.UpdateLaneDataJob.Execute IL_019D–01A6 |

原生 `LaneConnectionSystem.OnCreate`（0x060044DD，IL_0063–00C1）筛掉临时宿主。仅在临时端尚未生成连接、两端都声明 FindConnections、原端有完整真实连接且临时端没有另一个接驳时，才按该机制区分。保留车道端点、曲线位置和启用的辅助路径，不能凭缺字段认作已接入。FindConnections 影响车位尺寸，不能与运行标志一起去掉。正式原件的禁停、允许进出和接驳仍须读回。

## LaneObject

| 字段 | 写回 | 比较口径 | 来源 |
|---|---|---|---|
| m_LaneObject | 否 | 临时列表空不代表实际没车。按实体编号和版本核原车道成员，正式后核驻车归属与是否消失 | LaneSystem 生成车道，ParkingLaneDataSystem 整理占用，FixParkingLocationSystem 可重定位或移出 |
| m_CurvePosition | 否 | 同时核两个位置分量，不能只用 LaneObject.Equals；停车车辆还核 ParkedCar 的车道与位置 | LaneObject.Equals 只看实体，FixParkingLocationSystem 按实际位置恢复停放 |

以上为施工影响核验。不能从车道结构通过推断交通畅通、收费合理或停车容量充足。
