# Traffic 路口车道诊断

桥支持官方 Traffic 0.2.14.2 的路口读取、诊断和写入。写入只在测试档构建和主城构建放行（见[构建表](traffic-bridge.md)），普通构建只读。桥按当前载入和版本化实体定位。程序集须已在当前游戏世界加载，且其中两个 Traffic 工具系统已注册。测试档实机已验证，主城构建还没有实机运行过。主城用法见[主城怎么用](traffic-next.md#主城怎么用)。

## 接口

- GET /next/traffic/lanes?node=123:4 返回当前汽车道连接和限转方向、实际车道优先权标记，以及独立的 Traffic 已保存连接和优先权。可传 scene 核对载入身份。查询遇到边、方向、索引或保存数据无法核实会返回具体原因。
- POST /build/preview/traffic/lanes 需要 node、scene 和一个 changes 对象。输入中的 lane 必须使用原生车道索引 0–255。edge 使用版本化的 index:version。可写的构建回配置差异和一次性 previewToken。
- POST /build/traffic/lanes 只接受同场景、同目标、同变更的那张一次性凭据，直接写 Traffic 的保存数据后读回。正式工单先登记发送意图。普通构建为 DIAGNOSTIC_ONLY，响应 applied=false、previewToken=null。

| changes.kind | 额外字段 | 诊断内容 |
| --- | --- | --- |
| connection | fromEdge、fromLane、toEdge、toLane、enabled | 核同路口的实际进出方向，比较目标连接是否存在，可为一条已批准的车道增加或移除指定出口。 |
| turn | fromEdge、fromLane、turn | 从实际连接找指定专用转向保留项。仅接受 left、straight、right、uturn。其余出口取消，至少保留一条已观察到的安全有效出口。 |
| priority | edge、lane、priority | 对照实际车道优先权。仅接受 default、right_of_way、yield、stop。 |
| rows | edge、lane、targets | 整组给出一条进口车道保留的去向（目标车道、通行方式、安全标志）。连接类删除不许单删标记为不安全的行，这种情况用它。 |

以 GET 实际返回的 scene、node 和 edge 为准。下面是一个输入形状示例。

    {"node":"123:4","scene":"<当前 GET 返回的 scene>","changes":{"kind":"connection","fromEdge":"456:2","fromLane":1,"toEdge":"789:3","toLane":2,"enabled":true}}

## 数据与边界

- 实际运行数据来自路段 SubLane 的车道方向与路口 SubLane 的 PathNode。按版本化路段及该端的原生车道索引绑定。单独返回 Unsafe、Forbidden 标记，保存配置也单独读回。
- 下一版桥：旁边建筑或小路的出入口落在路口范围内时，游戏把它的连接线接到某条路口连接的中途（LaneSystem.CreateNodeConnectionLane，带 SideConnection 标志），一端不属于相接道路。这类线单列在 sideAccessConnections，写明接到哪条连接，不混进 connections，也不影响写入。其余归不清的列在 unresolvedRoadConnections 并回 roadConnectionsComplete=false：能读，但预览、写入和写后读回仍按 TARGET_UNOBSERVABLE 拒绝并逐条列出。普通路口不带这三个字段。
- 车道用途依据原生车型、权限、车道标志和轨道预制数据。无证据的限用类型保留空值。横向序号以车道端点投影到实际道路端部切线的垂直方向确定，沿各自行驶方向从左到右分别计数。双向车道回各自序号。几何缺失、方向不一致或投影重合时相关序号保留空值。
- 车辆连接和行人过街折线采样实际 Bezier，以其原有方向返回 x/z。过街清单以原生 PedestrianLane.Crosswalk 为准，包含原生 Unsafe 标记的过街路径。两个端点都指向同一现有进路才确认归属，同时核对设计标记与生成实物。过街归属、几何或路端组成不明时返回 crosswalkInventoryComplete=false 和原因。
- Traffic 数据使用官方 DLL 的公开字段，只读取得 ModifiedLaneConnections、GeneratedConnection、LanePriority 和 DataOwner。保存的空目标列表和越限、缺失或归属错误有不同回执。只消费已加载的精确程序集，不尝试加载另一份 Traffic。
- 写入直接改 Traffic 的保存数据，做法见[写入做法](traffic-transaction.md)。写前留底；写后读回持久设置和实际生效的连接，由脚本判；判不通过就撤销。同一进口未点名的车道保持原样。
- 共用车道删掉某个去向，自行车也一起失去这个去向。
- 原始核对版本为 GitHub 541052af35b3d60ed1004e1fd65a2560a894fe59，Traffic.dll SHA256 7D6B859F3D0C5A6C6CB32FC6E831397BAF0920AE5714F1704B2E721AB6DA4AC5，程序集 MVID 64dc4c37-1d43-44b9-9c68-2aa762e2d6ae。来源见 [Traffic 0.2.14.2](https://github.com/krzychu124/Traffic/tree/0.2.14.2)、[定义字段和路口定义](https://github.com/krzychu124/Traffic/blob/0.2.14.2/Code/Tools/LaneConnectorToolSystem.CreateDefinitionsJob.cs)、[真实临时映射](https://github.com/krzychu124/Traffic/blob/0.2.14.2/Code/Systems/LaneConnections/GenerateLaneConnectionsSystem.GenerateTempConnectionsJob.cs)。

## 离线复验

在隔离检出中运行以下入口。测试在系统临时目录构建当前桥，使用指定目录中已有的游戏程序集和指定 Traffic DLL。验证范围包括用途分类、方向排序、曲线采样、过街归属及原生定义字段的正反例。纯离线复验的证明范围限于程序集接口、定义和状态比较，实际游戏调度、清场和读盘后设置保留仍须在独立测试存档验收。

    pwsh -File patches/traffic/lane-tests/Test-Lanes.ps1 -GamePath "<Cities Skylines II 安装目录>" -TrafficAssembly "<批准的 Traffic.dll 路径>" -BridgeSourceDir ".bridge/CS2MCP.Bridge"
