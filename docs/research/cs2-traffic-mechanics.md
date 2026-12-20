# CS2 原版交通机制研究笔记（交通组织、信号、车道、停车、养护与寻路）

> 调研日期：2026-12-19。范围：Cities: Skylines II **原版游戏 + 官方补丁/官方 DLC 资产**，不含 mod、前作 Cities: Skylines 1 或现实工程规则。
> 用途：作为 `docs/manual/15-traffic-control-and-lanes.md` 的机制研究底稿，并核对 01/03/04 等分册的 CS2 机制边界。
> 方法：`cities2-kb` 本地语料（wiki、research、安装版游戏百科）、仓库内现有手册/工具契约、`vendor/cities-skylines-2-mcp` 源码，以及本机安装版 `Game.dll` 的只读元数据与 IL 抽查。未读取 `logs/snapshot/raw_*.json`；未改动任何代码、手册或配置。
> 重要时间边界：本地 wiki 语料抽取时间为 2026-05-02 至 2026-12-05，部分页面（尤其 `Traffic`、`Roads` 若干节）自带“outdated/pre-release”标记；安装版 `Game.dll` 文件时间为 2026-11-11（Steam manifest buildid `26404411`，SHA-256 `F076DF4B70AA0F21A80345E03A052CA2273BC6754F41DAB7E63D837837A43745`）。下文对版本敏感项均标注证据等级。

## 0. 结论速览

1. **原版交通灯是“自动控制 + 玩家选择控制方式”，不是现实意义上的可编程信号机。** 玩家/游戏路口工具能做的是：给路口启用交通灯、移除交通灯、设全向停车（All-Way Stop）或恢复游戏自动选择；语料、CS2MCP 契约与官方 AMA 均未给出“逐路口编辑相位、绿信比、周期、黄灯时长或绿波协调”的原版界面。官方 AMA 明确把“精确的逐路口配时”视为更适合 mod 的专业控制。`[kb: roads §Road services/Road Attachments; kb-enc: trafficlights, trafficsigns; kb-research: iceflake-studios-reddit-ama §Traffic and transport behavior; code: vendor/cities-skylines-2-mcp/mcp-server/src/index.ts:1870-1877 + CS2MCP.Bridge/RequestHandlers.Junctions.cs:15-81]`
2. **信号灯并非只在“有灯/无灯”二态间静态轮转。** 安装版 `Game.dll` 中存在按路口节点的 `TrafficLights` 运行态（当前/下一信号组、信号组数、计时器、状态机）以及按车道组的 `LaneSignal`（Stop / SafeStop / Yield / Go，`CanExtend` 等）；`UpdateTrafficLightsJob` 会按车道请求、优先级与组掩码选择并推进信号组。该结论来自二进制元数据/IL 抽查，属于**版本敏感的技术补充**，不是公开 API 承诺。`[bin: Game.dll 2026-11-11, Game.Net.TrafficLights, Game.Net.LaneSignal, Game.Net.LaneSignalType, Game.Simulation.TrafficLightSystem, .UpdateTrafficLightsJob]`
3. **道路表里“Can have traffic lights”只出现在 ≥3 条机动车道的道路资产上；2 车道/1 车道/砂石/巷弄/两车道停车道路/两车道高速未标注。** 锁定版本的 CS2MCP 路口节点控制还要求节点连接 ≥3 条道路。两车道路口在 UI 里是否被硬拒绝仍需实机确认。`[kb: roads §Road types; code: RequestHandlers.Junctions.cs:38-50]`
4. **转向限制可玩家设置，车道箭头不能任意手绘。** 原版道路附件允许在路段末端加/删 No Left Turn、No Straight Ahead、No Right Turn（以及 Stop Sign、斑马线、宽人行道/草地、树、隔音屏障、公路照明）；百科明确说设置 No Turning 标志后**车道标线随之改变**。未发现原版“逐车道手动画箭头/设专用转向车道”的工具；左转/右转/直行/掉头能力由 `Game.Net.CarLane` 的车道标志与路口几何生成。`[kb-enc: trafficsigns; kb: roads §Road Services/Road Attachments; bin: Game.Net.CarLaneFlags (Forward, TurnLeft, TurnRight, GentleTurnLeft/Right, UTurnLeft/Right, Roundabout, ...)]`
5. **Patch 1.7 的“反向车道方向”是玩家工具；同一补丁的“限制车辆类型”是资产编辑器组件设置。** 1.7 在 Base Game Changes > Gameplay 增加：建造定向道路时反向车道方向、Replace 模式支持 Flip/Reverse 及未绑定键位；在 Editor 增加：`Car Lane` 组件的 restricted vehicle types 设置，供资产创作者在寻路中排除特定车辆类型。玩家层面的车辆禁行另有区政策/道路升级，不等于逐车道任意配车型。`[kb: patch-1-7 §Base Game Changes > Gameplay / Editor]`
6. **限速由道路资产预置 + 少数政策决定，未发现“任意逐路段数值限速”原版工具。** 城市道路速度档为 20/30/40/50/60/80/100/120 km/h；`High-Speed Highways` 城市政策取消高速限速、提高流量但增加噪声和轻微增加事故率；`Speed Bumps` 区政策降低区内车速、降低事故和噪声。`Highway rules` 是所有 Highways 类道路的表列属性，但精确运行时语义在语料中未充分说明，标“部分未确认”。`[kb: roads §Road types; kb: policies §City policies/District policies; bin: Game.Prefabs.RoadPrefab.m_SpeedLimit/m_TrafficLights/m_HighwayRules, RoadFlags.UseHighwayRules]`
7. **路内停车、路侧占道和停车费都是实际模拟对象。** 有专门的斜列/垂直停车道路与停车巷；路侧装饰、宽人行道/草地、自行车道会替换或移除路侧停车位；区政策 `Roadside Parking Fee` 和停车场/停车楼 `Parking Fee` 可按 ₡1–50 调价，停车可用性与停车费进入路径/方式选择。`[kb: roads §Road types/Parking spaces/Road Services; kb: policies §District policies/Building policies; kb-enc: roadsidedecorations; kb-research: everything-new-bike-patch-tutorial §Path Comfort can outweigh a shorter route]`
8. **寻路的稳定核心是 Time / Comfort / Money / Behavior 四维，但具体权重和 U-turn/选道规则多次被补丁调整，不能写死数值。** 1.5.9 减少不必要 U 形掉头和临近路口才选转向车道；1.6.0 再次修改合法/非法掉头成本，并按工作/上学/购物/休闲分别限制寻路范围；1.0.13 增加高速非法掉头代价。1.2.5 修复绿灯无故减速、让挡住交叉车流的车辆优先驶出路口、修复多车道环岛不必要消失。`[kb: traffic §Route selection (outdated pre-release); kb: patch-1-5-x §1.5.9f1; kb: patch-1-6-x §1.6.0f1; kb: patch-1-2-x §1.2.5f1; kb: patch-1-0-x §1.0.13f1]`
9. **事故率、道路状况、除雪、天气/灾害与道路维护是联动的，但只宜写定性机制。** 路况差/积雪会降低车速、提高事故率；Road Maintenance Depot 负责养路、除雪、清除事故残骸并做事故后清理；警察、消防、医疗按需响应。Hail Storm 会扰乱交通，灾害可引发事故和堵路，开启桥/升降桥会因船舶通过临时中断道路交通。雨/雾的具体事故系数未在语料中给出（未确认）。`[kb: roads §Road services/Road maintenance depot; kb: climate §Months and seasons/Natural disasters; kb-enc: trafficaccidents, extremeweather, drawbridges, liftbridges]`
10. **公交/电车/自行车有原版车道与设施，但没有“现实信号优先”那套可编程控制。** Bus lane 可在部分道路用 Replace 工具加入，存在独立 bus lane 资产；Bus Stop 会在路边生成短停靠车道，线路自动跟随正确车道。Tram track 可独立铺或 Replace 到现有道路（高速公路、巷弄、砂石路和部分桥梁不可加），分单线/双线。On-road bicycle lane 是道路升级并替换平行路侧停车，骑行需目的地停车并受舒适度/限制约束。未发现原版 dedicated bicycle/tram signal priority 操作项（未确认，不应写成可执行步骤）。`[kb: roads §Road construction and tools/Road services; kb-enc: busstops, buslines, tramtracks, tramdirections, tramstops; kb-research: everything-new-bike-patch-tutorial §Findings]`

## 1. 证据代号与版本说明

| 代号 | 含义 | 位置 |
|---|---|---|
| `[kb: page_id §section]` | cities2-kb wiki 语料（`cities2-docs`） | `vendor/Cities2-MCP/cities2_mcp/data/index/`；页面 URL 见 §12 |
| `[kb-research: page_id §section]` | cities2-kb research 报告/官方视频整理（`cities2-research`） | `vendor/Cities2-MCP/cities2_mcp/research_data/` 与 `cities2-research/reports/` |
| `[kb-enc: entry_id]` | `cities2-kb` 从本机安装版 `Locale.cok` 读出的游戏内百科条目 | `<USER_HOME>\AppData\Local\Cities2-MCP\cache\game-encyclopedia\entries.jsonl` |
| `[code: path:lines]` | 仓库内 CS2MCP 桥/工具源码（只读契约与游戏组件调用） | `vendor/cities-skylines-2-mcp/` |
| `[bin: Game.dll ...]` | 安装版 `Game.dll` 只读元数据/IL 证据 | `<LOCAL_PATH> Skylines II\Cities2_Data\Managed\Game.dll`（SHA-256 见文首） |
| **未确认** | 语料/工具/二进制抽查不足以证实，不得写入手册作硬规则 | — |

