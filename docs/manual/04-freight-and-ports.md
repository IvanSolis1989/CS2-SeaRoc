# 04 陆路货运与铁路物流（freight-logistics-agent）

> 状态：**DRAFT / 五维复核及离线回归通过，待实机验收**。本机 Steam build `26983845`，对应 [1.7.0f1 官方补丁](https://store.steampowered.com/news/app/949230/view/704412002724873322)。2026-12-20 的封板适用当时版本。
> 范围：本册主责**陆路货运、货运铁路/物流园区/仓储、重卡与燃油车区政策、陆侧集疏运、末端配送规划概念**；**港口/码头/船舶/航道/岸线、机场/飞机/跑道/货运航空本体归 14 航空与水运局**，本册只写其陆侧道路/铁路/仓储接口；产业生产、资源与供应链主责归 11。
> 加载纪律：仅引用本册 + `docs/manual/INDEX.md` 仲裁金字塔；1 格 = 8 m，1 km = 125 格。标准/论文只作转换后的概念或工具口径，不得把现实工程细节写进本册。
> 前置：主控先锁定 `finite` / `unlimited` 经济模式并绑定 `save_id`/`run_id`/`synthetic`/`revision`；模式未锁定不得出建设类提案。[工具: detect_game_mode.py]

## 0. 核心思想（概念层优先）

- **货运通达**：用货运站、仓储、工业和实际装卸点连通组织干线及配送；通过 `road_graph`、真实单行方向和瓶颈复测确认重货集散没有压住住区、学校和医院。客货分流是项目方案要求。
- **物流网络与多式联运**：货运站、仓储/物流园区、港口/机场陆侧换装点衔接干线和末端。节点选址核适用的干线、陆侧货运道路与本地配送网络，承担外贸才另核对应外联。[机制: cities2-kb Transportation]
- **末端配送**：从实际货运设施、工业或商店出入口查送达路线，优先用连接清楚的集散道路。区域瞬时货车统计和资源平衡用于发现异常；缺逐车 OD、满载或日量时保持盲区。
- **供给与运输**：本机百科确认火车、船与飞机可承担货运并降低货物运输成本。选址和改线后用 `production.resources[]` 缺口/产销、线路运营及车辆/瓶颈复测。 [本机百科: Cargo Transportation、Cargo Train Terminals]
- **先隔离、先替代、后禁行**：先完成物理客货分离、污染/噪声缓冲与替代货运走廊，再启用区政策；Policy 不能替代选址隔离，也不能在切断服务/清运/应急通路的前提下启用。[规则: 本手册 §3.4、§4][INDEX T1]
- **设施—政策—运营组合**：单靠修路建站或单靠禁行都不能治本；按“选址缓冲（09）→ 路网与集散（01/15）→ 仓储/铁路换装（04/02）→ 区政策与复测（04/15/06）”顺序组合，先基准档后试点、可回滚。[规则: 本手册 §3–§4][机制: cities2-kb]

## 1. CS2 实际机制与字段（只写游戏真实存在项）

### 1.1 路网、车辆与货运观测字段

| 数据块/工具 | 真实可读内容 | 货运用途与边界 |
|---|---|---|
| `roads` / `road_graph` | `roads[].prefab/start/end/length`；`road_graph.roads[]` 含 `flowPercent/volume`，`junctions[]` 含 `roadsConnected/segmentsConnected/trafficLights/roundabout/outsideConnection` | 正式道路图的 `outsideConnection` 用于定位道路外联。道路等级按 prefab 名间接推断。道路或另采轨道曲线若为 `ENDPOINTS_ONLY`，须从实景核曲线穿区、噪声距离与接轨。[工具: source_contract.py] |
| `traffic` | `cityTrafficFlowPercent`、`cityTrafficVolume`、`bottlenecks{count,lanes,items}`、`worstRoads{flowPercent,volume,worstPeriodFlowPercent,flowByPeriod}` | 看走廊、出入口和集散节点的流畅度变化、最差时段与游戏标记瓶颈。`flowPercent` 属通行状态；v/c、米制排队长度、逐车型 OD 和货运吨位见盲区契约。 [机制: RequestHandlers.Traffic.cs][工具: source_contract.py] |
| `vehicles` | `drivingVehicles/stoppedVehicles/byType{}`、`inArea{byType,destinations,stoppedWaitingFor}`、`queueHeads[]`、`deadlocks{count,items}`；`byType` 键含 `deliveryTruck`（配送货车）、`cargoTruck`（货运卡车）、`garbageTruck`、`postVan`、`workVehicle` 等 | `deliveryTruck`/`cargoTruck` 是配送/货运卡车的**瞬时代理统计**；可看停驶等待原因、queueHeads、deadlocks；**不是日车次/吨位/OD**。需要货运吨位、车次 OD、企业运费时统一标 `UNOBSERVABLE_MANUAL_CHECK`。[工具: CS2MCP RequestHandlers.Vehicles.cs:504-524] |
| `transit_stops` / `transit_lines` | `type`、`cargo`、`outsideConnection`、`prefab`、`position`、`station`、`road`、`active`、`lines[]`；线路可读 `type`、`isCargo`、`active`、`usage`、`passengersOnBoard` 等 | 核铁路、港口和机场外联时，须有对应运输类型且 `cargo=true`、`outsideConnection=true` 的有效停靠点，再以相应货线、停靠序列及实景核是否真正可用。源 `usage` 与报告 `cargo_on_board` 为瞬时观测，日吞吐、吨位及 OD 另证。 |
| `production` / `resources` | `production.resources[]`: `resource/unit/tradable/production/consumption/balance/status/households/companies/breakdown/panelFinalConsumers/importExport/stored/maxProduction`；`topDeficits/topSurpluses`；`resources` 为自然资源栅格/聚类 | 看资源缺口、产出/消费平衡、进出口净额代理与企业数；`importExport` 为贸易/仓储净额代理，不是精确进口占比或企业运费；`resources` 栅格不是剩余储量。企业利润/运费/租金诉求均无直读字段，需要时人工面板核验。[工具: source_contract.py][机制: cities2-kb Production] |
| `policies` / `districts` | 区政策列表及 `activePolicies`、District 多边形节点/面积 | 核验 `Heavy Traffic Ban`、`Combustion Engine Ban` 是否生效、District 边界是否把工业/货运设施/敏感片区错误合并。[工具: cs2_district_policies/cs2_district_detail] |

**观测盲区契约**：`v/c`、货运吨位、车次 OD、逐企业运费/利润、日配送车次、货运站吞吐量、排队米数和道路设计速度无直接字段。缺证输出 `UNOBSERVABLE_MANUAL_CHECK`；交通视图、货运线路与企业面板只能为实际显示或可核的项目补证。

### 1.2 盲区与人工复核提示（`UNOBSERVABLE_MANUAL_CHECK`）

| 盲区 | 原生状态 | 人工核验入口/代理 |
|---|---|---|
| v/c、道路饱和度/服务水平、米制排队长度 | 锁定快照没有这些字段 | `flowPercent`、瓶颈与 `queueHeads` 用于路段诊断；如需 v/c 或队列长度，必须有实际展示数据的来源，否则保持盲区。 |
| 货运吨位、车次 OD、日货车车次 | 无字段；`vehicles.byType` 仅瞬时计数 | 人工看货运线路/车辆面板；`transit_lines.isCargo/stops/usage`、`production` 平衡作代理 |
| 企业运费/利润、精确进口占比 | 无字段；`production.importExport` 为净额代理 | 经济/企业面板；用 `production.resources[]` 的 production/consumption/balance 估算并标注“代理/估算” |
| 货运站/港口/机场吞吐吨位、仓储占用率 | 无字段；线路 `usage` 为瞬时容量比 | 货运线路/站点面板与截图；仓储建筑信息面板人工记录 |
| 装卸泊位/路侧装卸时段、配送失败率 | 原版无专用泊位/时段机制字段 | 人工观察商业/工业缺货通知、`vehicles.stoppedWaitingFor` 与瓶颈；不得宣称已设专用装卸位 |
| 风向、污染源清单/半径、道路/轨道曲线真实几何 | 无风向/源实体/曲线控制点字段 | 09 人工看空气污染/天气视图；道路/轨道截图复核 `ENDPOINTS_ONLY` 曲线段 |

### 1.3 货运运输与设施机制

- **公路配送与就近购销**：企业通过配送货车/厢式车收发货；商业/工业建筑产生配送货车流；货运距离增加会提高企业运输成本，故企业倾向就近购销；城际过境车流会并入路网，外部连接间若修出更省成本捷径会把过境车引进来。[机制: cities2-kb Traffic/Transportation]
- **货运火车站（`Cargo Train Terminal` / `Cargo Transfer Station`）**：属于“铁路—卡车”换装/仓储节点。建成后企业即使**没有货运线路**也可把车站当进出货仓储点使用，功能类似配送中心；建立货运火车线路后，列车将来货运至车站储存，再由本地配送货车分送。企业把货物送到车站经铁路外运，比用卡车直运外部连接**更便宜、更快**（wiki 表述）。车站会生成大量货车流，必须优先保障道路连接与集散能力；可升级仓储与额外轨道；具体可用 prefab 以 `cs2_find_prefabs` 查得为准。[机制: cities2-kb Transportation]
- **多式联运接口（港口/机场分册归 14）**：`Cargo Harbor` 可升级铁路连接、额外吊机与仓储，`Cargo Plane`/机场货运航站属 14；港口/机场货运作业同样产生大量陆侧货车流。**04 只负责其陆侧道路/铁路接入、仓储缓冲与交通组织**；是否建、建在哪、岸线/航道/跑道/机型/泊位容量由 14 判定。[机制: cities2-kb Transportation/Service buildings][边界: 14 分册]
- **重卡禁行 `Heavy Traffic Ban`**：作为区政策核对当前启用状态、作用范围、允许的车型及高速影响；优先用 1.7 的政策提示与替代通道复查。配送与服务车辆的地方例外待实机，不能用区边界或旧百科案例代作通过证据。
- **燃油车禁行 `Combustion Engine Ban`**：区政策提示和区内车主/企业等适用例外待本机现行面板核验。政策启用后核工业/商店供给及外部配送、清运、邮政和消防可达。
- **服务车接续**：1.7.0f1 公园养护车沿道路行驶，步行街、单行及 Park Service Road 的具体车型准入须逐资产确认。布局货运设施、公交站或步道时检查连接冲突，特别查装卸入口与独立替代路径。 [官方补丁 Gameplay 与 Park Adventures]
- **无原版机制的常见误写**：无“逐路段禁货”、无“货车专用道”（公交专用道不能当货车专用道；车辆类型限制属 Editor 资产组件，不是玩家逐车道工具）；无拥堵费/区域定价/按距离定价、无配送时间窗、无装卸专用限时泊位、无 UCC/自提柜、无电动车/无人机配送车队、无 VRP 动态车队机制。[研究: §10.5；论文笔记 §5.4]

## 2. 核验依据与来源索引

- **本机与源码**：百科 `cargotransportation`、`cargotrainterminals`、`cargoroutetool`、`transportationoverview`；锁定 `RequestHandlers.Transit.cs` 与 `RequestHandlers.Vehicles.cs`。货运终端近工业点且需真实道路接入，货运铁路线路按终端选择并闭合。 [本机百科]
- 陆路货运和末端配送外部资料 [专项补读](../standards/reading-notes/07-04-02-gap2-special.md)、[配送论文档案](../papers/reading-notes/03-parking-freight-superblock.md)、[转换卡](../standards/CS2_CONVERSION_MAP.md)。
- **编辑器能力**：1.7.0f1 发给资产创建者的 `Car Lane` 车辆类型限制与 `Net Object Restrictions` 可定义资产行为，不作为既有存档逐车道禁货、逐位置禁装站点的写操作或只读字段。 [官方补丁 Editor]

## 3. 货运分区 / 走廊 / 仓储 / 铁路陆侧 / 重卡禁行规则

### 3.1 货运分区与选址

- 工业、物流仓储、货运站宜集中布局在城市外缘或工业组团边缘，紧邻对外高速/快速路/铁路接口，形成独立货运出入口；**不把物流园区、仓储或大型货运站放进市中心、居住区、学校/医院集中区或步行商业核心**。
- 物流园区/仓储与敏感受体（住宅、学校、医院、取水口等）之间按 09 的 T4 缓冲隔离，具体距离见 §4；重污染工业的选址与缓冲以 11/09 为准。
- 大型货运枢纽、港口/机场陆侧总规、新片区或涉及既有主干路/立交/跨河桥隧/岸线/地形平整的货运方案走 System 2 与人类市长 T0 审批，重大定位给 2 个备选。大型货运枢纽按 `hub` 触发 [施工前 TIA 准入](../tia-admission.md)，须列全部受影响路口，逐项核实同地点同游戏时段的流量、容量和 v/c，任一缺证或 v/c >0.85 即拒绝准入。审批和接单核验同一工单、方案和存档 revision 回执。
- 原版没有独立“城市配送中心”必选 prefab 或独立配送机制。可用货运站仓储、仓储类 prefab、工业/仓储分区或外环物流地块近似，资产与升级项按本节可用资产核验办理。
- **选址核验顺序**：① 道路等级与对外公路查 `roads.prefab`、`road_graph.junctions[].outsideConnection`，外贸使用的铁路、港口或机场门户则查对应类型的有效货运外联站、线路及实景；② 既有/规划敏感受体（住宅/学校/医院/水源）与 09 缓冲；③ 可用连片地块、地形/坡度与市政容量（05/07）；④ 集散道路余量与 `traffic` 瓶颈；⑤ 预算/维护费与分期。关键项缺失时在提案卡标 `UNOBSERVABLE_MANUAL_CHECK` 或 `[人工接管]`。
- **园区内部布局原则**：货运出入口独立设置并直接接入货运干路/对外连接，避免货车穿越办公/访客/步行主入口；仓储/站场与敏感受体之间留防护绿带/道路/市政走廊；内部道路与交通组织在 01/15 联审时复核（不写建筑尺度/装卸场工程尺寸）。
- **可用资产核验**：snapshot-analyst 先用 `cs2_find_prefabs` 核候选 prefab 和 `locked`，用 `cs2_prefab_info` 核尺寸与放置规则。出现 `stalenessWarning` 时锁定状态待核，须在当前存档初始化后回读，或由人工用当前面板确认。具体建筑是否可选仓储、额外轨道或港口铁路连接升级，须按目标资产回读当前面板中的可用项、解锁和接入形态。若未解锁或不存在，可评估外环工业仓储地块与可用道路接入，缺实机核验标 `[人工接管]`。

### 3.2 货运走廊与客货分离

- 货运主廊道优先走对外高速/快速路—城市主干路—货运站/物流园区；**不让货运流穿行居住片区、学校/医院或步行商业核心**（旧稿无依据的 150 m 数值口径已删除，不设为数值红线）。
- 对外连接与工业区之间应有直接、连续的货运路径；避免货运通道与公交走廊、生活性支路共线穿越。道路等级、匝道/立交与开口位置由 01 控制，单行/禁转/信号/环岛由 15 控制。
- 穿行诊断用 `traffic` 定位路段与时段，用 `vehicles.inArea.byType` 查看区域的 `deliveryTruck`/`cargoTruck` 瞬时量。`destinations` 和 `stoppedWaitingFor` 是区域分类汇总，不能建立逐货车 OD。`FREIGHT_THROUGH_RESIDENTIAL` 的 `--freight-threshold` 默认 50 日车次，须另有同口径流量、完整待核路径和住区边界。按已核路线及未核路线分别报告，零告警只说明所核证据未触发阈值。缺证或端点弦线不足以证明真实走向时标 `UNOBSERVABLE_MANUAL_CHECK` 并补实景。
- `DENSE_HIGHWAY_OPENING` 按输入开口的道路等级和走廊分组，检查同组任意一对的 XZ 直线距离。默认快速路 `<1000 m`、主干路 `<150 m`；改造前再核真实走廊、方向、层位、出入口与瓶颈。 [工具 T4: audit_multimodal_transit.py]
- **服务配送与重货集散**：在工业、货站、商店分别核实装卸出入口到集散走廊的可驶路径，避免为货站放大主干路新开口或诱导穿居住支路。可选路网、单行、禁转和区政策，经 01/15 联审。编辑器定义的资产限制要与普通存档路网操作分开。
- **跨区过境与捷径**：跨城/过境车流会利用更省成本的外部连接捷径并入路网（包括货运卡车）；新修货运连接或高速出入口前查 `road_graph` 连通性、`audit_road_hierarchy.py` 的 shortcut/高穿行度路段与 `traffic.worstRoads`，避免把过境重卡引入城区（01/15 联审）。

### 3.3 仓储与铁路陆侧

- **仓储/换装节点**：仓储/物流园区宜靠近对外货运走廊与工业组团，既服务本地配送，又避免配送车穿城；`demand.storage` 与 `production` 的缺口/盈余可作为仓储需求与布局的代理参考，最终以实际需求与预算复核。
- **铁路陆侧**：`Cargo Train Terminal` / `Cargo Transfer Station` 应设于工业区或物流园区边缘，独立于客运站，接入铁路干线与对外铁路连接，并以高等级道路接入货运走廊；车站会产生大量配送货车流，道路集散优先级应与站场同等重要，不能只接一条生活支路。
- **货运线路**：选可用货运站台、按终端顺序闭合线路，核实际开行与货物收发。市内铁路闭环可由轨道连通的 Rail Yard 发车。承担外贸的线路另核相应类型的货运外联站、实际连接与线路停靠。用 `transit_stops`、`transit_lines` 和实景对证，未开行时单查仓储建筑面板的实际收发。日吨位及替代卡车数独立取证。[本机百科: Cargo Route Tool]
- **港口/机场陆侧接口**：14 选定港口/机场及其货运设施后，04 负责核验陆侧道路/铁路接入能力、仓储缓冲与集疏运组织；港口/机场货运入口与客运/游客集散入口分离，避免货车流直接穿过港区外的生活街坊或旅游核心。港区/机场本体、岸线、航道、泊位、跑道、码头外观与升级件由 14 提出，复杂接轨/外观/地形由人类手操 `[人工接管]`。
- **仓储功能与边界**：仓储/物流地块用于缓冲产销、集中收发货与换装，不应替代工业生产用地；工业/仓储分区边界与本地配送需求匹配，避免“先大建仓储、无货源”或“有货源无集散空间”。大型仓储/枢纽不得贴邻旅游/滨水公共空间，涉及 12/14 时先联审。
- **大型枢纽一体化**：货运站/港口/机场陆侧如配置铁路连接或仓储升级，须同步核验站场道路集散、轨道接入与 02/14 边界；货流高峰期不得把排队车辆溢到主干路/生活街坊；具体站场尺度/轨道几何由 01/02/14 与 `[人工接管]` 复核。

### 3.4 重卡禁行与燃油车禁行规则

- **`Heavy Traffic Ban` 启用前置（缺一不得启用）**：
  1. **已有替代货运走廊**：01/04 用实际单行方向、节点、区边界和装卸点验证走廊接续；不要仅凭存在一条高速推断区规避成功。记录政策实际说明、替代路径与受影响设施。
  2. **District 边界正确**：禁行 District 不包含工业区、物流园区、货运站、港口/机场货运大门等货源地与关键通道；居住/学校/医院/步行街等敏感片区优先纳入，但须与工业/货运点分属不同 District。District 混合居住与工业时先拆分边界或改路网，不能靠禁行硬切。
  3. **服务/清运/配送通路复核**：人工确认垃圾清运、回收、邮政、消防/急救、市政重型服务车与商业配送未被切断；**不得假设本地配送/服务车自动豁免**（原版机制未确认）。若唯一通道会被切断，先改 District 边界或修替代路。
  4. **启用前后复测**：按 §3.2 在相同范围、路径与日车次口径下对比 `FREIGHT_THROUGH_RESIDENTIAL`，分别报告已核和未核路线。同步看 `vehicles.byType` 的 `deliveryTruck/cargoTruck` 与 `deadlocks`、`traffic` 瓶颈、`production` 缺货与商业/垃圾清运通知；至少观察 1 个游戏周期（人工复测口径，非脚本硬阈值），若配送失败/缺货/拥堵转移到相邻居住区，按项目规则回滚政策。
- **边界与例外**：禁行不能替代物理客货分离与 09 缓冲，不得以“已开禁行”为由让货运走廊贴居住区走；工业/港区/货运站周边不设重卡禁行。垃圾清运、回收与消防/应急路线见 07/13。
- **燃油车禁行的项目门禁**：启用前看当前政策提示、边界和受影响车型，联审 02/03/09/10/15 与 06 预算，保留可回滚基线。启用后复测外部配送、服务和应急车，查缺货与清运变化。
- **政策复测监控表（人工/代理口径）**：

| 监控项 | 数据/来源 | 判定与动作 |
|---|---|---|
| 重卡/配送车活动 | `vehicles.byType.deliveryTruck/cargoTruck`（瞬时代理） | 数量异常波动、停驶/绕行增加 → 人工查线路/配送面板，必要时回滚 |
| 拥堵与瓶颈 | `traffic.cityTrafficFlowPercent`、`bottlenecks`、`worstRoads` | flowPercent 下降、瓶颈扩散到相邻居住/工业入口 → 查替代路径 |
| 停驶/死锁 | `vehicles.queueHeads`、`deadlocks`、`stoppedWaitingFor` | 出现 deadlock/异常排队 → 优先查单行/禁转/禁行叠加 |
| 工业生产与供给 | `production.resources[].balance/status`、`topDeficits` | 缺货/缺口扩大且与政策时间相关 → 回滚或调整 District 边界 |
| 商业/清运/市政 | 游戏内通知、垃圾/清运面板、人工截图 | 配送失败/垃圾积压/服务车无法到达 → 回滚 |
| 污染/噪声 | `gridmaps` 与 09 工具复测（可选） | 热点未降或转移到邻区 → 联合 09 复核与调整缓冲 |

- **政策叠加顺序**：先物理隔离/替代走廊，再重卡禁行（如确需），最后才评估燃油禁行；不要同时启用多个 District 政策导致归因困难；每次仅改一项并留基准档/截图。
- **District 边界操作**：尽量以主干路/河流/铁路等天然屏障划分；每轮检查 `cs2_district_detail` 的 `nodes/polygonArea` 与政策列表，确保禁行边界不在工业地块或货运出入口上“切一刀”。

### 3.5 资源短缺、终端库存和末端取货

- **沿货物链逐段问证。** 铁路货运核可用站台、可返回起点的线路和 Rail Yard。承担外贸时加核对应外联。未设货线时，企业也可能通过终端仓储本地交付和取货，需将道路收发与实际铁路收发分别留证。港口装有兼容铁路连接后可纳入联运，港区内部与机场设施归 14。当前资产和升级依存档解锁、DLC 和实机回读确认。[本机百科 Cargo Route Tool、Cargo Train Terminals；Paradox 公共与货运交通](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/public-cargo-transportation)
- **对照同种资源的三个位置。** 全城 `production.resources[]` 的 `balance` 是产量减消费，负值可由贸易平衡；全城 `stored` 不等于一座货站库存。货站面板资源标色里的红色表示该建筑低于目标储备，绿色表示其有余货待外运，均不自动代表全城短缺或盈余。拿全城该物品 `balance`、实选终端储备和受影响工厂/商店的缺货通知对照，并核时间与统计口径。缺少终端面板或消费端证据时，仅报告观测到的一段。 [Paradox 货运库存说明](https://www.paradoxinteractive.com/games/cities-skylines-ii/news/quays-and-piers-patch)
- **避免把相邻故障归在同一处。** 若终端有同种物品、消费端仍短缺且装卸口的 `cargoTruck`/ `deliveryTruck` 队首反复停在门户，先核道路方向、装卸进出和禁行边界；此时再加列车可能只堆库存。若门户可驶、全城与终端同种资源都偏紧且没有开行列车或外部接续证据，先查线路/外联及 11 的上游生产。若终端红色但消费端无缺货通知，可能只是储备回补；等待同口径下一次观测再判。车辆区域分类与瞬时 `cargo_on_board` 只能证明当次状态，无法确定资源 OD、日吨位或替代几车。
- **低成本修复到结构备选。** 先核实际装卸点、车辆可驶性与运营配置，区分试点调整单行、出入口或时段，随后才比较切换集散线路、货站布置或铁路外联。交 01/15 附门户 ID、方向和队首；交 11 按同种资源附全城、终端、消费端证据；交 14 附陆侧断点。前后同资源、终端和时段复测库存、消费端告警、实际列车和周边道路，若只把拥堵转往居民支路，不能结案。

## 4. 污染 / 噪声 / 安全边界接口（引 09 / 13 / 15）

- **工具 T4 缓冲（非国标原文值；仅引用 `audit_city_systems.py` 常量，详细解释归 09）**：

| 源类型（`POLLUTION_BUFFER` / `NOISE_BUFFER` 键） | 污染缓冲（源点到受体点筛查） | 噪声缓冲（源点或线段到受体点筛查） | 04/14 接口说明 |
|---|---|---|---|
| 货运站/物流园区/港口陆侧（`freight` / `port`） | 500 m = 62.5 格 | 150 m = 18.75 格 | 货运站与港口/机场陆侧共用接口口径；港口本体选址/岸线归 14，09 复核敏感受体 |
| 一般工业（`industry`） | 400 m = 50 格 | 100 m = 12.5 格 | 工业区与居住/学校/医院间按 09/11 留隔离缓冲 |
| 重污染工业（`heavy_industry`） | 800 m = 100 格 | 100 m = 12.5 格 | 工业选址与下风向/下游风险归 11/09，04 不重复设阈值 |
| 铁路线（`rail`/`railway`/`train`） | — | 50 m = 6.25 格 | 货运铁路曲线端点几何不得用于弦线噪声判定，须人工截图复核 |
| 快速路/高速/主干路（`expressway`/`highway`/`arterial`） | — | 50 m = 6.25 格；次干 30 m = 3.75 格；支路 20 m = 2.5 格 | 货运走廊选线按 09 噪声缓冲核验，树带仅辅助、不替代退界/声屏障 |
| 其他污染源（电厂、垃圾、回收/污水等） | 见 09/07：800/1000/300 m 等 | 见 09 | 04 不把环卫/污水/电厂距离条款写入货运规则；由 09/07 主责 |

- **判定边界**：脚本按 XZ 平面源点或道路/轨道线段至受体坐标做初筛。实际用地边界及隔离范围须用已核地块边界和实景另查，比较敏感受体用地最近边界。缓冲带只放防护绿地、道路、市政走廊、停车等隔离性用途；不得划入居住、商业、学校、医院或养老院。风向、下游、水源、取水口与污染源清单盲区按 09 执行，风向未知时沿用 `max(基础缓冲,1000 m)` 的保守筛查。
- **工具输出与几何**：`audit_city_systems.py` 输出 `POLLUTION_BUFFER_VIOLATION` / `DOWNWIND_POLLUTION_RISK` / `NOISE_BUFFER_VIOLATION` / `WATER_INTAKE_CONTAMINATION_RISK`；目标 critical/high 清零。风向、污染源类型/位置、道路/轨道曲线真实几何（`ENDPOINTS_ONLY`）无直读字段时必须 `UNOBSERVABLE_MANUAL_CHECK` + 人工截图，不得按 0/弦线放行。
- **安全/应急/服务接口（13/07/03/15）**：禁行 District、单行道、Pedestrian Street、路障/封路式改造不得切断消防/急救/警察（13）、垃圾/邮政/市政服务车（07）与商业配送（03/04）通路；大规模改造需保留服务车环路与应急替代路线。重型车辆通行噪声/振动问题按 09 噪声缓冲与 03/15 慢行街设计处理；学校/医院/步行街周边优先宁静化与分流，而不是只靠禁行。
- **与 09 的分工**：04 只把货运源头、线路、站场坐标和暴露距离交给 09；09 负责工具 T4 数值/风向/水体/污染源清单/复核裁决。04 不自行另设污染/噪声阈值，也不引用不存在的国标距离。[本手册 §2][09 分册]
- **与 13/15 的安全接口**：危险品/重货运输、学校/医院/步行街周边优先考虑降速/宁静化（15）与应急替代通道（13）；可动桥/灾害封路会中断货运/服务车通路，需保留备用路径并人工核验（15/09）。

## 5. excluded_non_cs2 清单（不写入手册操作或硬阈值）

- **迁往 14 分册**：港口/码头/泊位/航道/岸线/船舶/货船/油轮、机场/跑道/航站楼/飞机/货运航空、港区外观与海岸/填海/地形改造、港口/机场本体占地尺寸与工程升级件；04 仅保留陆侧接入接口。
- **工程与构造细部**：道路/铁路路基、轨道曲线半径、轨枕/道床/限界、站场配线工程、仓库结构与消防构造、道路宽度/缘石半径/视距三角、装卸机械型号等。
- **无游戏字段的物理量/标准误引**：dB(A) 直接限值、g/km 或 ton·km 排放、企业级排放因子；400/500/800/1000 m 或 150 m 作为国标原文的写法；GB 50137/GB 3096/CJJ 37/GB/T 50546 中并不存在的客货分离/货运站/退界条款；精确垃圾/污水设施国标距离（归 09/07）。
- **原版无机制**：逐路段/逐车道禁货；货车专用道（bus lane 不是货车专用道；Car Lane restricted vehicle types 是 Editor 资产设置）；拥堵费、区域/按距离定价、配送时段/时间窗、装卸专用限时泊位、UCC/自提柜/快递柜、电动车/无人机/货运自行车配送车队、VRP/动态路径/车队平台、按车型分配末端配送车队。
- **无字段数据与不可伪造指标**：v/c、HCM 服务水平、米制排队长度、货运吨位、车次 OD 矩阵、逐企业运费/利润、精确进口占比、日配送车次、车站吞吐吨位；`importExport`、`vehicles.byType`、`flowPercent` 只能作代理，不等同于这些指标。
- **论文纠偏与来源缺口**：删除 Ranieri 2018 未支持的“外环1–2 km配送中心/外部公路货运占比≤50%/每列货轮替代重卡 OD/电动车末端配送”全部归属与数值；原 Freight MFD 误名文件实为 Fuad et al. (2022) DQN 论文、已按实际题名归档，Freight MFD 原文列来源缺口，不得作为 04 依据；未取得完整原文或未完成全本阅读/转换卡的物流园区/货运枢纽国标数值不写入本册。
- **非 CS2 业务口径**：企业战略/税收优惠、物流企业运营 KPI、城市配送碳核算、道路货运年检/从业许可等，均不作规划院游戏内判据。
- **不得冒充 CS2 机制的标准概念**：货运枢纽分级/物流园区分类代码、仓储用地容积率/建筑系数、配送中心服务半径、共同配送组织模式等只可作规划背景，无游戏对应字段或资产时不得写成可执行规则；未取得完整原文或未完成全本台账的标准不引用数值。
- **版本敏感边界**：区政策文字、车型例外、Park Service Road 与实际装卸可达需本机观察；1.7.0f1 官方已列 Supply Chains Creator Pack 的 Livestock Processing Facility 可能报 `No Pedestrian Access`，单一通知还应核对真实路径。

## 6. 提案卡字段与跨局联动（≤20 行提案卡）

- `[依据]` 本册 §1–§4 条目 + `cities2-kb` 机制/研究笔记 + 脚本证据；标注 `[工具:T4]` 与 `[论文/参考概念]` 定性。
- `[模式/身份]` `finite` / `unlimited`（未锁定先阻断）+ `save_id`/`run_id`/`synthetic`/`revision`。
- `[现状]` 现有货运站/仓储/港口机场陆侧位置、货运线路 `isCargo/active`、工业/仓储分区与需求、道路等级与对外连接、`traffic` 瓶颈/flowPercent、`vehicles.byType` 代理、`production` 缺口/进出口代理、最近敏感受体与 §4 边界、缺失数据清单与 `UNOBSERVABLE_MANUAL_CHECK`。
- `[提案]` 候选货运走廊坐标/路段/道路等级、仓储/货运站选址（重大项给 2 个方案）、铁路/陆侧接驳、District 边界与政策名单、替代货运路径、需 01/02/05/06/09/11/12/14/15 联审项、分期与回滚基准槽。
- `[冲突仲裁]` T0–T5 冲突与裁决；污染/噪声/水源/安全红线未清不得进入施工单。
- `[风险/审批]` `[人工接管]` 清单（复杂铁路接轨、港口/机场外观、地形/岸线、不可自动布局资产）、`UNOBSERVABLE_MANUAL_CHECK` 人工核验提示、预算/OPEX 风险与复测计划。
- 流程纪律：主控只读稀疏摘要和 ≤20 行提案卡。施工由 builder-ops 持 `work-order.lock` 串行执行，先路后楼，工具支持且适用才做 `dryRun`，需预演但无能力的步骤交 `[人工接管]`，失败 满 2 次熔断。builder 回执 ≤15 行；04 不直接调用 CS2 写工具。
- **联审纪律**：仅命中触发条件才唤醒对应局；未命中不打扰；输入缺失（缺 `audit_*.json`、缺补录 flow、缺风向/几何）先请 snapshot-analyst 补采摘要或请人类人工面板核验，不得按 0/绿灯假设。各局回执给 04：结论、改动/约束、证据定位（文件/条款/工具输出）与未消除风险。
- **回执与留痕**：政策启用/调整前后留存 `audit_*.json` 摘要、截图/面板时间与回滚基准槽；旧 revision 产物失效需新 run 重扫（INDEX 身份契约）。

| 联动局 | 触发条件（命中即联审） | 04 需提供给对方/需对方确认 | 依据 |
|---|---|---|---|
| 01 路网 | 货运走廊新增/改线、货运站或港口/机场陆侧出入口接主干路/立交/跨河桥隧；开口过密或存在 Braess/捷径风险 | 04 给廊道坐标、出入口、替代路径；01 确认道路等级、立交匝道/开口间距、过境剥离与路网冗余；曲线/桥隧/地形按 `[人工接管]` | `audit_road_hierarchy.py`；`audit_multimodal_transit.py` dense_openings |
| 02 轨交公交 | 拟建/调整货运铁路、货运转运站、港口铁路连接或货运线与客运/公交走廊交叉 | 04 给货运线路/站址与陆侧集疏运需求；02 确认客货分离、对接外部铁路、避免挤占客运站/公交走廊 | `transit_stops/transit_lines`；机制 Cities2-kb Transportation |
| 05 用地住房 | 新增工业/物流/仓储用地、货运设施影响居住/学校/医院/地价或需 TIA | 04 给选址与缓冲范围；05 确认区划、用地混合、TIA/系统 2 与住房/地价外溢 | INDEX 联审；05 分册 |
| 06 经济财政 | 新建货运站/仓储/港口陆侧或购置升级、生产缺口/进出口异常、`finite` 现金/OPEX 紧张 | 04 给投资/维护与贸易代理；06 核预算、现金储备红线、贷款与分期；`finite` 下优先低成本干路 | `budget`/`production`；`city_growth_check.py` |
| 09 生态韧性 | 货运走廊/站场/陆侧园区靠近敏感受体、水源/生态敏感区；风向未知或几何仅端点 | 04 给源点/廊道坐标与距离；09 判污染/噪声/水/下风向与 T4 边界，输出 `UNOBSERVABLE_MANUAL_CHECK` 项 | `audit_city_systems.py`；09 分册 |
| 11 产业资源 | 新增/扩建工业、资源开采加工、仓储需求、供应链缺口或进出口压力 | 04 给物流/仓储/陆侧接口建议；11 确认资源—加工—商业闭环、工业类型与污染边界，避免把高污染货流贴居住 | 11 分册；`production`/`resources` |
| 12 旅游休闲 | 货运走廊/仓储/港区靠近旅游景区、滨水地标、游客集散或步行街 | 04 给出入口与货车流线；12 确认不侵蚀旅游吸引力/滨水公共空间/游客安全，集散客货分离 | 12 分册；INDEX 联审 |
| 14 航空水运 | 港口/码头/机场/货运航站、岸线/航道/跑道或陆侧集疏运接口 | 14 决定门户选址/规模/水空设施与岸线约束；04 负责陆侧道路/铁路/仓储接入与缓冲；联合核验货车流与噪声污染 | 14 分册；`service-buildings`/`transit_stops` |
| 15 交通组织 | 单行/禁转/信号/环岛/限速/道路改型影响货运或服务车路线；Heavy Traffic Ban/Combustion Engine Ban 与路网组织叠加 | 04 给货运走廊与替代路径；15 确认单行配对、路口控制、慢行/公交冲突与服务车不为逆行绕死；政策启用后复测 `vehicles`/`traffic` | 15 分册；研究 §10.5 |
| 附：03/07/13 | 装卸/路侧停车/步行街改造、垃圾/邮政/市政清运、消防/急救通路受影响 | 03 核装卸与慢行冲突；07 核清运/服务车余量；13 核应急替代通路；任一受影响先改边界/路网再启用政策 | 03/07/13 分册 |

## 7. Anti-Patterns（严禁 → 连锁后果 → 正确替代）

| 严禁 | 连锁后果 | 正确替代 | 溯源 |
|---|---|---|---|
| 在居住/学校/医院/步行街 District 启用 `Heavy Traffic Ban`，却没有替代货运走廊 | 货车绕行相邻居住区或配送失败、工业缺货、商业断供、清运异常、拥堵转移 | 先经 01/04 修通高速/外环—货运干路—货运站替代路径，确认边界不含工业/货运设施，复测 `FREIGHT_THROUGH_RESIDENTIAL` 与 `vehicles`/`traffic` 后再启用 | 机制 Policies；工具 `audit_multimodal_transit.py` |
| 把重卡禁行当物理隔离替代品，或假设本地配送/服务车自动豁免 | 服务车/垃圾/邮政/消防被卡、工业与商业断供；禁行区仍被污染/噪声包围 | 先做选址缓冲与客货分离；禁行仅作补充，人工核验所有服务/清运/应急路线，必要时改 District 边界或修替代路 | 机制 Policies/研究 §10.5；07/13 |
| 把货运主廊道、货运站或港口/机场出入口接进生活街坊、公交走廊或支路；误以为可设“卡车专用道”/逐路段禁货 | 重卡穿区、学生/医院高危、公交与慢行被挤压、瓶颈转移到下一个路口；规则无法落地 | 用对外高速/快速路/主干路组织货运，独立接入货运设施并优先保障站场集散；无专用道时用道路等级/单行/区政策组合，不伪造机制 | 机制 Roads/Traffic；研究 §10.5 |
| 忽略单行/步行街/禁转改造对服务车与配送车的绕行影响 | 垃圾/邮政/消防/商业配送绕远或无法到达，垃圾积压、建筑缺服务、商业订单失败 | 改造前查服务车路径与替代环路，改后复测 `vehicles.deadlocks/queueHeads`、交通瓶颈与服务覆盖；与 03/07/13/15 联审 | 机制 Roads §Directions/研究 §3.1 |
| 0–5000 人冷启动或 `finite` 现金紧张时抢建 `Cargo Harbor`/货运铁路终端/大型物流园 | 高 CAPEX/OPEX 拖垮现金流，路网未成形时大量货车流堵死集散区，占位与负担超需求 | 冷启动先用对外公路/铁路连接+工业货运干路；港口/机场门户由 14 按需提出；货运铁路/仓储待产业需求、预算、缓冲与审批成熟再建 | 机制 Transportation；06/14 分册 |
| 货运站只接支路、不接铁路干线与对外连接，或与客运站混设在同一走廊 | 货车排队溢出到生活支路，客货冲突、站场吞吐低、列车接发困难 | 站场独立设于工业/物流边缘，同接铁路干线/对外连接与高等级货运道路；02/01 复核接轨与道路集散，复杂接轨 `[人工接管]` | 机制 Transportation；02/01 |
| 把货运站/仓储/港口陆侧贴着住宅、学校、医院或水源，指望行道树/绿篱抵消污染噪声 | 空气/水/噪声污染与健康风险，地价下滑，T1 红线触发 | 按 §4 的 09 T4 缓冲与下风向/下游/水源规则隔离；缓冲带只放绿地/道路/市政走廊/停车，不建敏感受体 | `audit_city_systems.py`；09 分册 |
| 把 Ranieri 的 1–2 km 配送中心、≤50% 外部公路占比、列车货轮替代 OD、电动车配送等误归属写成游戏规则；伪造吨位/OD/v/c | 规划结论无依据、验收无法测、误导投资与政策 | 仅保留外部性与五类创新概念；CS2 只写可操作布局/政策/字段，盲区一律 `UNOBSERVABLE_MANUAL_CHECK`，来源纠偏见 §2/§9 | 论文笔记 §5/§9；本册 §5 |
| 用 `traffic.flowPercent` 高低或 `vehicles` 总计数直接宣称货运合规/无穿行，忽略 OD/吨位盲区 | 误判绿灯、漏掉货运穿行/缺货/拥堵 | 明示 `UNOBSERVABLE_MANUAL_CHECK`，用 `vehicles.byType`、瓶颈/死锁、补录 flow 与人工线路面板交叉核验，不把代理当硬证据 | 本册 §1.2；capability-truth-matrix |
| 把仓储/物流园区或货运入口贴近旅游景区/滨水公共空间且不做客货分离 | 游客安全/体验下降、滨水/公共空间被货车流侵蚀、与 12/10 冲突 | 仓储/货运入口避开旅游核心与滨水地标，游客集散与货运流线分离，与 12/10/14 联审 | 12 分册；INDEX 联审 |

## 8. 冷启动 0–5000 人（物流口径，非脚本硬阈值）

- **先锁模式与身份**：主控确认 `finite`/`unlimited` 与 `save_id/run_id/synthetic/revision`，未锁定不出建设提案；0–5000 人阶段以低成本、可逆的对外通道与工业区道路接入为主。
- **默认配置**：优先打通对外公路（地图已有对外高速/铁路连接视地图而定）—工业区货运干路—居住区隔离；不抢建港口/码头/机场（归 14）、不抢建大型货运铁路终端/大型仓储园。原版没有独立“配送中心”必选资产，小规模配送由商业/工业建筑生成的配送货车完成。
- **升级触发**：当工业/商业需求与 `production` 缺口或进出口压力出现、多次采样示踪配送/货运卡车持续拥堵或 `traffic` 瓶颈重复出现在工业出入口、06 确认预算可承受且 09 核缓冲可达标时，再评估仓储/物流地块与货运站。市内铁路须有 Rail Yard 与可用线路闭环，外贸才另核对应外联。港口/机场由 14 主导，重大新片区/铁路干线/大型枢纽走 System 2 和人类市长 T0 审批（给 2 个备选），大型货运枢纽同时按 `hub` 过 TIA。
- **冷启动验收底线**：补录可核日车次、真实路径和住区边界后，用 `audit_multimodal_transit.py` 的 `freight_residential_conflicts`、`freight_residential_checked_routes`、`freight_residential_unverified_routes` 和 `freight_residential_check_status` 对照实际路线清单。`audit_road_hierarchy.py` 的零发现亦须结合 `freight_flow_paths` 盲区，覆盖不足标 `UNOBSERVABLE_MANUAL_CHECK`。`audit_city_systems.py` 无污染/噪声/水源 critical/high，敏感受体边界与曲线另核。货运走廊不穿市中心高穿行度主干，确需 `Heavy Traffic Ban` 时须已有替代走廊并人工确认服务、清运及应急通路。
- **接力与回滚**：snapshot-analyst 只读采数并输出 `audit_*.json`；复杂港口/机场外观、铁路接轨、地形/岸线由人类 `[人工接管]`；施工只由 builder-ops 在人类批准与持锁后执行，施工前后存基准槽/复测，恶化即回滚；严禁 04/规划局直接写档或调用 CS2 写工具。

| 阶段 | 负责方与动作 | 验收/留痕 |
|---|---|---|
| 模式/身份 | 主控确认 `finite`/`unlimited` 并绑定身份；未锁定不派建设单 | `logs/save-profile.json`/`detect_game_mode.py`、`IDENTITY_*` |
| 采数与摘要 | snapshot-analyst 只读采数，运行 `audit_*.json`、`find_buildable_zone`、`city_growth_check` 摘要 | 缺数据标 `UNOBSERVABLE_MANUAL_CHECK`；04/主控不读 raw JSON |
| 提案与审批 | 04 出 ≤20 行提案卡；01/02/05/06/09/11/12/14/15 联审；重大项人类市长 T0/System 2 | 2 个备选、冲突仲裁、人工接管清单 |
| 施工 | 仅 builder-ops 持 `work-order.lock`（含 revision），0 倍速、基准槽、按适用工具能力预演、先路后楼、失败 满 2 次熔断 | builder 回执 ≤15 行；空闲无锁；按其流程更新台账/注册表 |
| 验收/回滚 | snapshot-analyst 复测；carto 出图；人类核验 `[人工接管]` 与盲区 | 对比前后 KPI/代理；恶化按基准槽回滚并记录 |

## 9. 来源与复核记录

- **已读取并用于本稿核对**：`AGENTS.md` §7、`docs/manual/INDEX.md`、`docs/standards/COLLATION_RULES.md`、`docs/standards/CS2_CONVERSION_MAP.md`、`docs/standards/TAXONOMY_REVIEW.md`、`docs/papers/reading-notes/03-parking-freight-superblock.md`（Ranieri 2018 全文 18/18 页；选取 16 档案错配记录）、`docs/research/cs2-traffic-mechanics.md` §10.5 及服务车/单行/道路/政策相关节、`docs/standards/reading-notes/03-active-parking-street.md`、`docs/standards/reading-notes/11-12-14-industry-tourism-transport.md`、`docs/capability-truth-matrix.md`、`scripts/audit_multimodal_transit.py`、`scripts/audit_city_systems.py`（`POLLUTION_BUFFER`/`NOISE_BUFFER` 常量）、`docs/manual/04-freight-and-ports.md` 旧稿；机制侧核查 `cities2-kb` Policies/Transportation/Service buildings 与 CS2MCP `RequestHandlers.Vehicles.cs`。
- **旧稿纠偏清单**：① 删除/迁移港口/码头/岸线/航道/货船/港口尺寸与海岸工程（归 14），04 只留陆侧接口；② 删除或降为概念：Ranieri 未支持的 1–2 km 配送中心、≤50% 外部公路占比、列车/货轮替代 OD、电动车末端配送等归属；③ 删除逐路段禁货、卡车专用道、拥堵费、配送时段、自提柜/UCC、电动配送车等原版无机制表述；④ 删除国标误引：CJJ 37/GB/T 50546/GB 50137/GB 3096 不含本册旧稿所称客货分离/货运站/退界条款，400/500/800/1000 m 与 150 m 等一律改标 09 工具 T4；⑤ 删除旧稿中大量重复清单与垃圾/污水/电厂国标细目（归 07/09）；⑥ 重卡禁行改为仅按 District `Heavy Traffic Ban`（高速不受影响；本地配送/服务车豁免未确认）与 `Combustion Engine Ban` 写机制，不假设豁免；⑦ `Cargo Train Terminal` 补充“无货运线也可作仓储/类似配送中心、建线后接收外部来货、货车流大需优先道路集散”等已核机制；⑧ 补充 `vehicles.byType(deliveryTruck/cargoTruck)`、`transit_stops.cargo/outsideConnection`、`transit_lines.isCargo`、`production`/`resources` 字段与 `UNOBSERVABLE_MANUAL_CHECK` 盲区。
- **来源缺口**：选题 16「Freight MFD」正确原文尚未取得合法公开全文（已在 `docs/papers/sources.json` `known_gaps` 与 `docs/papers/INDEX.md` 登记）；原误名的 `Freight_Macroscopic_Fundamental_Diagram_1.pdf` 实为 Fuad et al. (2022) DQN 信号控制论文，已于 2026-12-20 按实际题名 `Adaptive_Deep_Q_Network_Traffic_Control_Fuad_2022_Sustainability.pdf` 归档案（仍**不是 Freight MFD**）；本稿不引用任何 Freight MFD 规则。物流园区/货运枢纽标准（GB/T 21334、GB 51157 等）已全本阅读并登记台账，转换卡见 `CS2_CONVERSION_MAP.md` §6，仅取概念、不写工程数值规则。
- **待实机/人工复核**：`Heavy Traffic Ban` 对本地配送/服务车是否豁免、工业/商业内部是否有准入例外；`Combustion Engine Ban` 对外部配送/服务/应急车辆的实际影响；单行/步行街/禁行组合下服务车绕行与缺货风险；不同 District 边界与政策叠加的实际效果；`Cargo Train Terminal`/`Cargo Transfer Station`/仓储 prefab 可用性与接轨形态；`audit_multimodal_transit.py` 的货运冲突判定在补录 flow 数据下的表现；几何 `ENDPOINTS_ONLY` 曲线段需人工截图确认。
- **版本/工具常量**：`POLLUTION_BUFFER`/`NOISE_BUFFER`/`FREIGHT_THROUGH_RESIDENTIAL` 阈值等以脚本当前常量为准；脚本更新或上游 CS2MCP 变化须按 `docs/upstream-sync-sop.md` 与项目规则复审本册，手册不替代脚本常量。
- **台账与转换卡**：本册 Ranieri 概念、09 T4 接口、货运机制已登记到 `CS2_CONVERSION_MAP.md` §6；`READING_LEDGER.json` 对应标准/论文 `full_read=complete`；GB/T 21334 等物流园区标准仅取概念、不写数值规则。
- **状态与复核记录**：2026-12-20 封板记录适用当时修订版。本轮独立五维复核与离线回归记录见总索引。
