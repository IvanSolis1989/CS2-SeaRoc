# 货港航道和机场接路的预演证据

适用于现用 `.10` 的已保存回执。两项离线核对只作诊断，实际施工须另走批准、TIA、工单和现场验收。四项停手线仍在首次读到异常时停手。

施工员在原有、已获授权的 `plan_executor.py preview` 命令上增加 `--retain-access-evidence`，用新的输出路径保存各变体的 `access_evidence`。只在确实调用原生预演时记录该次请求及响应的指定字段，保留缺项、截断和采样时的上下文。已保存的旧摘要无法补回当时丢失的明细。离线检查时逐次核对，不能把暂停前观测帧当成响应自身的帧号。

## 货港

```text
python scripts/seaway_preflight.py --candidate CANDIDATE.json --port-preview PREVIEW.json --port-prefab PORT.json --seaway-prefab SEAWAY.json --network GRAPH.json --terrain TERRAIN.json --tiles TILES.json
```

候选文件顶层填 `save_id`、`run_id`、`synthetic`、`revision`。另给 `port` 对象，含 `op`、`prefab`、`x`、`z`、`rotation` 和可选 `variant`。`seaway` 对象填 `prefab`、`layer`、从水侧接点向外排列的 `points` 坐标对数组。已知尾节点时给 `tail` 的 `index` 和 `version`。多窗口的 `--network` 和 `--terrain` 可重复。未确定的港口水侧位置仅可当作候选几何，不能填作原生接入证明。

先核港口本体的实际吸附姿态和货船水侧端口，再核现有航道的端点与拟接路径。航道类型取自 `/prefabs/info` 的具体资产。当前已核的 `Medium Seaway` 为 `WaterwayPrefab`，所需层和可连接层均为 `Waterway`，宽 210 米，偏移范围为 0，单段上限 1,000 米。这些数值随资产版本复核，禁止直接套给渡轮水道。

现有边可由路网读数按版本化实体、节点和曲线核对。候选的 `observation` 保存 `frame` 和 `load_identity`。路网证据使用带同一存档身份的守卫 GET 回执，`observation.start` 和 `observation.end` 均须与候选的采样帧和载入身份一致。缺少原始时间或身份时保留为 `SOURCE_UNBOUND`，禁止事后补造。桥按边中点筛选小范围查询，区域内空结果不足以证明没有穿越该区的长边。海运线路的外联站点、港区中心及水深格网不能代替泊位实际端口。每一段都需要核水域、已购地、桥下净空、岸线及受保护对象。最后还须核对货船线路实际寻路和靠泊。

现版总规缺少船道专用类型。桥的 `RequestHandlers.Network.cs` 可检查 `NetData` 和网络相容性。要接入专门预演，还需在该处核水道资产与实际水面、限制路径和原生首尾接点，在 `BridgeRoadToolSystem.Network.cs` 读取临时生成的实际边、吸附及相连状态。证据不足时保留人工接管。

## 机场

离线核对已有预演文件，选择机场步骤和接路步骤各自所在的变体。道路按预演记录的完整操作编号选择。

```text
python scripts/airport_access_preflight.py --facility-id FACILITY --road-id ROAD --facility-variant 0 --road-variant 0 PREVIEW.json ROAD_PREVIEW.json
```

分开的设施预演和道路预演会各自清场。同一变体或同一暂停帧只表示相应上下文。原生车行挂接、短路与内置铁路的交叉以及连带拆除，都须在两者同时存在的临时场景内验证。已建建筑可按实体从 `/buildings/net-ports` 查实际端口，预制件外形、单体落点和到最近路缘的估计距离只用于定位。

## 桥端联合验证缺口

现有 `BridgeToolSystem.cs` 和 `BridgeRoadToolSystem.Network.cs` 分别处理设施及网络。新联合入口须在同一临时场景生成整组对象，按预制件、实际姿态、所有者和子网确定唯一目标，读取路口、轨道、船道和保护对象的真实关系。无论成功、拒绝、超时或异常，均须走清除路径并核实临时实体、定义及错误标记无残留，相关正式对象与基线相符。未核实清场、同载入同帧或完整明细时保留未知。现版没有签发这种联合结果的入口。

## .12 同一临时场景候选（未实机验证）

施工员先核对已授权预演的方案、草稿和本次普通工单身份。只有现场已暂停、选速和有效速度为零、四条停手线实读为零、工具空闲且无残留时才可进入。使用已取得的真实单写锁，结束时按工单流程释放。仅对明确报告 `hubJointPreview` 的匹配版本使用专用预演入口。每条命令只尝试一次，保留独立的新结果文件。

```text
python scripts/hub_joint_preview.py probe --plan P.json --request PROBE.json --lock-token TOKEN --out PORTS.json
python scripts/hub_joint_preview.py joint --plan P.json --request JOINT.json --lock-token TOKEN --out JOINT-RESULT.json
```

可另给 `--draft`。请求中的 `identity` 包含 `save_id, run_id, wo_id, synthetic, revision`，`expected` 包含 `sessionGuid, loadGeneration, frameIndex, editsSinceCheckpoint`。按 `facility_id` 取唯一设施。货港用 `kind=seaway` 与 `CargoHarbor01`，机场用 `kind=airport-road` 与 `InternationalAirport01`。

第一次在临时场景核设施的原生入口、实际吸附和清场证据。临时实体只在该次调用中有效。联合请求再给 `anchor`（实际既有节点的 index 与 version）及 `segments`，从设施一侧排至该节点。每段提供 id、prefab、start 和 end，水平坐标为 x、z。只有最后一段 end.node 使用已核的 `index:version`。候选最多 12 段，货港航道限同型无高差直线段。联合预演重新生成设施和接入链，必须在这一场景内验证真实相接。遇到拒绝、超时、现场改变或清场证据不完整时，保持暂停并核对该次回执。

结果只用于原生接入预演。通航水域全宽、净空、实际运营、全城健康、审批、施工前 TIA 和正式施工仍需各自证据。正式建设不得使用临时实体编号。