**证据等级提示**：wiki 的 `Traffic` 页面多节标注 outdated（pre-release）；`Roads` 的 `Directions`、`Road Attachment` 等节最后核对版本为 1.0；`Roundabouts` 为 1.1。补丁页 1.5/1.6/1.7 与 AMA、Bike 教程 research 较新。凡是旧页面细节与补丁冲突之处，以下文补丁为准。

## 2. 信号灯与路口控制（原版实际机制）

### 2.1 哪些道路/路口可设信号灯

| 事实 | 证据 | 边界/未确认 |
|---|---|---|
| 道路类型表列 `Can have traffic lights` 的资产全部为 ≥3 条机动车道的道路（如 Three-Lane Asymmetric、Three-Lane One-Way、4/5/6/7 车道道路、4 车道停车道路、部分 4 车道以上桥/码头）；Two-Lane Road、1/2 车道 one-way、Gravel、Alley、2 车道停车道路、2 车道 Two-Way Highway 等未标 | `[kb: roads §Road types]`（按页面表逐行抽取：78 条资产记录，含桥/码头/DLC 变体） | 两车道路口在 UI 中是否被硬拒绝、是否能被脚本强开，**实机未确认** |
| `RoadPrefab` 有 `m_TrafficLights`、`m_HighwayRules`、`m_SpeedLimit` 字段；`RoadFlags` 含 `PreferTrafficLights`、`UseHighwayRules` | `[bin: Game.Prefabs.RoadPrefab; Game.Prefabs.RoadFlags]` | 字段存在不等于所有道路可手动加灯；以 prefab 数据为准 |
| 锁定 CS2MCP 路口控制写工具针对“节点”：要求节点连接至少 3 条道路；模式为 `lights` / `nolights` / `stop`（all-way stop）/ `default`（游戏自动选择）；修改会重建该路口，工具说明要求先存档 | `[code: vendor/cities-skylines-2-mcp/mcp-server/src/index.ts:1870-1877; RequestHandlers.Junctions.cs:38-81]` | 3 条道路是节点工具门槛，不等于车道数门槛；两者是不同条件 |
| 道路附件可对交叉口添加/移除交通灯和 Stop Sign | `[kb: roads §Road services/Road Attachments; kb-enc: trafficlights, trafficsigns]` | — |

### 2.2 玩家可以控制什么

- **可以**：在合格路口启用交通灯、移除交通灯（强制无灯）、设为全向停车（All-Way Stop）、恢复游戏自动判断；在路段端部添加/移除禁左、禁直行、禁右标志；添加/移除斑马线、宽人行道、草地、树、隔音屏障、公路照明等。`[kb-enc: trafficlights, trafficsigns; kb: roads §Road services/Road Attachments; code: RequestHandlers.Junctions.cs:15-81]`
- **不可以（原版界面）**：为单个路口编辑信号相位序列、周期时长、绿信比、黄灯/全红时长、协调相位差/绿波带宽，或按进口道/时段设定信号配时。`[kb-research: iceflake-studios-reddit-ama §Traffic and transport behavior（Timo 把精确的逐路口配时归为 mod 擅长的专门控制；官方先做自动逻辑的简单改进）]`；CS2MCP 的路口工具只映射 `TrafficLights / RemoveTrafficLights / AllWayStop` 三个组件标志，没有相位/配时参数 `[code: RequestHandlers.Junctions.cs:15-18]`。
- **不能把“无相位编辑工具”过度外推**：游戏内部仍有自动信号组和计时器（见 2.3），且不同路口/道路可产生不同组数、不同等待与延长；只是玩家不能直接编程这些参数。

### 2.3 自动信号的实际运行形态（安装版二进制证据）

以下是为填补“红绿灯到底自动还是手动”的空白，对安装版 `Game.dll`（2026-11-11）做的只读元数据/IL 核查。它是**版本敏感的内部实现**，适合作为机制判断的佐证，不应写进手册充当稳定 API：

- 节点运行时组件 `Game.Net.TrafficLights` 字段：`m_State`、`m_Flags`、`m_SignalGroupCount`、`m_CurrentSignalGroup`、`m_NextSignalGroup`、`m_Timer`。`Game.Net.TrafficLightState` 的值名：`None, Beginning, Ongoing, Ending, Changing, Extending, Extended`。`TrafficLightFlags` 含 `LevelCrossing, MoveableBridge, IsSubNode`。`[bin: Game.Net.TrafficLights/TrafficLightState/TrafficLightFlags]`
- 车道级信号 `Game.Net.LaneSignal` 字段：`m_Petitioner`、`m_Blocker`、`m_GroupMask`、`m_Priority`、`m_Default`、`m_Signal`、`m_Flags`；`LaneSignalType` 值：`None, Stop, SafeStop, Yield, Go`；`LaneSignalFlags` 值：`CanExtend, Physical`。`[bin: Game.Net.LaneSignal/LaneSignalType/LaneSignalFlags]`
- `Game.Simulation.TrafficLightSystem.UpdateLaneSignal` 的 IL 表明：按 `m_CurrentSignalGroup/m_NextSignalGroup` 的位掩码给车道组写 `Yield/Go/Stop/SafeStop`；`UpdateTrafficLightsJob.GetNextSignalGroup` 会遍历车道信号，按 `m_Priority`/`m_Blocker`/`m_GroupMask` 及 `CanExtend` 选择下一信号组；`UpdateTrafficLightState` 用 `m_Timer` 推进 `Beginning→Ongoing→…→Ending/Extending/Changing` 等状态。`[bin: Game.Simulation.TrafficLightSystem.*; .UpdateTrafficLightsJob.* （IL 抽查）]`
- 初始化 `InitializeTrafficLightsJob` 同时有 `ProcessVehicleLaneGroups` 与 `ProcessPedestrianLaneGroups`，表明机动车与行人过街都纳入车道组信号初始化。`TrafficLightData` 预置仅含 `m_Type`（VehicleLeft/VehicleRight/CrossingLeft/CrossingRight/AllowFlipped）与 `m_ReachOffset`；`TrafficLightObject` 是灯杆/灯头一侧的表示，不含玩家配时字段。`[bin: InitializeTrafficLightsJob; Game.Prefabs.TrafficLightData/TrafficLightObject/TrafficLightType]`
- **可写入手册的结论**：原版信号是“按车道组自动组织的感应/请求响应式状态机（有计时与可延长机制），玩家只选控制模式”；不要写“玩家能设定相位/配时”，也不要写“红绿灯只是固定等时轮转”。精确的组数、阈值、黄灯/全红时长随预置和版本变化，**不公开、未确认**。

### 2.4 环岛、停牌、让行与优先权

- **环岛**：交叉口和道路端部可以被环岛替换；环岛车道数取决于接入道路的车道数；共有 4 种尺寸，各有 3 类中央装饰（草地/乔灌木、混凝土+乔灌木等）。车辆进入环岛通常让行已在环岛内的车辆，但“若出现合适机会也会抢在已在环岛车辆前切入”。`[kb: roads §Roundabouts（last verified 1.1）]`
- **停牌/全向停车**：游戏内可在路口设置 Stop Sign，强制车辆通过前停车；系统/工具侧对应节点 `CompositionFlags.General.AllWayStop`，即全向停车。`[kb-enc: trafficsigns; kb: roads §Road Attachments; code: RequestHandlers.Junctions.cs:15-18, 59-65]`。Stop Sign 是否能逐进口单独放置（而非整节点全向停车）在语料里有“让某一方向有更多穿越机会”的表述，但未找到逐步 UI 说明，**逐进口优先级细节未确认**。
- **让行/优先权**：`Game.Net.CarLaneFlags` 中确实存在 `RightOfWay`、`Yield`、`Stop`、`Roundabout`、`TrafficLights` 等车道语义；`TrafficSignType` 内部枚举含 `Stop, Yield, NoTurnLeft, NoTurnRight, NoUTurnLeft, NoUTurnRight, DoNotEnter, Motorway, Oneway, SpeedLimit, Parking, Street, BusOnly, TaxiOnly, RoundaboutClockwise, RoundaboutCounterclockwise, MoveableBridge, BicycleOnly, PedestrianOnly, NoBicycles`。`[bin: Game.Net.CarLaneFlags; Game.Prefabs.TrafficSignType]`
  - 注意：内部枚举/车道标志存在 ≠ 玩家可手动摆放所有标志。已确认玩家可操作的是 Stop Sign、No Left/Straight/Right；**未发现原版玩家可手动放 Yield 标志、Do Not Enter、公交专用标志或自定义优先权的工具**（未确认）。
  - 无信号路口的完整让行优先顺序（谁让谁、支路/主路判定、转弯让直行等）未在 wiki/百科/工具契约中明确，**未确认，不编造现实规则**。
- **Drawbridge / Lift bridge**：当桥跨 Seaway/Boatway 且有船接近时，桥面抬升/开启，陆路交通临时停止，直到桥面复位；Lift bridge 可承载道路/轨道交通，船舶接近时全部陆路等待。`Game.Net.TrafficLightFlags.MoveableBridge/LevelCrossing` 与 `TrafficLightSystem.UpdateMoveableBridge` 也表明这类可动桥由信号/状态机协调。`[kb-enc: drawbridges, liftbridges; bin: Game.Net.TrafficLightFlags; Game.Simulation.TrafficLightSystem.UpdateMoveableBridge]`

### 2.5 车道箭头、转向车道如何决定

