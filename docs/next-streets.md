# 路谱、车道与信号

`next_streets.py` 读取保存好的本地文件，输出六类路谱、当前配置对照和离线规划建议。生成的 `native_plan_fragment` 可供对口规划局纳入原有方案流程。`junction_design` 中的 Traffic 接续和 TLE 相位保留为设计资料。它们目前没有本仓可用的原生读写接口。

## 六种路谱

| 设计 | 断面设计宽度 | 原生替代 | 区划收边方向 |
|---|---:|---|---|
| 居住慢街 | 16 m | Small Road | 保留双侧 |
| 学校街 | 16 m | Small Road | 双侧 |
| 沿街商业 | 24 m | Medium Road | 保留双侧 |
| 公交走廊 | 24 m | Medium Road | 双侧 |
| 港区重载 | 32 m | Large Road Divided | 双侧 |
| 滨水景观 | 24 m | QuayMedium | 示例以右侧为水侧 |

每张 JSON 卡附断面从左到右的槽位用途、前进或反向、宽度、步行骑行、停车、铺装、行道树、三网设计意图与替代差异。宽度为规划值。原生替代可经已有的 `prefab_info.py` 保存资料后，在离线报告对照实际预制件宽度。例如，分隔带会改变原本的进出方向，普通 Medium Road 也不会自动增加独立公交车道。每次修订自定义路型另起名称与 ID，保留原配置和已部署路型。

只生成示例。

```powershell
python scripts/next_streets.py --demo --out streets-demo.json
```

使用 Road Builder 保存的单个 JSON 或一组配置所在目录。Windows 原目录通常位于用户数据的 `ModsData/RoadBuilder`。读取目录本身，或在交通试验副本使用复制出来的配置。

```powershell
python scripts/next_streets.py --road-builder .\road-builder-copy --prefabs .\prefabs.json --out streets-comparison.json
```