- **已确认**：
  - 不对称道路（2+1、3+1、3+2、4+2、5+2 等）被官方描述为“特别适合做交叉口转向车道”；道路预制体车道带 `TurnLeft/TurnRight/GentleTurnLeft/GentleTurnRight/UTurnLeft/UTurnRight/Forward` 等标志。`[kb: roads §Road types; bin: Game.Net.CarLaneFlags]`
  - No Left/Right/Straight 标志放在进入交叉口前的路段上后，禁止对应方向转向，且**车道标线随之改变**；同一条路同时放禁左和禁右会禁止在该路口做任何转向（只能直行/按剩余允许方向）。`[kb-enc: trafficsigns; kb: roads §Road Attachments]`
  - 玩家能改变车道方向/构成的手段：选单向/不对称道路、按起终点方向绘制单向路、Replace 工具改路型、Patch 1.7 的定向道路 Reverse/Flip（含 Replace 模式）。`[kb: roads §Directions/Road construction and tools; kb-enc: roadlanedirections; kb: patch-1-7 §Base Game Changes > Gameplay]`
- **未确认/无工具**：原版没有逐车道箭头绘制/覆盖工具；某个具体路口为何给第 3 车道画成“直行+右转”而不是单独右转，由预制体车道连接与路口生成算法决定，语料未给出规则，**标记未确认**。不要把手动画箭头、渠化岛尺寸、导流线工程做法写进 CS2 操作步骤。

## 3. 车道系统、道路等级、限速与 Highway rules

### 3.1 代表性原版城市道路族（从 `Roads` 表抽取）

`Roads` 页面表共抽取 78 条含桥/码头/DLC 的资产记录；下表只列**城市道路族（不含桥、码头、独立隧道）**，重复/DLC 变体不重复列出。`[kb: roads §Road types]`

| 速度档 | 代表道路（机动车道数） | 车道方向 | Can have traffic lights | Highway rules |
|---|---|---|---|---|
| 20 km/h | Pedestrian Street（表列 car lanes 2）、Small Pedestrian Street（表列 1）；仅步行及服务/配送车辆可通行 | 步行街；服务/配送车辆专用通行 | 否 | 否 |
| 30 km/h | Gravel Road（2）、Gravel One-Way（1）、Alley（2）、One-Way Alley（1）、Perpendicular/Angled Parking Alley（2/1） | 双向/单向，路侧无/有垂直或斜列停车 | 否 | 否 |
| 40 km/h | Two-Lane Road（2）、Three-Lane Asymmetric（2+1）、1/2/3-Lane One-Way、2-Lane Perpendicular/Angled Parking Road（2）、2-Lane Divided Parking（2）、One-Lane One-Way Parking（1） | 双向/单向/不对称 2+1 | 仅 3 车道不对称、3 车道单向 | 否 |
| 50 km/h | Four-Lane Road（4）、Four-Lane Divided（4）、Four-Lane Asymmetric（3+1）、Five-Lane Asymmetric（3+2）、Four/Five-Lane One-Way、4 车道 Perpendicular/Angled Parking Road、Six-Lane Road（6）、Six-Lane Asymmetric（4+2）、Seven-Lane Asymmetric（5+2）、Six/Seven-Lane One-Way | 双向/单向/不对称 | 是 | 否 |
| 60 km/h | Six-Lane Divided Road（6）、Eight-Lane Divided Road（8） | 双向，中央分隔 | 是 | 否 |
| 80 km/h | One-Lane One-Way Highway（1） | 单向 | 否（表未标） | 是 |
| 100 km/h | Two-/Three-/Four-Lane Two-Way Highway（2/3/4）、Four-Lane Asymmetric Highway（3+1）、Five-Lane Asymmetric Highway（3+2） | 双向/不对称 | 否（表未标） | 是 |
| 120 km/h | Two-/Three-/Four-/Five-Lane One-Way Highway（2–5） | 单向 | 否（表未标） | 是 |

补充：
- 表中还有四车道以上 Drawbridge、悬索/桁架/斜拉桥、Quay 等，它们多数沿用相应道路的速度/灯/收费属性，但还受桥/码头机制约束，不应当作普通地面路族。`[kb: roads §Road types]`
- **一个道路资产的具体限速、车道数、是否可设灯、是否 Highway rules 均以预制体字段为准**：`RoadPrefab.m_SpeedLimit/m_TrafficLights/m_HighwayRules`、`CarLane.m_SpeedLimit/m_DefaultSpeedLimit`。`[bin: Game.Prefabs.RoadPrefab; Game.Net.CarLane]`
- 单行道方向由绘制起点→终点决定；服务车辆不能逆行，可能被迫绕远路，进而影响消防/垃圾/邮政/商业配送。`[kb: roads §Directions; kb: patch-1-1-x 相关服务车修复]`
- 立交/高架/隧道真实纵坡、净高、设计速度、视距等不是 CS2 可设字段；仅桥梁/隧道资产几何可用。`[kb: roads §Road types 仅列 Elevation 范围；其余未确认/无字段]`

### 3.2 限速、高速规则与政策

- **原版限速控制面**：
  1. 选不同道路资产（20–120 km/h 档）；
  2. 城市政策 `High-Speed Highways`（需里程碑）：取消高速限速，流量更快，但噪声增加、事故率略升；`[kb: policies §City policies]`
  3. 区政策 `Speed Bumps`（需里程碑）：降低区内车辆速度，降低事故率、显著降低噪声；`[kb: policies §District policies]`
  4. 区政策 `Bicycle Traffic Restriction`（1.4.2f1 起）与 `Urban Cycling Initiative` 影响骑行方式/道路使用（见 §7）。`[kb: patch-1-4-x §1.4.2f1; kb-research: everything-new-bike-patch-tutorial §Findings]`
- **未确认**：原版没有发现“按住某路段输入任意 km/h 限速值”的玩家工具或字段；不要写“把某路段调到 30 km/h”这类操作（只能通过选择 30 km/h 档道路、步行街 20、或 Speed Bumps 政策近似）。`[kb: roads §Road types; kb: policies；CS2MCP 工具列表无 per-road speed 工具]`
- **Highway rules**：所有 `Highways` 类道路在表里标 `Highway rules`，但表里没有给语义说明；二进制确认 `RoadPrefab.m_HighwayRules` 与 `RoadFlags.UseHighwayRules` 存在。**可确认**：Highways 类道路在表里没有 `Can have traffic lights` 标记；Wiki 称部分高容量道路（如高速）不允许临街 zoning。**未确认**：`Highway rules` 是否等价于现实全封闭、禁止平交、仅允许匝道合流分流、特定转向规则等——不要等同于现实高速公路工程标准。`[kb: roads §Road types/Introduction; bin: RoadPrefab.m_HighwayRules; RoadFlags.UseHighwayRules]`
- **单行换向**：1.7 前，重画同类型道路方向/覆盖是最直接的换向方式（百科：“在旧路上以相反方向重建同类型道路以改变车道方向”）；1.7 后 Gameplay 提供建造定向道路时的反向选项和 Replace 模式 Flip/Reverse。`[kb-enc: roadlanedirections; kb: patch-1-7 §Base Game Changes > Gameplay; code: cs2_replace_road invert 参数 index.ts:1743-1776]`

## 4. 路内停车、路侧占道与停车费

| 机制 | 事实 | 证据/边界 |
|---|---|---|
| 专用停车道路 | 原版有 Perpendicular/Angled Parking Road、Divided Parking、One-Way Parking，以及 Parking Alley；设计速度 30/40/50，车道数 1/2/4，适合把路侧泊位作为明确道路组成 | `[kb: roads §Road types]` |
| 路侧平行泊位是否可移除 | 路侧装饰（Roadside Decorations，如树/草等）放在某一节/某一侧会**替换该节路侧停车位**；宽人行道或草地同样以移除路侧停车位换取人行空间；on-road bicycle lane 替换平行路侧停车位 | `[kb-enc: roadsidedecorations; kb: roads §Road services/Road Attachments; kb-research: everything-new-bike-patch-tutorial §Findings]` |
| 添回/移除停车位 | `CompositionFlags.Side.ParkingSpaces` 映射为路侧 `parking` 升级（桥工具 `cs2_upgrade_road` 支持）；是否能对所有道路任意添回由预制体兼容性决定 | `[code: RequestHandlers.Build.cs:387-401; index.ts:585-599；未逐一实测哪些道路兼容]` |
| 停车费 | 区政策 `Roadside Parking Fee` 对路侧停车收费，区间 ₡1–50；停车场/停车楼有各自 `Parking Fee`（建筑政策 ₡1–50；默认示例 10.0） | `[kb: policies §District policies/Building policies; kb: roads §Parking spaces]` |
| 停车与方式/路径选择 | Wiki 称居民/游客规划出行时，停车可用性的影响方式类似公交供给；Money 维度包括停车费；停车短缺可能促使其改选公交或别的目的地 | `[kb: roads §Parking spaces; kb: traffic §Route selection（pre-release）; kb-research: everything-new-bike-patch-tutorial §Findings]` |
| 车位动态字段 | `Game.Net.ParkingLane` 有 `m_FreeSpace, m_ParkingFee, m_ComfortFactor, m_TaxiAvailability, m_TaxiFee, m_Flags`；预制体有 `m_SlotSize, m_SlotAngle, m_SlotInterval, m_MaxCarLength`。说明停车位有容量/占用、费用、舒适度、出租车可用性等模拟属性 | `[bin: Game.Net.ParkingLane; Game.Prefabs.ParkingLane]` |
| 路侧上下客/停靠占道 | Bus Stop 会在路边生成短停靠车道；Taxi Stand 会自动在路边生成出租车候客空间；公交线路经过对向站时通过最近道路折返 | `[kb-enc: busstops, taxistands, buslines]` |
| P+R | 未发现独立“P+R”建筑标签或专用政策；但公交/轨道站附设停车可被停车换乘者使用（1.1.5 曾修复“无换乘意图却停进公交站停车”的问题，反向说明站场停车可服务换乘） | `[kb: patch-1-1-x §1.1.5f1；P+R 作为规划概念，不是可查询原版字段]` |
| 寻泊/停车搜索 | 1.0.19 改进停车位搜索；1.1.5 修复车辆无使用意图却穿过停车场/交通站、在站场停车却不乘车的 bug；1.2.5 让路边停车朝向按连接的行车道方向调整；1.1.0 修复车辆不必要地在环岛 despawn | `[kb: patch-1-0-x §1.0.19f1; patch-1-1-x §1.1.5f1; patch-1-2-x §1.2.5f1]` |
| 路外停车资产 | 原版有小型/单排/中型/大型/带太阳能棚/长条等地面停车场，以及 Small/Multi-Level/Overground/Underground/Automated Parking Building、Bicycle Parking Hall 等；均为独立服务建筑，有车位、舒适度、维护、政策等属性 | `[kb: roads §Parking spaces]` |

**边界**：原版没有“路内限时停车时段、装卸货专用泊位、咪表时段价、市中心拥堵费”的确认机制；`Roadside Parking Fee` 是区级路侧收费，计费细节和分时规则未确认。`[kb: policies §District policies；未确认]`

## 5. 寻路、转向、U 形掉头与服务/应急/跨城行为

- **四维路径代价**：Time、Comfort、Money、Behavior。成人最重时间，老年最重舒适（避开不必要转弯、选择合适停车/下车站），青少年最重金钱（油费、停车费）；Behavior 影响“危险决策”（如 U 形掉头）的意愿。`[kb: traffic §Route selection（整节标注 pre-release/outdated；但后续 Bike 教程、AMA、补丁仍沿用四维结构）]; [kb-research: everything-new-bike-patch-tutorial §Path Comfort can outweigh a shorter route]`
- **Behavior 的版本动态**：
  - 1.0.13：提高高速上不安全 U 形掉头的寻路惩罚；修复并道时错误变道。`[kb: patch-1-0-x §1.0.13f1]`
  - 1.0.18：改进车辆变道行为；修复事故永久存在并改善事故处理。`[kb: patch-1-0-x §1.0.18f1]`
  - 1.2.5：修复绿灯时车辆误减速；让阻挡交叉车流的车辆优先驶出交叉口；修复车辆在环岛不必要消失（多车道繁忙环岛与应急车辆时更常见）。`[kb: patch-1-2-x §1.2.5f1]`
  - 1.5.9：减少不必要 U 形掉头；车辆更早选择转向车道（尤其在驶近高速出口或交叉口时）；官方直播澄清是“减少、未消除”最后一刻变道，是首轮交通改进。`[kb: patch-1-5-x §1.5.9f1; kb-research: lets-talk-transit-and-traffic §Morning Dew traffic changes]`
  - 1.6.0：再次修正合法 U 形掉头成本（便于利用专用车道）并降低非法 U 形掉头成本到目标范围；按出行类型（工作/上学/购物/休闲）设置不同寻路距离上限；找不到路径时迁出者直接离图、工人丢工作、休闲者先在家等待再重试。`[kb: patch-1-6-x §1.6.0f1; kb-research: city-corner-series-1-8 §City Corner #8]`
  - **不可写死**：各版本具体权重/成本值不公开，官方反复调整；手册不能引用某个具体 U-turn 成本数字。`[未确认：精确函数/权重不在公开语料]`
- **服务车辆**：服务车辆按总体寻路成本最低分派，新订单会估计各车当前位置及完成现有任务后的去向（近未来位置）。`[kb: traffic §Route selection（pre-release）；是否在当前版本完全保留未单独确认]`。公交/有轨电车优先直行路径（1.1.0 提高直行路径偏好，减少不必要绕行）。`[kb: patch-1-1-x §1.1.0f1]`
- **应急车辆**：交通 Wiki 称应急车辆行为模型更宽松，可作危险决策、必要时非法 U 形掉头；其他车辆在多车道路上尽可能变道让行。`[kb: traffic §Route selection（pre-release）]`；但 2026-05 AMA 称“应急车辆行为是更大的任务，当时未在积极开发中”，说明当时仍是已知短板，不应承诺成熟让行/优先机制。`[kb-research: iceflake-studios-reddit-ama §Traffic and transport behavior]`
- **危险驾驶与生活状态**：AMA 提到自由时间不足会影响鲁莽驾驶（free-time shortages influencing reckless driving）；这是行为层背景，不需要也不能换算成具体事故率。`[kb-research: iceflake-studios-reddit-ama §Agent simulation and performance]`
- **事故/拥堵中的重算**：交通 Wiki 称长时间拥堵或事故封道时，代理可能重算路径并 U 形掉头绕行；此点在 `Traffic`（pre-release）有描述，当前版本行为细节未确认。`[kb: traffic §Traffic accidents]`
- **跨城交通**：城际车流（外部连接→外部连接）不计入城市经济，但会并入路网；如果玩家在两外部连接间修出更省路径成本的短路，城际车流会改走新路。货运距离增加会提高成本，故企业倾向就近购销。`[kb: traffic §Intercity traffic/Route selection（pre-release）；跨城流量计经济口径未在现行文档再次确认]`
- **出行方式/家庭车辆门槛**：自行车教程/开发日志称自行车、步行、驾车、公交等并非总是简单地全部同台评分；家庭车辆可用性会决定进入哪组三方式比较；自行车需目的地停放，否则可能改乘公交或驾车。`[kb-research: everything-new-bike-patch-tutorial §Implications for Cities2 modding §Bicycles...]`

## 6. 事故、道路维护、冬季与天气/灾害

| 主题 | CS2 实际机制 | 证据与边界 |
|---|---|---|
| 事故触发 | 事故概率按路段计算；路况、照明、天气、灾害会提高概率；道路维护良好 + 路灯可降低概率 | `[kb: traffic §Traffic accidents（pre-release/outdated）]`；具体公式/天气系数未公开，未确认 |
| 事故现场过程 | 车辆失控并被推向随机方向；碰撞物理可撞障碍/他车并引发连锁；事故占用的车道被阻塞，可能堵完整条路；严重事故叫救护车；警察、消防与医疗会按需派车；道路维护清残骸/碎片；长时间拥堵可能触发重算和掉头 | `[kb: traffic §Traffic accidents（pre-release）; kb-enc: trafficaccidents, roadmaintenancedepot]` |
| 事故版本修订 | 1.0.18 修复事故永不消失并改善事故处理；1.2.5 让阻挡交叉车流的车优先驶出路口（减少路口锁死）；1.1.5 有环形交叉/环岛事故与应急相关修复记录 | `[kb: patch-1-0-x §1.0.18f1; patch-1-2-x §1.2.5f1]` |
| 道路维护设施 | Road Maintenance Depot 负责 road repairs、snow clearing、traffic accident clean-up；基础 10 辆维护车，额外车库 +5 辆；维护类型表为 Road / Snow / Vehicle；有 10×12 格、₡75K 造价、₡15K/月维护、150 XP 等建筑属性 | `[kb: roads §Road services/Road services table; kb-enc: roadservices, roadmaintenancedepot]`；数值为 wiki 当前快照，可能被平衡调整 |
| 路况影响 | Roads infoview 显示道路状况（绿=好，红=差）；路况差或积雪过多会降低车速并提高事故率；维护车维修、除雪、清理事故残骸 | `[kb: roads §Road services/Road maintenance depot]` |
| 冬季/降雪 | 寒冷季节降雪覆盖地面/道路；Road Maintenance 的扫雪车清理道路上多余积雪，维持路况降低事故风险 | `[kb: climate §Months and seasons; kb: roads §Road services]` |
| 雪景显示开关 | 1.6.0 增加“隐藏雪的视觉表现”开关，**不影响玩法模拟** | `[kb: patch-1-6-x §1.6.0f1]`；对应手册/截图诊断：看不到雪不代表无雪况限速/事故影响 |
| 天气/灾害 | 冰雹（Hail Storm）常在冬季发生，扰乱交通并可能损坏建筑；龙卷风造成广泛破坏；灾害可造成交通事故和堵路，进而影响救援服务可达性；公民在灾害中前往避难所或朝灾害反方向逃离 | `[kb-enc: extremeweather; kb: climate §Natural disasters]` |
| 具体天气 | 雨/雾/云等有状态（阴天光伏 -25%，雨雪冷天休闲转室内），但雨、雾、云对道路摩擦/能见度/事故率的具体系数未公开 | `[kb: climate §Weather]`；**未确认** |
| 温度 | 温度影响电力消耗（18–22°C 最低），**未发现温度直接改变道路通行/事故的机制说明** | `[kb: climate §Weather]`；未确认 |
| 可动桥 | 开启桥/升降桥在船舶通行时临时抬升/开桥，公路（及升降桥的轨道）交通等待，复原后恢复 | `[kb-enc: drawbridges, liftbridges]`；跨河通道瓶颈、航线/桥高无字段，不应套现实净空计算 |

## 7. 公交、轨道电车、自行车与作业车道

### 7.1 公交与 Bus lane