本机离线验证覆盖实际保存的 39 份道路配置，另识别 1 份轨道、1 份步道。本入口读取实测本地第 5 版 `RoadConfig` 的 `ID`、`OriginalID`、`Category`、`Addons` 和按顺序排列的 lane slots。保留原始选项和 `Invert`。车道、步道、停车、路肩和中分带中可解释的内置组会提取供对照。未解析的直接 section、自定义组、宽度和格式版本分别保留未知或报错。Road Builder 还可能补入边部、中分带与组合槽，找不到原变体时也可能采用其他变体。`requested_width_m` 只描述配置槽宽，`resolved_road_width_m` 仅取同名 ID 的原生预制件资料。道路开关有给水管、电缆和电缆须升级等选项，三网是否随改型或重载保持须另有真实依据。 [本地存储源码](https://github.com/JadHajjar/RoadBuilder-CSII/blob/ceae1d9b1163825f1511a790c2b0b9c97588a948/RoadBuilder/Utilities/LocalSaveUtil.cs) · [车道组](https://github.com/JadHajjar/RoadBuilder-CSII/blob/ceae1d9b1163825f1511a790c2b0b9c97588a948/RoadBuilder/LaneGroups/CarGroupPrefab.cs) · [断面生成](https://github.com/JadHajjar/RoadBuilder-CSII/blob/ceae1d9b1163825f1511a790c2b0b9c97588a948/RoadBuilder/Utilities/NetworkPrefabGenerationUtil.cs)

`SECTION_COMPARISON_MATCH` 表示槽类型、方向、宽度、配置铺装与已读的整体断面宽度符合该卡。树、停车组合、三网、区划侧与原生通行能力仍按各自字段核对。报告写至新文件，输入目录内不可写报告。部分配置解析失败时报告仍保留成功项和失败明细，退出码为 1。

## 现行方案建议

`--design` 输入 JSON 可带 `zones_off` 数组和可选 `junction`。每条 `zones_off` 指向明确的现状路段，`side` 从拟议段的 `from` 看向 `to`。如设计由右岸改为左岸，先核清实际 `from/to` 后再填写对应侧。现有执行器负责在解析到反向实路时翻转侧别。曲线应带原 `controls`，重叠层位带原 `y`。保留同路段其他升级件时可用 `include_upgrades` 同条列出，经原有流程判断该组合是否适用。

```json
{
  "zones_off": [
    {
      "id": "school-curb",
      "phase": 2,
      "side": "right",
      "segments": [{"prefab": "Small Road", "from": [80, 16], "to": [160, 16]}]
    }
  ]
}
```

`zonesOff` 使用现有道路升级语义，需要当前桥的 `roadUpgradeEdit`，和已有地块退区分别处理。它既非新建道路参数，也不证明已长建筑保留。既有道路升级为覆盖写，由方案在同条处理保留项。仅建议原生单项时可写 `junction.native`，包含 `id`、`phase`、`mode` 与可选的进口 `approaches`，字段沿用 `city_plan` 的路口控制。路口位置用 `junction.at`。原生方案片段仍经现行方案校验、批准和预演，工具不登记批准或生成工单。

## 车道语义、相位设计与读回

路口的 `save_id`、`load_generation`、`network_revision` 和版本化 `node` 指向所用道路拓扑。 `approaches` 列出语义进口 ID、版本化 `road`、离开路口的 `bearing`（+z 为 0°，+x 为 90°）、各方向以驾驶员从左到右排列的 `incoming`、`outgoing` 用途。车辆转向引用当前的进口和出口车道序号（从 1 起）及用途。相位用 `serves` 引用转向或过街 ID，`green_s` 和 `clearance_s` 明确为设计秒数。样例包含保护左转和独立行人相位。

```json
{
  "id": "north_left",
  "kind": "vehicle",
  "from": {"approach": "N", "lane": 1, "use": "general"},
  "to": {"approach": "E", "lane": 1, "use": "general"},
  "path": [[-1, 5], [-1, 2], [1, -1], [5, -1]]
}
```

行人用 `kind: "crosswalk"` 和 `approach`；几何是可选的本地米制折线。报告标出相位内的共用驶出车道、折线相交或接触、几何未核，以及没有得到相位服务的转向。折线冲突只覆盖所给路径，不推断车身扫掠、接续可用性、清空时长或实机信号安全。TLE 配置并非设计秒数直接写入的工具契约。

Traffic 管车道接续，TLE 管自定义相位。同一节点选择 Traffic 后，不同步生成原生禁转。TLE 与 TTE 也不得同时接管同一信号。已有原生过街可以作为不同功能保留，一旦拟撤销的过街仍被相位引用，工具报冲突。道路布局变化可能让旧车道连接失效，应按更新后的路口重新绑定。 [Traffic 已知限制及兼容性](https://github.com/krzychu124/Traffic#known-issues-and-limitations-in-the-current-version) · [TLE 续作调度源码](https://github.com/bruceyboy24804/Cities2-TrafficLightsEnhancement/blob/7e584bc9bb1381d9c8036185e383879362e12a09/TrafficLightsEnhancement/Mod.cs#L55-L74)

```powershell
python scripts/next_streets.py --design .\design.json --readback .\observed-junction.json --out junction-comparison.json
```

读回文件使用与 `design.junction` 相同的局部结构，另外注明 `source`（`export` 或 `manual`）、`source_ref`、`observed_frame` 和 `scope_complete`。工具对比版本化道路、几何方向、车道顺序及用途；绑定一致才逐项对照车辆转向和过街，并核对相位顺序、所服务的转向或过街及时长。两边的项目标签可不同。无信号相位时同样对照过街，报告用 `crosswalk_missing` 和 `crosswalk_extra` 列出缺少和多出的过街所在进口。读回缺 `movements` 清单或来源范围不完整时报告未核。读回对照不写入模拟器、Mod 配方、正式计划或回执，也不增加施工前动作。