- **Bus lane 的加入方式**：用 Replace 工具把部分道路升级成带 bus lane（需从 Transportation 菜单进入且已解锁）；也可以建独立 bus lane。`[kb: roads §Road construction and tools]`；1.2.5 补丁提到独立 bus lane 与 tram track 的电力可视化，并允许给独立 bus lane 加 lighting 升级；无该升级的独立 bus lane 不输电。`[kb: patch-1-2-x §1.2.5f1]`
- **车道属性**：`Game.Prefabs.CarLane` 有 `m_BusLane`、`m_NotBusLane`、以及车道级访问限制字段（`Game.Net.CarLane.m_AccessRestriction`）；`CarLaneFlags` 有 `PublicOnly`。说明 bus lane/公共交通专用是车道级预制体属性。`[bin: Game.Prefabs.CarLane; Game.Net.CarLane; Game.Net.CarLaneFlags]`
- **线路行为**：公交线路选择停靠点/站/枢纽后成环；线路会自动跟随正确车道；若同站对侧有站台，线路用最近可用道路折返。`[kb-enc: buslines]`
- **站台占道**：Bus Stop 会在道路边生成一段短停靠车道；Bus Station 可升级出租车、额外站台、电动公交充电；车站不强制需要即可建公交线。`[kb-enc: busstops]`
- **未确认**：出租车/配送车辆/服务车辆是否允许进入 bus lane、bus lane 是否有公交专用信号优先、不同 bus lane 的通行限制细则；不应自行写成“所有非公交一律禁入”或“公交信号优先”。`[未确认]`

### 7.2 有轨电车（Tram）

- **轨道形式**：Tram track 可为单线（单向）或双线（两方向各一组轨）；单线适合狭窄空间。`[kb-enc: tramdirections, tramtracks]`
- **铺设**：可以独立铺轨（可隧道/高架），也可用 Replace 工具在现有道路上加轨；高速公路、巷弄、砂石路和部分桥梁不可加；轨道需与 Tram Depot 连接（不要求 depot 在线路上）。`[kb: roads §Road construction and tools; kb-enc: tramtracks, tramlines]`
- **运营/转弯**：电车比火车更能过弯，但过急弯道仍会出问题；站点可设在轨道任一侧；线路选站成环、可多条线共用站。`[kb-enc: tramtracks, tramstops, tramlines]`
- **未确认**：有轨电车在道路上是与汽车完全共用还是专用车道，取决于具体道路预制体的车道组成（语料未给出逐资产规则）；未发现原版电车信号优先工具/相位，不能写“可设置电车优先”。`[未确认]`

### 7.3 自行车与 Bicycle lane

- **引入版本**：Bike patch 是 **1.4.2f1（2025-11-19）**，不是 v1.7；1.5.4f1（2026-02-18）将自行车出行减少 80%，1.5.7f1 把 `Urban Cycling Initiative` 的骑行提升从 20% 调到 50%。`[kb: patch-1-4-x §1.4.2f1; kb: patch-1-5-x §1.5.4f1/§1.5.7f1; kb-research: everything-new-bike-patch-tutorial §Later patches changed the launch balance]`
- **道路自行车道**：是 Road Services 的道路升级（Bicycle Lane Road Upgrade、Double Bicycle Lane Road Upgrade、Bicycle Restriction Road Upgrade）；会**替换平行路侧停车位**；几乎所有非高速道路都能装，包括带 bus lane 或 tram track 的道路；独立 One-Way/Two-Way Bicycle Path 可像步行道一样接道路人行道，可高架/隧道，可与分隔式步行-自行车道、宽码头组合；骑行经过人行道过渡会减速。`[kb: patch-1-4-x §1.4.2f1; kb-research: everything-new-bike-patch-tutorial §Path Comfort can outweigh a shorter route]`
- **舒适度排序**：独立自行车道舒适度最高，画线 on-road 自行车道其次，普通机动车道混行最低（默认允许但舒适度低）；骑行者可能选稍长专用路而非最短混行路。`[kb-research: everything-new-bike-patch-tutorial §Path Comfort can outweigh a shorter route]`
- **停放与限制**：家庭被视为有足够自行车供合格成员使用，但每次出行需目的地停车位；找不到会可能改乘公交/驾车/不去。`Bicycle Restriction` 路段升级和同名/类似区政策禁止自行车走普通车行道（保留在自行车道/路径或绕行），可造成“有自行车位但被禁行道路不可达”的自锁问题。`[kb-research: everything-new-bike-patch-tutorial §Bicycles are abstractly available... / Restrictions affect carriageway access]`
- **政策**：`Bicycle Restriction`（区政策，禁普通车行道）、`Urban Cycling Initiative`（降低家庭预留小汽车概率、小幅健康加成；1.5.7 后骑行提升 50%）。`[kb: patch-1-4-x §1.4.2f1; kb-research: everything-new-bike-patch-tutorial §Findings]`
- **未确认**：原版没有自行车专用信号相位/优先工具或“受保护交叉口”自动几何；独立 path/on-road lane 只是网络与舒适度机制，不自动等于现实隔离/优先设计。`[未确认/无工具证据]`

## 8. CS2MCP 可观测数据与操作边界

| 能力 | 可观测/可操作内容 | 证据/注意 |
|---|---|---|
| 交通流 | `cs2_traffic`：全城 flow（同交通信息视图）、低流量道路、每路流量/四时段、游戏标记的瓶颈车道（按路段/交叉口）；数值每游戏日更新 32 次 | `[code: index.ts:1468-1484；值更新频率来自工具说明]`；不是 v/c、HCM 延误或米制排队长度 |
| 车辆等待 | `cs2_vehicles`：按类型统计、停驶等待原因（车辆前方、红灯 Signal、交叉车流 Crossing、对向车流 Oncoming、出车/进路 Spawn、主动停靠选择 None，速度 <0.5 m/s 记为 stopped）、queueHeads、deadlocks | `[code: index.ts:1501-1518; RequestHandlers.Vehicles.cs:362-368]` |
| 路网拓扑 | `cs2_road_graph`：路段起终点、单向 start→end、length、flowPercent、volume；路口位置、连接道路数、是否有 `TrafficLights` / `Roundabout` | `[code: index.ts:1533-1552; RequestHandlers.Vehicles.cs:486-490]` |
| 路口控制写操作 | `cs2_set_junction_control`：`lights/nolights/stop/default`；需节点 ≥3 道路；会重建路口，先存档 | `[code: index.ts:1870-1877; RequestHandlers.Junctions.cs:38-81]` |
| 道路改型/升级 | `cs2_replace_road` 可 `invert` 翻单向/车辆定向；`cs2_upgrade_road` 支持 grass/trees/wideSidewalk/soundBarrier/parking/lighting/medianGrass/medianTrees/tram/tramSecondary/tramStop 等（工具注释：tram 相关项尚未在游戏内验证） | `[code: index.ts:585-600, 1743-1776]`；属于 builder-ops 写权限，traffic-control-agent 不写 |
| 政策与票价 | 区政策工具支持 speed limits（Speed Bumps 等）、停车费、禁燃等；线路面板可调票价、车辆数等 | `[code: index.ts:998-1035, 1817-1865]` |
| 当前 traffic-control-agent 权限 | 仅 Read/Grep/Glob + `search_encyclopedia/get_encyclopedia_entry/source_status` 三个 cities2-kb 只读工具；无 CS2 工具、无 Bash/写权限 | `[doc: docs/agents/traffic-control-agent.md:6-9, 21]`；因此机制原文页（Roads/Patches）需主控或 snapshot 侧提供，或由人类决定是否扩充只读检索工具 |

**含义**：手册/提案卡应使用游戏自己的指标口径（flowPercent、volume、bottleneck lanes、stoppedWaitingFor、deadlocks、has trafficLights/roundabout）与格数/空间布局；v/c、HCM LOS、米制排队长度、配时秒数、绿灯信号比等不能作为 CS2 字段直写，需 `UNOBSERVABLE_MANUAL_CHECK` 或规划概念标注。

## 9. 与规划标准的可映射/不可映射判定

| 标准/论文主题 | CS2 原版对应 | 判定 | 手册建议标签与写法 |
|---|---|---|---|
| 城市道路功能分级（快速路/主干/次干/支路） | 道路资产类别/限速/车道数/`Highway rules`；四级路由结构本身是规划映射 | 概念+机制 | 用 CS2 道路族近似功能层级；不把 CJJ 设计速度表写成游戏阈值 |
| 信号灯设置条件（GB 14886 等安装条件/高度/尺寸） | 可设灯的路口控制模式、预置灯杆外观；无灯具安装高度/位置/冲突相位设计工具 | 概念/排除 | 只写“是否需要信号化/环岛/全向停车”的选择概念；安装几何、灯具参数、相位设计 `excluded_non_cs2` |
| 信号相位/配时/绿波协调（MUTCD、信号配时手册） | 无玩家可编程相位/配时；自动感应状态机与组掩码 | 排除（操作）/概念（原理） | 禁止“在游戏中设置相位/配时/绿波”；可讲自动逻辑存在与 why 选环岛/无灯，具体配时算法仅作外部概念参考 |
| 标志标线具体设置（GB 5768/标线尺寸/反光膜） | Stop Sign、No Left/Straight/Right、斑马线、道路附件；No-turn 会改变车道标线；无手绘标线/箭头工具 | 部分映射/排除 | 只写玩家可做的禁转、停牌、斑马线、车道方向调整；标线宽度/颜色/箭头排布算法 `excluded_non_cs2` 或未确认 |
| 车道宽度/路缘半径/中间带尺寸/视距三角 | 无玩家可调字段；道路宽度/转弯半径由资产网格几何固定（1 格=8 m） | 排除/空间换算 | 构造尺寸不能写成 CS2 硬阈值；仅用格数做选线与间距概念 |
| 交叉口间距、TIA 服务/交通圈 | 可用格数/路网坐标换算距离；游戏不自动评价标准合规 | 空间换算+概念 | 米÷8=格；不把交叉口间距自动当作游戏安全判定 |
| 单向/不对称/车道组织、公交/电车/自行车道 | 单向路、不对称 2+1/3+1/3+2/4+2/5+2、bus lane、tram track、bicycle lane、路侧停车道；`CarLaneFlags`、`CarLane.m_AccessRestriction` | 机制+概念 | 可直接写“选哪种路/单行/方向/专用道、对绕行与服务车辆的影响”；不宣称信号优先 |
| 环岛选型/容量 | 4 尺寸环岛资产；进环通常让行但会抢行；`Roundabout` 组件/`road_graph.roundabout` | 概念+机制 | 可写“中小流量可先评估环岛”，不照搬 HCM 环岛容量/饱和公式当硬阈值 |
| 路内停车管理/停车收费 | 停车道路/路侧停车位、路侧装饰/宽人行道/自行车道移除泊位、Roadside Parking Fee ₡1–50、停车场费率、停车影响路径/方式选择 | 机制+概念 | 规划“主干零路内停车/路内控量”可用，但需落到“选不带路侧停车的道路/附件/公交优先道/区停车费”；不能写分时咪表/拥堵费为原版机制 |
| 停车配建比例/P+R | 无配建配比/违法停车统计字段；停车建筑容量可建；公交站停车可服务换乘 | 参考概念+机制 | 指标作为规划目标；不伪造实测配建比；P+R 用站点停车布局近似 |
| 道路养护/冬季除雪/事故应急 | Road Maintenance Depot、路况/雪况信息视图、事故阻塞、清障、扫雪、处置车辆；雪景隐藏开关不关机制 | 机制 | 写养护预算/车库/应急绕行/清障冗余；事故率写定性因素，不写系数 |
| 天气/灾害对交通影响 | 雪、冰雹、灾害导致降速/事故/堵路；可动桥为船让行中断道路 | 机制（定性） | 写情景与冗余；雨/雾系数和温度→道路摩擦未确认 |
| 四阶段/交通分配/HCM 延误/服务水平 v/c | 代理级四维寻路、流量/瓶颈/红灯等待原因/队列头；无 v/c、无米制排队长度、无完整 OD 矩阵 | 部分/概念/未确认 | 用 `traffic` flow/瓶颈、`vehicles` 等待原因和 deadlock 监测；v/c 不足时 `UNOBSERVABLE_MANUAL_CHECK` |

（转换台账中的对应条目见 `docs/standards/CS2_CONVERSION_MAP.md` §3.1、§3.2、§4。）

## 10. 分册/专家边界与修订建议

### 10.1 是否应把“交通组织、信号与车道管理”从 01 独立成 15？

**结论：应当独立，且现有 `docs/manual/15-traffic-control-and-lanes.md` + `traffic-control-agent` 的拆分方向正确。** 理由：

1. **对象不同**：01 的核心交付是路网几何/等级/间距/立交与街区骨架（用格数、坐标、道路资产选择）；15 的核心对象是路口控制模式、信号/停牌/转向限制、车道方向与专用道、限速政策、停车/养护运营和寻路行为。两者的数据字段、变更授权和验收指标不同（`road_graph`/`traffic`/`vehicles` vs 路网几何/间距）。
2. **CS2 机制本身就是“规划路网 + 局部控制”两套变量**：同一条已建道路可以在不改线形的情况下改变交通灯/停牌/禁转/单行/方向/停车/自行车道/公交车道，这正是运营组织层；而 01 的四级路网、匝道、立交不能由 15 替代。
3. **避免“现实信号设计”污染 01**：01 当前仍含平 A1 信号、v/c 0.90、信号交叉口展宽等大量现实交叉口设计条文；15 明确将这些放在概念层，并禁止把相位配时当游戏操作，可降低误用风险。
4. **权限上也可保持只读**：15 只需读文献/百科/摘要并产出 ≤20 行提案卡，写操作仍由 builder-ops 持锁执行；不会扩大写权。

### 10.2 对 `15-traffic-control-and-lanes.md` 的具体补正

15 册封板稿（AUDITED，2026-12-20）已把“是否可自定义相位/配时”回填为：

- §1 表格“红绿灯”行改为确定口径：**锁定 CS2MCP 支持每节点控制模式（开灯/无灯/全向停车/恢复自动，按调用边界执行），不可编辑相位/周期/绿信比/黄灯/绿波；信号由游戏自动按车道组运行；可通过 `road_graph` 看是否 has trafficLights，通过 `vehicles` 看红灯等待、通过 `traffic` 看瓶颈/流量。** 附上道路表“≥3 车道资产标 Can have traffic lights”和节点需 ≥3 条道路的限制。
- §1 “环岛/让行”行补上：进入环岛通常让行，但会抢行；成文让行优先顺序未确认；Stop Sign/全向停车是节点控制，不是可编程优先规则；无 Yield 标志玩家工具证据。
- §1 “单行/方向”行补充：Patch 1.7 的 Reverse/Flip 是建造定向道路/Replace 的**玩家工具**；`Car Lane` 组件 restricted vehicle types 是 **Editor 资产设置**，不要写成玩家可逐车道配车型。玩家层面的车辆限制是区政策（Heavy Traffic Ban、Combustion Engine Ban、Bicycle Restriction）与道路升级（Bicycle Restriction）。
- §1 “限速”行补全：20/30/40/50/60/80/100/120 km/h 档，高速规则仅 Highways 类；“High-Speed Highways”和“Speed Bumps”是玩家影响车速/事故/噪声的两条政策；没有任意数值限速工具。
- §1 “停车/慢行/公交车道”行不要笼统写“公交/电车专用路权”：分开写 bus lane（Replace 部分道路/独立、灯光升级供电）、Bus Stop/Taxi Stand 生成路侧停靠道、Tram track（单/双线、Replace 部分道路/独立）、Bicycle lane（替换路侧平行停车、舒适度与停车限制）；明确无自行车/电车信号优先工具。
- §1 “事故/养护”行补上雪景隐藏开关不影响模拟（诊断截图不能以“无雪”判无雪况影响）及可动桥为船让行造成道路中断。
- §3/§4 反模式补：“把现实相位配时/绿波/信号优先写成游戏步骤”“把 Highway rules 等同现实全封闭高速”“把应急车辆让行当稳定可编程机制”“把公交/自行车道直接当作现实隔离或优先设施”。
- §7 修订记录（已完成）：已删去“原版红绿灯是否可单路口开关/自动配时/不可编程未确认”，替换为本笔记 §2 结论并注明安装版内部自动逻辑随版本变化；把“按机制笔记为准”改为引用本笔记章节。
- 保持 15 当前“仅概念引用 GB 14886/GB 5768/MUTCD/信号配时”的边界，并明确 `excluded_non_cs2` 列表：相位秒数、绿波带宽、灯具安装尺寸/高度、标线厚度、视距三角几何、车道构造宽度。
- 观测指标只引用 `traffic`、`vehicles`、`road_graph` 的已有字段；若没有 v/c、延误秒数、米制排队长度，继续 `UNOBSERVABLE_MANUAL_CHECK` 或人工面板核验，不可伪造。

### 10.3 对 01 的修订建议

- 01 目前（当前稿）开头四级路网硬参数、交叉口平 A1/信号展宽、信号交叉口负荷度 ≥0.90、v/c、CJJ/GB 设计条文等，应**明确降为规划参考/概念**，不写成 CS2 可执行阈值；真正的信号控制与交叉口运行交 15。
- 删除或修正“用限速/单行/禁货提高小汽车 Time 代价”的操作表述：原版不能任意设限速，只能选 30/40 km/h 等低速道路资产、设区 `Speed Bumps`（降速/减事故/降噪）、设区 `Heavy Traffic Ban`（禁止重卡/重车，高速不受影响；对本地配送/服务车是否豁免未确认）。单行/禁转真正可用；不要写“提高某类车 Time 权重”。
- “公交专用道/低票价提高 Comfort/Money 优势”应拆开：公交专用道主要让公交车流更快/更稳（道路可用 bus lane 升级/独立段实现），低票价是线路面板财政工具；路径选择确实有 Money/Comfort/Time，但不要把公交车道说成直接给乘客增加 Comfort 值，精确权重未公开。
- 01 §3 “信号交叉口负荷度/v/c/排队超存储”与 §4 “环岛适用流量 2000–3000 pcu/h、支路 20–30 km/h、主干路 60–80 m 开口、视距/转角半径”等是现实规划阈值，不能从 CS2 快照算出，也不是可设字段；保留时标 `[国标概念/本手册参考]`，并把 CS2 可观测替代指标指向 `traffic`（flowPercent/瓶颈/volume）与 `road_graph`。
- 01 的 `Highway rules` 不要解释成现实高速公路封闭规则；可写的只是表列 Highways 类道路带该属性、无 traffic lights 标记、有 80/100/120 限速档；若需要运行时精度，先实机验证。
- 01 中“20–30 km/h 生活街坊”应写“可选 30 km/h 巷道/砂石路，或 20 km/h Pedestrian Street（仅服务/配送）近似；无 20 km/h 普通支路档，除非用 Speed Bumps 政策，实际降幅未公开”；不要把 20 当作可直接套所有街坊的限速。

### 10.4 对 03 的修订建议

- **版本纠错**：03 现稿 §3 标题/引用“v1.7 Bike Patch / 2026 流量重平衡”不准确。Bike patch 是 `1.4.2f1`（2025-11-19）；1.5.4f1（2026-02-18）自行车出行 −80%；1.5.7f1 将 Urban Cycling Initiative 从 20% 调到 50%。1.7 的更新是反向车道/资产等，不是 Bike Patch 本体。请改为 `[机制: 1.4.2f1 Bike Patch; 1.5.4f1/1.5.7f1 平衡]`。
- **“交叉口专用信号/优先”**：原版没有自行车专用信号相位或优先按钮（未发现工具/语料），应标 `参考概念/外部标准`，不能写成可在 CS2 设置的步骤；可保留“独立路权、连续、舒适度优先、专用路径”概念，落地为 standalone Bicycle Path、on-road Bicycle Lane、Bicycle Restriction。
- **停放与限制**：补“自行车每次出行需要目的地停放；缺少停车可能改用公交/驾车；禁行路段/区政策可能让自行车位不可达；独立 bike path 可高架/隧道并接人行道；on-road lane 替换平行路侧停车，几乎所有非高速道路可加（含 bus/tram 道路）”。`[kb-research: everything-new-bike-patch-tutorial §Findings]`
- **停车费/拥堵费**：03 的“中心高停车费/拥堵费”应改为 CS2 实际可用工具：区 `Roadside Parking Fee`（₡1–50）和停车楼/停车场 `Parking Fee`（₡1–50）；原版未发现拥堵费/低排放区收费；“外围低停车费+中心高停车费+公交低票价”可作为规划策略，但要标 `[政策概念]` 并说明只能通过区级/建筑级费用与线路票价近似，不能精确到街区边界的道路定价。
- **“限速 20 km/h 超级街区”**：只有 Pedestrian Street 原生 20 km/h，或 Speed Bumps 区政策（降速值未公开）；普通 2 车道住宅支路原生 40 km/h、巷道 30 km/h。也注意 Pedestrian Street 只允许服务/配送等车辆，不等同一般机动车限速 20 的社区街；若要保留“限速 10–20”表述，请标明是本手册目标/需政策近似，不是原生可设值。
- **路内停车运营**：补充原版可用的“供给侧”操作：选不带路侧停车的道路/宽人行道/路侧装饰/自行车道；禁停靠区设置靠“道路资产/公交车道/自行车道/步行街”而非现实禁停牌；以 `Roadside Parking Fee` 和停车场费率调节寻泊；公交车、出租车站会实际占用路侧空间，规划站台/停靠带时需计入。
- 03 中超级街区“路障/单行折返/铺装变化”需保留现实与游戏边界：CS2 无路障/封路牌工具，单行循环/步行街/低速政策可实现部分，硬封路仍需人工/不保证；不要写“可自动设置路障”。

### 10.5 对 04 的修订建议

- **重卡禁行**：原版可操作工具是区政策 `Heavy Traffic Ban`（禁止卡车和其他重型车辆进入该区，**高速公路不受影响**）和 `Combustion Engine Ban`（禁燃油车，区居民/商户车辆例外），不是“逐路段禁货”。`[kb: policies §District policies]`；**未确认**本地配送、服务车辆是否豁免、禁行区内部工业是否有准入例外，需实机测试，手册不要假设。
- 04 的“重卡禁行区必须提供替代走廊，否则会导致货运绕行/配送失败”可保留为规划风险，但 CS2 机制证据应写：服务/配送车寻路按成本、道路单行/禁行会影响服务车；重型禁令高速不生效，所以“货运主廊道走外侧高速”与“区禁行”可组合，但港区/工业区自身不能被 ban 卡死（实操风险，非 wiki 明文）。
- 货运减量机制：原版 Cargo Train/Cargo Ship 可减少高速卡车流（百科条目 cargotrainoutsideconnection、cargorouteoutsideconnections），且货运距离成本随距离增加，就近购销更省成本；铁路/水运连接能降低贸易运输成本（AMA/百科）。请把“替代重卡流量应体现在货运 OD”改为规划估算概念，不用伪造 CS2 吨位/车次 OD 数据；可用 `vehicles` 类型统计观察配送/服务车流变化，但无直接“重卡车次”字段（`cs2_vehicles` 有 delivery/cargo truck 类型统计，可作代理指标）。
- 04 中“快速路—货运主干路—货运站”的物理分离是规划原则，CS2 中没有独立货车专用路（bus lane 不能货车专用；Car Lane 限制车型是资产编辑器设置），不要写成玩家可设卡车专用道。

### 10.6 联动分册（简述）

- **02 轨道与公交**：补 Bus lane/Tram track 的原版加入方式、公交线路自动跟车道、Bus Stop 生成停靠车道、Tram 单/双线与不可上高速等限制；引用 15 的限速/信号边界（没有公交/电车信号优先工具）。
- **07 市政生命线**：道路表显示普通道路（非高速、非桥）自带水管/污水管与 40 MW 低压电力；高速不带 utility；独立 bus lane 需照明升级才输电（1.2.5）；桥不带水/污（道路简介：非桥有水管）。这是 07 可用的硬机制，别把现实管线埋深/管径写进去。
- **09 生态/韧性**：除 GB 3096 缓冲外，可加入 Road Maintenance/除雪、雪景隐藏开关、冰雹扰乱交通、灾害堵路对救援可达性的影响，以及可动桥中断；这些都应定性，不写具体事故系数。
- **13 公共安全/应急**：事故派遣 Police/Fire & Rescue/Healthcare；应急车辆可违规/冒险寻路但 AMA 称 2026-05 尚未重点改进；可动桥/灾害等封路对应急可达性的风险；不要承诺稳定让行/信号优先。
- **14 航空水运**：补充 Drawbridge/Lift bridge 的船舶优先导致道路临时中断；港口/航道与桥的冲突是真实可动桥机制，不是想象。

## 11. 未确认清单与建议的只读实测

| 编号 | 未确认/待实测 | 当前已知 | 建议验证方式（只读/不写档） |
|---|---|---|---|
| Q1 | 2 车道及 1 车道道路是否能在原版路口设置信号灯？ | 表未标 `Can have traffic lights`；`RoadPrefab.m_TrafficLights` 字段存在 | 在副本里用路口工具对 2 车道节点尝试 lights 与 default，记录 UI 是否拒绝、`road_graph` 是否出现 `trafficLights=true`；截图留证 |
| Q2 | Stop Sign 是逐进口放置还是整节点全向停车？主路有优先吗？ | 百科允许在路口设 Stop Sign；CS2MCP `stop` 为 AllWayStop；没有玩家 Yield 工具证据 | 实机在有主支路的路口观察 Stop Sign 放置位置/车辆停车行为/是否写入 AllWayStop；不要用现实主路优先推定 |
| Q3 | `Highway rules` 精确影响哪些行为？ | 仅知 Highways 类字段与 RoadFlags.UseHighwayRules 存在；高速表无 traffic lights | 对照普通 2 车道 vs Two-Lane Two-Way Highway 在路口连接、左传/掉头/信号灯/ zoning/ pedestrian 上的差异；查 UI 道路工具说明并截图 |
| Q4 | 无信号路口的完整优先权顺序（转弯/直行、对向、环岛进入与环内） | 环岛 wiki：通常让行但会抢行；车道 flags 有 RightOfWay/Yield/Stop | 用受控小场景录屏/截图或在副本观察排队与抢行；不要用现实规则替代 |
| Q5 | 具体每个路口的转向箭头分配算法 | 仅知车道 flags/TurnLeft 等、No-turn 会改标线 | 对不同进口车道数/路口形状截图对比；仅作现象描述，不写算法 |
| Q6 | 信号周期、黄灯/全红/绿灯时长、感应延长阈值 | 二进制有自动状态机/计时器/信号组/CanExtend；没有玩家配时界面 | 不反推成官方数值；如需了解仅作版本敏感内部记录，手册不写秒数 |
| Q7 | 雨/雾/云对事故率的具体影响 | Wiki 只写天气/灾害一般性提高事故率；Climate 未列道路摩擦系数 | 游戏内难以隔离变量；手册只写“雪/冰雹/灾害等定性”，雨雾细则标未确认 |
| Q8 | Bus lane 允许哪些车辆进入、是否有 taxi/服务车例外 | 车道组件有 `m_BusLane`、`PublicOnly`、access restriction；语料未逐条列明 | 实机在 bus lane 观察出租车/配送车/警车/公交，结合 `road_graph`/截图；不把“仅公交”当已确认 |
| Q9 | 有轨电车在混合道路的精确占道/信号关系；电车是否受普通 traffic lights 分组控制 | 信号组含机动车道和行人过街；tram track 可 Replace；无专用电车优先工具证据 | 实机在有轨电车与交通灯路口观察相位/转向；未验证前不写“电车专用相位/优先” |
| Q10 | 暴雪/雪景隐藏视觉开关差异下，路况/事故机制是否完全一致 | 补丁说明明确“隐藏雪视觉不影响 gameplay simulation” | 可对照同一存档开/关视觉开关看路况视图/车流是否一致；手册可直接引用补丁说明 |
| Q11 | 自行车全部数值机制（车流减少 80% 的作用口径、使用率指标、家庭车辆预留概率） | 补丁页与 Bike 教程 research 有文字；原版 UI 数值/内部公式不公开 | 只用文字趋势，不自编分担率/弹性；需要时请 snapshot 读游戏自行车信息视图/截图 |
| Q12 | 2026-11-11 以后是否还有新补丁（当前日期 2026-12-19）修改交通/信号/车道 | 语料最后 wiki 抽取 2026-12-05，Game.dll 2026-11-11；未见更新版本 | 进游戏前核对 `Locale.cok`/`Game.dll` 时间、官方公告；若版本变了按 `upstream-sync-sop.md` 重审本笔记 |

## 12. 来源索引

### 12.1 cities2-kb wiki / research 页面

| page_id | 标题/URL | 版本/抽取 | 本笔记用途 |
|---|---|---|---|
| `roads` | Roads — https://cs2.paradoxwikis.com/Roads | oldid 6497，抽取 2026-07-11 | 道路类型表、限速、车道数、交通灯/Highway rules 列、环岛、停车、道路附件、维护库 |
| `traffic` | Traffic — https://cs2.paradoxwikis.com/Traffic | oldid 4256，抽取 2026-05-02；多节 outdated pre-release | 四维寻路、事故、跨城、服务车、应急车（需与补丁并用） |
| `policies` | Policies — https://cs2.paradoxwikis.com/Policies | oldid 3889，抽取 2026-05-02；last verified 1.0 | 限速/高速、Speed Bumps、Heavy Traffic Ban、Combustion Engine Ban、Roadside Parking Fee、停车费 |
| `climate` | Climate — https://cs2.paradoxwikis.com/Climate | oldid 2368，抽取 2026-05-02；last verified 1.0 | 季节、雪、除雪、天气、灾害对交通/救援影响 |
| `patch-1-0-x` | Patch 1.0.X — https://cs2.paradoxwikis.com/Patch_1.0.X | oldid 3208，抽取 2026-05-02 | 1.0.13/1.0.18/1.0.19 车道/掉头/事故/停车修复 |
| `patch-1-1-x` | Patch 1.1.X — https://cs2.paradoxwikis.com/Patch_1.1.X | oldid 4100，抽取 2026-05-02 | 1.1.5 站场停车、停车楼拥堵、公交直行偏好等 |
| `patch-1-2-x` | Patch 1.2.X — https://cs2.paradoxwikis.com/Patch_1.2.X | oldid 4401，抽取 2026-07-11 | 1.2.5 路口优先驶出、绿灯减速、路侧停车朝向、独立 bus lane 供电/照明 |
| `patch-1-4-x` | Patch 1.4.X — https://cs2.paradoxwikis.com/Patch_1.4.X | oldid 4969，抽取 2026-07-11 | Bike Patch 1.4.2f1 自行车道/停车/政策/资源配送改动 |
| `patch-1-5-x` | Patch 1.5.X — https://cs2.paradoxwikis.com/Patch_1.5.X | oldid 6332，抽取 2026-07-11 | 1.5.4 自行车 −80%、1.5.7 政策 20→50%、1.5.9 U-turn/选道、停车/公交修复 |
| `patch-1-6-x` | Patch 1.6.X — https://cs2.paradoxwikis.com/Patch_1.6.X | oldid 7032，抽取 2026-11-11 | 1.6.0 合法/非法 U-turn 成本、按出行类型寻路范围、雪景隐藏开关、停车相关修复 |
| `patch-1-7` | Patch 1.7 — https://cs2.paradoxwikis.com/Patch_1.7 | oldid 7094，抽取 2026-12-05 | Base Game Changes > Gameplay（反向车道/Replace Flip）；Editor（Car Lane 限制车型、Net Object Restrictions） |
| `creating-and-sharing-intersection-assets` | Creating and sharing intersection assets — https://cs2.paradoxwikis.com/Creating_and_sharing_intersection_assets | oldid 6357，抽取 2026-06-21 | 社区指南：自定义路口资产可保留环岛/禁转/信号灯等升级 |
| `everything-new-bike-patch-tutorial`（research） | Everything New in the Bike Patch Tutorial — https://www.youtube.com/watch?v=ILoq9ocvMsM | 发布 2025-11-19，报告 | 自行车四维、舒适度排序、停车/限制/政策、后续平衡补丁 |
| `lets-talk-transit-and-traffic`（research） | Cities: Skylines II - Let's Talk Transit & Traffic — https://www.youtube.com/watch?v=jBH86KmzME4 | 发布 2026-05-27，报告 | 1.5.9 车道选择/U-turn 澄清、首轮交通修复 |
| `iceflake-studios-reddit-ama`（research） | Were Iceflake Studios the new development team? — https://www.reddit.com/r/CitiesSkylines/comments/1t59nyo/were_iceflake_studios_the_new_development_team/ | 2026-05-06 起，报告 | 自动信号逻辑优先、逐路口配时属 mod；应急车辆行为当时未重点开发；自由时间→鲁莽驾驶 |
| `city-corner-series-1-8`（research） | City Corner series 1–8 — https://forum.paradoxplaza.com/forum/developer-diary/city-corner-1-upcoming-visual-updates.1897715/ | 2026-01-29，报告 | City Corner #7/#8 对交通迭代、按出行类型寻路、路径范围的理解 |
| `bridges-developer-diary`（research） | Bridges and Ports Developer Diary #1 — https://forum.paradoxplaza.com/forum/developer-diary/bridges-bridges-ports-developer-diary-1.1862912/ | 2025-10-14 | 可用桥升级 bus lane/tram track；不列入主结论时仍可作交叉参考 |

### 12.2 游戏内百科（`cities2-kb` 从安装版 `Locale.cok` 抽取）

- 路口/道路：`trafficlights`（Traffic Lights）、`trafficsigns`（Traffic Signs）、`roadservices`（Road Services）、`roadmaintenancedepot`（Road Maintenance Depot）、`trafficaccidents`（Traffic Accidents）、`roadsidedecorations`（Roadside Decorations）、`roads`（Roads）、`roadtools`（Road Tools）、`roadzones`（Road Zones）、`roadtypes`（Road Types）、`roadlanedirections`（Road Lane Directions）。
- 公交/慢行：`busstops`（Bus Stops）、`buslines`（Bus Line Tool）、`buses`（Buses）、`tramlines`（Tram Line Tool）、`tramtracks`（Tram Tracks）、`tramdirections`（Tram Directions）、`tramstops`（Tram Stops）、`taxistands`（Taxi Stands）、`taxis`（Taxis）。
- 天气/桥：`drawbridges`（Draw Bridges）、`liftbridges`（Lift Bridges）、`extremeweather`（Extreme Weather）、`weatherandtime`（Weather & Time；只说明 Photo Mode，不用于模拟结论）。

### 12.3 源码与安装版程序

- `vendor/cities-skylines-2-mcp/mcp-server/src/index.ts`：`cs2_upgrade_road`（585-600）、`cs2_district_policies`/`cs2_set_district_policy`（998-1035）、`cs2_traffic`（1468-1484）、`cs2_vehicles`（1501-1518）、`cs2_road_graph`（1533-1552）、`cs2_replace_road`（1743-1776）、`cs2_set_junction_control`（1870-1877）。
- `vendor/cities-skylines-2-mcp/CS2MCP.Bridge/RequestHandlers.Junctions.cs`：`SetJunctionControl`（节点≥3 道路、只写 TrafficLights/RemoveTrafficLights/AllWayStop/默认清空标志，重建节点）。
- `vendor/cities-skylines-2-mcp/CS2MCP.Bridge/RequestHandlers.Build.cs`：`kUpgradeNames`（387-401）将 grass/trees/wideSidewalk/soundBarrier/parking/lighting/median*/tram* 映射到 `CompositionFlags`。
- `vendor/cities-skylines-2-mcp/CS2MCP.Bridge/RequestHandlers.Vehicles.cs`：`stoppedWaitingFor` 语义（362-368）、`RoadGraph` 的 flow/volume、trafficLights/roundabout 布尔（418-490）。
- `vendor/cities-skylines-2-mcp/CS2MCP.Bridge/RequestHandlers.NetReplace.cs`：路网 Replace 时保留/识别 `Layer.TramTrack` 等（39 行附近）；具体游戏内兼容性需按工具注释与实测。
- 安装版 `Game.dll`（2026-11-11；SHA-256 见文首）只读元数据/IL：`Game.Prefabs.RoadPrefab`（`m_RoadType,m_SpeedLimit,m_ZoneBlock,m_TrafficLights,m_HighwayRules`）、`Game.Prefabs.RoadFlags`、`Game.Net.CarLane`（`m_AccessRestriction,m_Flags,m_DefaultSpeedLimit,m_SpeedLimit,...`）、`Game.Net.CarLaneFlags`、`Game.Net.ParkingLane`、`Game.Prefabs.TrafficLightData/TrafficLightObject/TrafficLightType`、`Game.Prefabs.TrafficSignType`、`Game.Net.TrafficLights/TrafficLightState/TrafficLightFlags`、`Game.Net.LaneSignal/LaneSignalType/LaneSignalFlags`、`Game.Simulation.TrafficLightSystem` 与 `.UpdateTrafficLightsJob`/`.InitializeTrafficLightsJob`。此部分为版本敏感的逆向补充，不是官方 API。

### 12.4 本仓文档

- `docs/manual/15-traffic-control-and-lanes.md`（已随 INDEX 于 2026-12-20 封板为 AUDITED；本笔记已纳入其来源与转换卡）。
- `docs/agents/traffic-control-agent.md`（只读工具/权限）。
- `docs/standards/CS2_CONVERSION_MAP.md` §3.1、§3.2、§4（标准转换卡与排除清单）。
- `docs/manual/01-highway-and-grid.md`、`03-active-and-parking.md`、`04-freight-and-ports.md`（本笔记 §10 对照对象；行号引用以 2026-12-19 当前稿为准）。
