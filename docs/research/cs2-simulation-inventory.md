# CS2 实际模拟机制总清单（Simulation Inventory）

> 调研日期：2026-12-19。范围：Cities: Skylines II **原版 + 官方免费补丁 + 官方 DLC/内容创作者包/资产包**，本地语料覆盖至 **1.7.0f1（Park Adventures，2026-12-02 发布）**。不含 mod 改写后的行为、前作 Cities: Skylines 1 规则或现实工程规范（除非明确标注为规划院 T4 工具代理）。
>
> 用途：作为 `docs/manual/01`–`15` 的机制边界、主责划分与“可写入/不得写入”依据；不替代各分册的全本阅读台账、转换卡与独立红队复核。

## 0. 证据口径、版本与总览

### 0.1 证据代号

| 代号 | 来源与位置 | 规模/版本 | 使用规则 |
|---|---|---|---|
| `[kb: page_id §section]` | 本地 cities2-kb Wiki 语料：`vendor/Cities2-MCP/cities2_mcp/data/index/{pages,chunks}.jsonl`（上游 `cities2-docs`） | 148 页 / 1320 chunks；manifest `generated_at=2026-12-05`，`current_game_version=1.7.0f1`；CC-BY-SA-3.0 | 正文引用 page_id 与章节。单页自带“last verified version”标签不一致：`services/economy/policies/zoning/climate` 等多标 1.0，`service-buildings` 标 1.5/1.6，`map-creation-*` 标 1.6 已验证，补丁页到 1.7。**旧页与补丁冲突时以较新补丁页/research 为准**。 |
| `[kb-research: page_id §section]` | 本地 research 语料：`vendor/Cities2-MCP/cities2_mcp/research_data/index/{pages,chunks}.jsonl`（25 篇开发者日志/官方直播整理） | 221 chunks；最新报告 2026-07-23；MIT | 用于解释机制意图与版本变化；与更新补丁冲突处以更新补丁为准。 |
| `[enc: entry_id]` | 从本机 `Game/Locale.cok` 读取的百科条目。旧缓存与安装文件来源分别核对 | `26983845` 基础文件含休闲、休闲多样性、公园分区及类型、教育路径和地价相关词条 | 术语与界面文字须结合对应 build、补丁、资产或工具说明确认实际行为。基础语言包中可出现尚未取得授权的 DLC 文案。 [本机哈希及版本](cs2-build-26983845.md) |
| `[repo: docs/research/cs2-traffic-mechanics.md §x]` | 本仓已完成的交通机制研究（含 `Game.dll` 只读元数据/IL、CS2MCP 源码行号、补丁核对） | 2026-12-19；DLL 2026-11-11（该文记录） | 交通/信号/车道/养护/寻路引用此底稿，不重复逆向。 |
| `[doc: ...]` / `[code: ...]` | 仓库契约：`docs/capability-truth-matrix.md`、`scripts/source_contract.py`、各 `scripts/*.py`、`docs/manual/INDEX.md`、`docs/standards/TAXONOMY_REVIEW.md` | 45 只读工具 / 38 写工具；81 指标 = 36 源码直读 + 21 间接推算 + 24 盲区 | 字段名、盲区与工具代理口径来源；脚本阈值属规划院 T4 代理，**不是游戏原生常量**。 |
| `[未确认]` | 语料/工具/百科未给出可靠证据，或版本敏感尚无当前版本复核 | — | 不得在手写分册中写成游戏硬规则或精确数值。 |

**单位说明**：规划院统一 `1 格 = 8 m`、最大可生长地块 `6×6` 格（`docs/manual/INDEX.md`、`AGENTS.md`）。这是仓库规划换算；游戏区划格数本身以游戏为准，不把米制工程值反写成游戏字段。

### 0.2 版本时间线（只列影响机制/内容边界的版本）

| 版本 | 日期 | 机制/内容要点（证据） |
|---|---|---|
| 1.0 | 2023-10-24 | 基础版发售；预购含 Landmark Buildings 资产包。`[kb: downloadable-content §Introduction/Expansions/Cosmetic]` |
| 1.1.0f1 | 2024-03-25 | 编辑器（地图/资源图导入/气候/水源）、代码 mod 支持；Beach Properties 资产（2024-04-25 起免费并入基础版）。`[kb: patch-1-1-x §1.1.0f1]`、`[kb: beach-properties §Introduction]` |
| 1.1.5f1（2.0） | 2024-06-24 | **Economy 2.0**：移除政府补贴；移除虚拟房东，租金改由租客共同承担；新增建筑升级重做/子建筑可停用搬迁；新增 `Import City Services` 政策（人口规模计费）；新增地图格维护费；资源双轨定价等。`[kb: patch-1-1-x §1.1.5f1]`、`[kb-research: economy-2-0-developer-diaries §Findings]`、`[kb-research: tile-upkeep-explained §Findings]` |
| 1.2.0f1 | 2024-12-11 | 线路/站点/车辆与公共服务重做相关（Detailer's Patch #2）：Line Tool、路线、路侧树选择器、服务车辆停车等。`[kb: patch-1-2-x §1.2.0f1]` |
| 1.2.5f1 | 2025-03-18 | 十周年补丁：新增 Easy / Normal 难度；Leisure Venues / Mediterranean Heritage / Dragon Gate CCP 与音乐包。`[kb: patch-1-2-x §1.2.5f1]`、`[kb: leisure-venues §Introduction]` |
| 1.3.3f1 | 2025-06-11 | 基础版提前加入码头/滨水桥相关资产与部分修复；易模式/资源链/污染/货运修复。`[kb: patch-1-3-x §1.3.3f1]`、`[kb: bridges-and-ports §Developer diaries]` |
| 1.3.6f1 | 2025-10-29 | **Bridges & Ports 资料片**：渡轮、模块化港口、10 座可动桥+10 座固定桥、码头、渔业/海上石油、灯塔公园等；基础版增强分区工业噪声、资源配送/卡车交通、人口口径修正。`[kb: bridges-and-ports §Features/Patch notes]`、`[kb: patch-1-3-x §1.3.6f1]` |
| 1.4.2f1（Bike Patch） | 2025-11-19 | 自行车/电滑板车、自行车道/路径/停放、`Urban Cycling Initiative` 与 `Bicycle Restriction` 区政策、资源配送由工业/仓储/外联多目标配送。`[kb: patch-1-4-x §1.4.2f1]`、`[kb-research: everything-new-bike-patch-tutorial §Findings]` |
| 1.5.4f1 | 2026-02-18 | 自行车出行减少 80%；死亡按一天内分布计算（修复集中凌晨）；Easy 模式可老死。`[kb: patch-1-5-x §1.5.4f1]` |
| 1.5.6f1 | 2026-03-18 | 道路两侧可分别开关区划；移除 Advisor 改为 Encyclopedia；办公室需求首步上调；City Stations / Office Evolution CCP 发售（同日）。`[kb: patch-1-5-x §1.5.6f1]`、`[kb: downloadable-content §Content Creator Packs]` |
| 1.5.7f1 | 2026-04-29 | Historic Building（锁定不升级/不弃置）、Benchmark、UI 工具栏缩放/透明度；`Urban Cycling Initiative` 20%→50%；修复 B&P 港口不用于进口、办公/商业需求缺陷、电车/公交卡 boarding 等。`[kb: patch-1-5-x §1.5.7f1]` |
| 1.5.9f1 | 2026-05-27 | 减少不必要 U 形掉头、更早选择转向车道；修复专门化工业货车不出口、煤矿购买车；Easy 模式资源枯竭放慢。`[kb: patch-1-5-x §1.5.9f1]` |
| 1.6.0f1（Summer Solstice） | 2026-06-22 | 按出行类型（工作/上学/购物/休闲）限制寻路范围与无路兜底；U 形掉头成本再调；办公品可从外联购买；可涂地形材质；地形渲染 overhaul。`[kb: patch-1-6-x §1.6.0f1]` |
| 1.6.2f1（Autumn Breeze） | 2026-09-15 | 垃圾车优先保证目标容量、垃圾对幸福度影响加重；公司租用优先按城市急需资源；住宅需求考虑城市规模与空置；公民财务决策改用收入而非财富；新成人延迟搬出父母家。`[kb: patch-1-6-x §1.6.2f1]` |
| 1.6.4f1（Seasonal Shift） | 2026-11-10 | 为 Park Adventures 铺垫；修复过多无建筑公司、水电厂不运转；DLSS/FSR/XeSS 更新等。`[kb: patch-1-6-x §1.6.4f1]` |
| 1.7.0f1（Park Adventures） | 2026-12-02 | **Park Adventures 资料片** + 基础版休闲/公园大改：Activity Diverts、公园访客容量/Appeal、公园维护阈值（>75% 保持满效率 / <80% 派车）、道路/轨道/围栏镜像与方向选项、定向道路反向车道与 Replace Flip/Reverse、公园维护可按区指派、Attractiveness→Tourist Appeal 改名、4 新生物群系/16 新树草/9 新地表/29 道具/34 围栏（以上基础版免费）；DLC 含 Park District、门票/预算/评分/等级解锁、环境耐受、5 类休闲类型、96 新建筑、12 种动物、14 环岛、5 张新地图；补丁页称 26 条公园政策（逐条效果未公开）。`[kb: patch-1-7 §Base Game Changes/New Paid Content]`、`[kb: park-adventures §Features]` |
| 计划/未发售 | 2027 | **City Vacations**（计划 2027 Q2，资料片）；**First Response**、**Modern Suburbs**（Content Creator Packs，计划 2027 Q1）。`[kb: downloadable-content §Expansions/Content Creator Packs]`、`[kb: city-vacations §Introduction]` |

> 证据时效提醒：本清单只使用截至 2026-12-19 的本地语料与缓存；游戏实机版本可能高于语料抽取时点，引用前核对当前 build 与补丁。

### 0.3 核心发现（摘要）

1. **分类口径**：本地语料 `services §Introduction` 称游戏有“十二项服务”，但 Wiki 目录与手册按功能再拆（Water/Sewage、Healthcare/Deathcare、Post/Telecom、Fire/Rescue/Disaster Control 等）。本清单按委托口径合并为 12 类 + 灾害控制/应急，并与 15 本新分册主责对齐。
2. **CS2 是“代理/公司驱动 + 少量统计修正”的模拟**：居民、公司、游客、车辆、货物是核心代理；需求/部分税率影响为城市级修正。`[kb-research: iceflake-studios-reddit-ama §Agent simulation and performance]`
3. **1.1.5 Economy 2.0 是最大经济断点**：政府补贴移除、虚拟房东移除、租金公式化、租客共担 upkeep、建筑状况/等级/弃置由付租驱动、新增地图格维护费与进口服务费。旧版“补贴兜底/虚拟房东”不可再写为当前机制。`[kb: patch-1-1-x §1.1.5f1]`、`[kb-research: economy-2-0-developer-diaries §Findings]`
4. **版本更新多以“免费补丁改基础系统 + 付费包加资产/玩法模块”组合落地**：Bridges & Ports、Park Adventures 改变玩法机制；Supply Chains/Skyscrapers/City Stations/Office Evolution 等 CCP 主要加签名建筑/服务建筑/成长型资产/升级，不另起一套底层的生产/交通/区划系统（但会通过签名建筑全局效果影响效率/进出口/旅游等）。
5. **灾害现状**：本地语料只确认基础版自然灾害 **Forest fire / Hail storm / Tornado**（开局/读档可开关），并确认水体模拟导致的水损/“Flood alert”通知识别；**未发现独立“Flood/洪水灾害事件”或“Earthquake/地震”机制证据**。
6. **政策总量**：基础 + 补丁可核对的 city/district/building 政策共 16 条（City 6、District 9、Building 1），Park Adventures 另有 26 条公园（Park District）政策（本地语料只列名称，逐条效果未公开）。
7. **交通可控边界**：锁定 MCP 暴露节点的灯、无灯、全向停、默认四种控制模式，游戏信号仍由自动逻辑运行。可查看的路口与道路控制须分别核对资产和界面。限速由道路资产档位及实际可选政策决定，车道选择与寻路随补丁变化。`[repo: docs/research/cs2-traffic-mechanics.md §0/§5/§11]`
8. **可观测缺口是硬约束**：CS2MCP 只读 45 工具、81 指标中 **24 项为 `[当前盲区/人工盯面板]`**（v/c、排队、车道/限速、冬季峰值/光伏拆分、变电站负载、逐线日客流、企业盈亏/租金投诉、福祉因子、教育容量/在校、企业利润、资源剩余%/枯竭、休闲容量、气象/温度等）。必须用 `UNOBSERVABLE_MANUAL_CHECK` + 人工面板提示，不得以 0 伪装绿灯。`[doc: docs/capability-truth-matrix.md §0/§2.3]`
9. **Park Adventures 落地内容**（1.7.0f1，2026-12-02）：Park District、公园门票/员工/维护预算、访客星级（Appeal、Amenities、Crowdedness、Convenience、Value for Money、Maintenance）、公园 Exp/等级解锁、环境耐受（噪声/空气/地面污染）、5 类新休闲类型、26 条公园政策；同时基础版 1.7 已重做休闲与公园维护。
10. **主责重排**：旧 10 册的 01/02/04/06/08/09/10 被拆分或重划，新 11/12/13/14/15 承接原先散落的产业资源、旅游休闲、公共安全应急、航空水运、交通控制。详见 §10。

### 0.4 跨专业的机制与鉴别

| 机制链 | 诊断时要区分的原因 | 联查接口与依据 |
| --- | --- | --- |
| 道路拓扑、出行方式与目的地 | 新接线既能改善片区连通，也可能让城外过境交通改走城区。先确认本地出入口、外联方向和替代路径，再判断瓶颈是否只是移到下游。 | 01／02／03／04／15。路网、交通切片及线路在车证据各自保留。 [交通 AI](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/traffic-ai) |
| 工作、消费、入学、就医与居民位置 | 居民同时可能是劳动力、顾客与服务使用者。岗位结构错配、服务无容量、入口连通差都可能伴随低客流。用职业、分区、可达及面板容量解释，避免由地图上有建筑推出已被服务。 | 05／06／08／11／13。劳动力与栅格稳定同轮，学校/医疗数据按实际能见度。 [居民模拟](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/citizen-simulation-lifepath) |
| 资源供应、企业经营与实际运输 | 当前供需缺口只说明一种资源经济信号。缺原料、缺合适劳动力、配送入口阻塞与顾客不足可表现为不同环节受压。至少在资源、岗位和实际货运路径中找到能区别的证据，才改供应、路网或税费。 | 04／06／11／14。`production` 与瞬时载荷不互相代替；装卸与港区设施按实际资产。 [经济与生产](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/economy-production) · [桥梁与港口](https://www.paradoxinteractive.com/games/cities-skylines-ii/news/bridges-and-ports-now-available) |
| 生命线、连通性、费率与服务反馈 | 全市总能力、局部连通、进口或派车条件会分别影响实际供应。服务费变化会改变负荷和收支，处置前先确认瓶颈属于产能、联网还是使用情况，避免按全市均值推断一栋楼已接入。 | 06／07／08／09。对照生产、消费、实际满足和贸易量；设备余量与环境盲区按板块复核。 [城市服务及政策](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/city-services-districts-policies) |
| 游客吸引、路径停留、实际访客与养护 | 1.7 免费版中休闲场所可显示当前访客、容量，吸引力还受效率影响。低访客可能来自维护、路径、停留选择或观察时点；拥挤可能只在相关时段。先看容量与效率，再扩大设施。付费园区收费能力按实际授权核对。 | 02／05／06／08／12。访客数、休闲吸引力和旅游吸引力分项，MCP 盲区由场所面板补足。 [1.7 免费更新](https://www.paradoxinteractive.com/games/cities-skylines-ii/news/park-adventures-free-update) |
| 停车、慢行与服务响应 | 有步道或停车资产只说明可选设施。目的地入口断线、候车点阻塞、穿行或服务绕路可能共现。先对照接入警告、可达路径与影响对象，然后选择路侧、分区或公共交通措施。 | 01／02／03／08／13／15。核对选址图与小范围对照，保留道路控制及消防专员交接。 [交通 AI](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/traffic-ai) · [本机补丁证据](cs2-build-26983845.md) |
| 图面可视与模拟时钟 | 帧率、画质、模组显示、选择的模拟速度、实际时钟前进和自动暂停各自取证。样本如果只在暂停状态或不同速度取得，不能用它比较通行量、需求变化或施工前后性能。 | 02／07／10／15 与平台席。实际模拟状态见能力表，图面复核保留同修订地图及来源。 [接口能力表](../capability-truth-matrix.md) |

---

## 1. 12 类城市服务 + 灾害控制/应急

> 本节每类按“模拟内容 / 可观测面板与字段 / 规划可控动作 / CS2 不模拟的工程细节 / 新分册主责 / 证据”列出。MCP 字段名全部来自 `docs/capability-truth-matrix.md` 与 `scripts/source_contract.py`；脚本规则半径/阈值属于规划院 T4 代理，已在 §12 标注。

### 1.1 道路（Roads）— 主责：01、15（联动 03/04/09）

- **模拟内容**：道路提供可建设区划格、步行/车行网络与预制的水电管线通道；路况随车辆通行衰减→车速降低、事故概率提高；Road Maintenance Depot 派维护车修路、除雪、清事故残骸/车辆残骸；道路等级/车道/单行/不对称/限速由道路资产决定；有专门停车道路与停车巷；路口可设灯/停牌/禁转标志；事故、天气、灾害影响道路。`[kb: services §List of services/Roads; roads §Road services/Road maintenance depot; enc: roadmaintenancedepot, roadservices, roadsidedecorations; repo: cs2-traffic-mechanics.md §3/§4/§6]`
- **可观测**：Roads InfoView（路况 Bad/Red–Good/Green、维护车、停车可用性/停车收入 ₡/月）；Traffic InfoView（全城流量%与分时图）；MCP `cs2_traffic`（cityTrafficFlowPercent、cityTrafficVolume、worstRoads、congestedRoads{before50/before25}、bottlenecks{count,lanes,items}）、`cs2_vehicles`（driving/stopped、byType、queueHeads、deadlocks）、`cs2_road_graph`（road prefab/start/end/length/flowPercent/volume、junction trafficLights/roundabout/outsideConnection）、`cs2_list_roads`；脚本 `audit_road_hierarchy.py`（拓扑/割边割点/过境捷径/开口/短路段）、`run_audit.py`。**盲区**：`traffic_v_c_queue_lanes_speed`（无 v/c、排队米数、车道数、限速字段；曲线仅端点 `ENDPOINTS_ONLY`）。`[doc: docs/capability-truth-matrix.md §1–2]`
- **规划可控动作**：选道路资产/升级（更换、添加/移除车道、人行道、停车、带隔音屏障/树/中央绿化、公交/电车轨道等）；建/拆/改线、桥隧高架、单行方向（1.7 反向车道/Replace Flip）；锁定 CS2MCP 路口控制 `lights/nolights/stop/default`；道路附件（禁左/禁直/禁右、Stop Sign、斑马线、宽人行道、隔音屏障等）；建维护库/服务预算；停车费/区政策；禁行政策。`[kb: roads §Road construction and tools/Road services][kb: patch-1-7 §Base Game Changes > Gameplay][repo: cs2-traffic-mechanics.md §2–4][code: scripts/source_contract.py WRITE_TOOLS]`
- **不模拟的工程细节**：路面结构层/沥青配比/压实度/路基承载力、桥梁结构计算/荷载等级/净空、隧道通风消防工程、道路排水设计、施工工期与资本化、HCM 服务水平/通行能力公式、信号配时秒数/相位方案、路段任意限速值、现实交通影响评价审批程序。
- **主责**：01（路网骨架/等级/几何/Z 轴/曲线保真/桥隧）；15（路口与信号、车道/单行/限速政策、事故与养护、寻路行为）；03（路内停车/自行车/步行）；04（货运走廊与重卡禁行联动）；09（道路噪声/污染退界）。

### 1.2 电力（Electricity）— 主责：07（联动 06/09/11）

- **模拟内容**：发电厂（煤、气、风电、光伏、水电、地热、核电）与电网；低/高压电缆、变压器站、电池储能；线路超容量形成瓶颈→下游缺电；买/卖电通过地图边缘高压线连接；风电/光伏受天气与选址影响（多云光伏 −25%；温度影响全城用电，最低在 18–22°C，极值升至 200%——Wiki 1.0 口径）；缺电使公司效率大降、居民不满并搬走；电厂不同污染/噪声/燃料/冷却水需求（核电需大量冷却水、噪声）；地热需地下水矿床；政府可调电价/服务预算。`[kb: services §List of services/Electricity; climate §Weather; enc: electricitysources, electricitynetwork, electricitybottleneck, coalpower, windpower, otherpowersources; service-buildings §Service buildings]`
- **可观测**：Electricity InfoView（可用量 MW 供需、贸易 MW、电池 kWh、瓶颈；风/地下水/地表水流叠加）；MCP `cs2_city_services.electricity{production,consumption,fulfilledConsumption,batteryCharge,batteryCapacity,import,export}`、`cs2_budget`、`cs2_get_fees`；脚本 `audit_city_systems.py`（power_reserve_ratio 等间接推算，冬季 uplift/备用电量阈值为 T4 代理）、`city_growth_check.py`。**盲区**：`winter_peak_solar_split`、`substation_loads_hv_ring_40mw`（无冬季峰值、光伏拆分、变电站负载/高压环网；40 MW 属工具代理口径）。`[doc: docs/capability-truth-matrix.md §2.2–2.3]`
- **规划可控动作**：建电厂/变压器/电池/高压线；接外联高压线买卖电；服务预算 50–150%；电价（`cs2_set_fee`）；区政策 `Energy Consumption Awareness`（节电 5%）；选址避风向/居住/水源；升级电厂/储能。`[kb: services §Budget/Service fees][kb: policies §District policies]`
- **不模拟的工程细节**：实际电压等级/频率/潮流/无功/短路电流、导线截面与阻抗、变压器 MVA 容量、继电保护与 N-1 潮流校验、发电机组热耗/燃料碳核算、LCOE、停电调度/黑启动。游戏没有逐变电站负载、机组级出力曲线、光伏/风电逐时曲线字段。

### 1.3 给排水（Water & Sewage）— 主责：07（联动 09/11/08）

- **模拟内容**：地表水取水（Water Pumping Station 位于岸线、受水体污染影响、依赖水流方向）；地下水取水（Groundwater Pumping Station 依赖地下水矿床，可超采暂时抽干、停/减抽后回补，接触地面污染即污染并使自来水变脏；污染去除后按回补速率自净）；Water Tower 可从外部输入淡水；水/污水管随道路预建或独立铺；Sewage Outlet 需有流动的水体、排污水污染水体；Wastewater Treatment Plant 净化回补淡水网并把污染物转为固体垃圾运往垃圾设施；水污染随水流扩散稀释；缺水/污水倒灌/脏水降低健康与福祉、公司效率；水费影响消费/效率/幸福度；水与污水网络可外联进出口（经济页列水进/出口与污水出口）。`[kb: services §List of services/Water/Sewage; natural-resources §Groundwater; pollution §Water pollution; enc: watersources, waterpollution, sewage, waterpumpingstation, groundwaterpumpingstation, watertower, sewageoutlet; economy §Service Trade]`
- **可观测**：Water & Sewage InfoView（可用量 m³/月、水贸易、污水处理/外排；管线清水蓝/污水棕；地下水矿床/污染/地表水流/水污染）；MCP `cs2_city_services.water{freshCapacity,freshConsumption,sewageCapacity,sewageConsumption,freshImport,freshExport,sewageExport}`；`cs2_gridmap` 图层 `groundWater`、`groundWaterPollution`；`cs2_terrain` waterDepths；脚本 `audit_city_systems.py`、`city_growth_check.py`（water_sewage_load 等）。**盲区**：`water_intake_sewage_flow`（无取水口/排污口上下游与流向字段，只能人工看面板/水流箭头）。`[doc: docs/capability-truth-matrix.md §2.3]`
- **规划可控动作**：建/升级取水、抽地下水、水塔、污水厂、排污口、管线；服务预算；水费/污水费；选址（取水口位于污染源上游、排污口下游）；外联管网；`Import City Services` 政策不负责水/污水（基础公用事业通过管网接口贸易）。
- **不模拟的工程细节**：管径/埋深/管材/粗糙系数、水力坡降与水压、泵站扬程/流量曲线、水处理工艺与出水化学指标（浊度/COD/氨氮等）、水库调蓄曲线、漏损率、雨污分流工程、CSO 溢流工程与水质模型。

### 1.4 医疗与殡葬（Healthcare & Deathcare）— 主责：08（联动 13/09/06）

- **模拟内容**：诊所/医院提供治疗、救护车转运（重伤病）、周边被动健康增益；医院/诊所容量、救护车数量、升级；市民可生病（概率受健康影响）、事故/火灾/坍塌/灾害受伤；低健康→更易病/死；死亡原因含年老、健康过低、事故、建筑坍塌/灾害；殡仪馆/公墓（Cemetery 提供周边福祉并像公园可逛）、火葬场；灵车收运；服务容量（患者/救护车/墓地/火葬处理量）；缺设施时可由外联派救护车/灵车（慢，不提供被动覆盖）；医疗费按住院人次计。`[kb: services §List of services/Healthcare/Deathcare; enc: medicalclinicsandhospitals, deathcare, healthcare; kb-research: city-services-developer-diary §Findings; economy §Service Fees]`
- **可观测**：Healthcare & Deathcare InfoView（医疗可用量：病人/容量、火葬可用量、公墓占用/容量、平均健康、患者数）；MCP `cs2_city_overview.averageHealth`、`cs2_list_buildings`（按 prefab 关键词分类）、`cs2_inspect`（部分子建筑/租客摘要）、`cs2_city_overview`；脚本 `check_service_coverage.py`（医疗设施几何覆盖代理，规则半径属 T4）、`audit_city_systems.py`。**盲区**：`education_capacity_enrollment`（同类容量口径）、`wellbeing_factor_breakdown`、`service_actual_coverage_capacity`；无逐医院床位占用/候诊/疾病分类字段。
- **规划可控动作**：建/升级医疗与殡葬建筑；服务预算；医疗费；医疗大学/研究设施升级（如 Medical University：−25% Recovery Failures、+10 Hospital Efficiency，城市级）；`Import City Services` 政策；选址路网可达；污染/灾害源头控制。
- **不模拟的工程细节**：医院科室设置/设备配置/床位周转率、疾病分类与流行病学模型、临床指南/治愈率统计、急救响应分钟数、墓园工程/殡葬冷藏规范；游戏只有抽象“健康/生病/受伤/死亡/容量”。

### 1.5 垃圾管理（Garbage Management）— 主责：07（联动 09/11/08）

- **模拟内容**：所有建筑按建筑/区划类型、等级、规模与居民教育水平产生垃圾（高等级/高教育更少）；Landfill 收运、储存并缓慢处理（堆满后可启动清空流程）；Incineration Plant 焚烧并发电但有空气污染；Recycling Center 分拣可用资源供制造业；垃圾设施自身产生地面/空气污染；垃圾长期堆积造成污染、降低健康与福祉（1.6.2 加强幸福度影响）；垃圾车收集（1.6.2 起优先保障目标容量并跳过小堆）；垃圾服务费；1.7 Park Adventures 公园政策名单含 `Garbage Ban`（逐条效果未公开，见 §3.3）。`[kb: services §List of services/Garbage management][enc: garbagemanagement, landfill, advancedgarbagemanagement][kb: patch-1-6-x §1.6.2f1][kb: patch-1-7 §New Paid Content]`
- **可观测**：Garbage Management InfoView（处理状态垃圾/处理量、填埋占用/容量、垃圾车、建筑垃圾累积色阶）；MCP `cs2_city_services.garbage.accumulationRate`；`cs2_production`（回收资源进入生产）；`cs2_list_buildings`/`cs2_inspect`；脚本 `audit_city_systems.py`（garbage_accumulation_rate 直读；处理积压需人工）、`forecast_trends.py`（garbage_load_pct 工具阈值）。**盲区**：`garbage_processing_backlog`。`[doc: docs/capability-truth-matrix.md §2.3]`
- **规划可控动作**：建/升级填埋场、焚烧厂、回收中心（含危险废物收集点、回收单元等升级）；服务预算；垃圾费；`Advanced Pollution Management`（工业减污染但垃圾增加）；区政策 `Recycling`（减少资源消耗但减少空闲时间）；`Import City Services`（外联垃圾车）；选址隔离/下风向。`[kb: policies §City/District policies; services §Service trade]`
- **不模拟的工程细节**：垃圾组分/热值/含水率、焚烧烟气二噁英/重金属/飞灰监测、填埋防渗层/渗滤液处理、恶臭评价、收运车辆路径优化算法、垃圾分类法规与资源化率指标。

### 1.6 教育与科研（Education & Research）— 主责：08（联动 11/05/03）

- **模拟内容**：学段链：Elementary（仅儿童，Uneducated→Poorly Educated）→ High School（青少年，→Educated）→ College（青少年/成人，→Well Educated）→ University（仅成人，→Highly Educated）；共 5 级教育；学校容量/覆盖/毕业概率受图书馆/升级等影响；市民在“继续读书 vs 工作”间按现收入与未来预期收入+兴趣偏好选择；教育水平影响可任职位、工资、效率、水/电消耗与垃圾产生；小学为附近家庭提供福祉加成；研究设施（如 Health Research Institute/Medical University Research Facilities、Technical University/Medical University 等）需高教育劳动力，帮助毕业与利用资源，并提供城市级效率/医疗修正；缺本地学院/大学时市民可去外联就读（也可能搬走）。`[kb: services §List of services/Education; citizens §Education/Employment; enc: education, educationlevels, educationpaths, research; service-buildings §Service buildings]`
- **可观测**：Education InfoView（各学段总容量、人口教育水平比例、教育覆盖、居民教育色阶）；MCP `cs2_labor.ageStructure`、`cs2_labor.jobs.totalByEducation/freeByEducation`、`cs2_list_buildings`（学校设施分类）、`cs2_city_overview`；脚本 `audit_city_systems.py`（教育漏斗代理，`/education` 非常规只读字段）、`check_service_coverage.py`（学校/大学几何覆盖，T4 半径）、`city_growth_check.py`。**盲区**：`education_capacity_enrollment`（无学段容量/在校生直读）。`[doc: docs/capability-truth-matrix.md §2.3]`
- **规划可控动作**：建/升级学校（含技术大学/医科大学等）；服务预算；各学段学费（默认小学 ₡50、高中 ₡100、学院/大学 ₡200/月/人——Wiki 1.0 口径，版本敏感）；`Pre-Release Programs` 政策（囚犯教育）；`Import City Services`/外联就学；路网/公交可达；土地分区。
- **不模拟的工程细节**：课程与教学质量评估、生师比标准、考试成绩/排名、科研产出/专利/论文指标、校园建筑规范；游戏只有抽象教育等级、容量、毕业概率与少量城市级效率修正。

### 1.7 消防与救援（Fire & Rescue）— 主责：13（联动 09/15/01）

- **模拟内容**：建筑火灾风险与蔓延（邻近建筑着火）；消防站/消防局降低周边火灾风险、派消防车灭火、连续扑救多起火；响应过慢→建筑烧毁；火场/坍塌/事故中市民可能受伤或死亡（1.1.5 调整过火建筑死亡率：中高密过火 1%、摧毁 50%，为历史平衡值）；消防直升机可从空中灭林火与建筑火灾（Firefighting Helicopter Depot 5 架）；Firewatch Tower 降低林火概率、缩短林火响应时间、无需道路但需电；油井火灾风险更高；事故时警察/消防/医疗按需到场；外联消防车靠 `Import City Services` 但慢且无被动覆盖；服务预算/费用。`[kb: services §List of services/Fire rescue; enc: fireandrescue, fireengines, firesafety, forestfires, trafficaccidents; service-buildings §Service buildings; patch-1-1-x §1.1.5f1]`
- **可观测**：Fire & Rescue InfoView（平均火灾风险、消防覆盖、Firewatch 范围、消防车、建筑/树木风险色阶）；MCP `cs2_notifications`（火警/灾害通知）、`cs2_list_buildings`（消防设施分类）、`cs2_statistics`（无火灾专用指标列表）；脚本 `check_service_coverage.py`（消防设施几何覆盖代理 1500 m 为 T4 规则）、`audit_city_systems.py`。**盲区**：`service_actual_coverage_capacity`、`pollution_source_inventory`；无逐建筑火灾概率/响应时间字段。
- **规划可控动作**：建/升级消防站、Firewatch Tower、直升机库；服务预算；路网可达（应急车辆）；`Import City Services`；政策/源头减少火灾风险（建筑维护、禁乱建、油井隔离）；灾害控制/避难设施走 §1.13。
- **不模拟的工程细节**：消防水压/流量/消火栓间距、耐火等级/防火分区/喷淋烟感、消防车道净宽净高、火灾动力学模拟、响应分钟数与消防站辖区 km² 核定（只可作规划 T4 代理）。

### 1.8 警察与行政（Police & Administration）— 主责：13（联动 08/06/05）

- **模拟内容**：警察局/总部巡逻（沿路降低犯罪概率，减少周边犯罪累积，可按分区指派）；犯罪者由低福祉/失业等触发；按建筑犯罪概率选目标→前往→作案（耗时）→警报→巡逻车若在离开前到达则逮捕，否则逃脱；被捕者进拘留（警察局/总部容量），部分判入狱（本地监狱或外联，容量），服刑后犯罪状态重置；监狱也生产制造业可用资源（Wiki 1.0 口径，当前版本未单独复核）；行政建筑：Welfare Office 在幸福度低于一半时提升福祉；City Hall 降低服务建筑维护/进口服务价并解锁 City Promotion（另有升级 City Planning Office 降低建楼升级成本、City Court −50% Crime Response Time）；Central Bank 降低贷款利息、压低进口成本/提高出口利润（不同页面对具体效果有冲突，见 §12）；政策 `Pre-Release Programs`、`Gated Community`、`City Promotion` 等。`[kb: services §List of services/Police/Administration; enc: policestations, crime, administration; citizens §Criminals; service-buildings §Service buildings; patch-1-4-x §1.4.2f1]`
- **可观测**：Police InfoView（平均犯罪概率、拘留/监狱可用量、罪犯数、每月犯罪数、犯罪成功率）；Administration InfoView（Welfare 覆盖、居民福祉）；MCP `cs2_statistics`（CrimeRate 时序）、`cs2_policies`、`cs2_list_districts`/`cs2_district_policies`/`cs2_district_detail`（activePolicies）；脚本 `audit_city_systems.py`（`statistics_crime_rate` 直读；犯罪/福祉因果仅代理）。**盲区**：`wellbeing_factor_breakdown`、`service_actual_coverage_capacity`；无逐警车响应时间/破案率字段。
- **规划可控动作**：建/升级警察局、总部、监狱；行政建筑（Welfare Office/City Hall/Central Bank/法院升级）；服务预算；区政策（Gated Community 等）；通过教育/就业/休闲/环境改善低福祉根因；治安服务外联（慢且无被动覆盖）。
- **不模拟的工程细节**：刑侦技术/法医、司法程序与刑期裁定规则、监狱建筑标准/床位规范、犯罪率统计口径（每十万人）、警务人员编制标准、社区警务/CPTED 定量评估模型。

### 1.9 交通（Transportation）— 主责：02、04、14、15（联动 01/03/05）

- **模拟内容**：公共交通为公交、出租、有轨电车、地铁、客运火车、轮渡（B&P）、客船、客运飞机；各有车库/场站容量、线路/站点、票价、运营时段、车辆数、车型、使用率与在车乘客；货运为道路配送货车 + 货运火车/货机/货船 + 油轮（B&P 海上油业物流）；港口/机场/外联决定进出口；公交换乘、自行车/步行/驾车/出租车与四维寻路（Time/Comfort/Money/Behavior）共同决定方式选择。**详见 §6。** `[kb: transportation][kb: services §List of services/Transportation][kb-research: everything-new-bike-patch-tutorial]`
- **可观测**：Transportation InfoView（各方式线路数、游客/市民客运量、货运路线数与吨/月）；Line 面板（长度、站点数、当前乘客、使用率%、票价、车辆数、运营时段）；MCP `cs2_list_transit_stops`、`cs2_list_transit_lines`（type、isCargo、stops、vehicles、passengersOnBoard、usage、lengthMeters、schedule）、`cs2_line_policies`、`cs2_line_vehicles`、`cs2_traffic`/`cs2_vehicles`；脚本 `audit_multimodal_transit.py`（线路负载/喂给缺口等）。**盲区**：`transit_daily_riders_capacity`（usage 为瞬时在车/容量，无逐线日客流历史）、`freight_flow_paths`。`[doc: docs/capability-truth-matrix.md §1/§2.3]`
- **规划可控动作**：建车库/场站/站点/线路；调票价、车辆数、运营时段、车型；服务预算；路权/专用道/公交/电车轨道升级；政策（重型车禁行、燃烧引擎禁行、限速/停车费）；货运线路与仓储港口；外联线路。`[code: scripts/source_contract.py WRITE_TOOLS][kb: transportation §Transportation Info View]`
- **不模拟的工程细节**：时刻表/运行图/首末班精确到分钟、信号优先、列车编组与牵引计算、载客定员工程值、票制结构（换乘优惠/月票）、多式联运票务清分、真实运营成本模型；游戏以线路参数+低速模拟运行。

### 1.10 公园与休闲（Parks & Recreation）— 主责：08、12（联动 05/03/10）

- **模拟内容**：公园、广场、体育场馆、游乐场、 Tourist Attractions、部分地标/签名建筑提供休闲、福祉、吸引力；居民按休闲收益与寻路成本选目的地；天气/季节影响室内外选择；公园维护（Park Maintenance Depot/车辆）维持效率；1.7 基础版大改：公民规律休闲、休闲类型为偏好而非硬需求、访客容量/Appeal、避开拥挤、提前离开、对满意度与“距上次休闲时长”双因素；公园维护效率在 >75% 保持满效率、<80% 派维护车；公园累计更少犯罪；Park District/门票/经营属 Park Adventures（见 §5）。`[kb: services §List of services/Parks & recreation; citizens §Happiness/Leisure; kb: patch-1-7 §Base Game Changes/New Paid Content; kb: park-adventures §Features]`
- **可观测**：Parks & Recreation/Leisure InfoView（公园覆盖、Leisure Appeal、Commercial Leisure）；Tourism InfoView；MCP 无休闲容量/访客直读字段（`cs2_list_buildings` 仅分类）；脚本 `check_service_coverage.py`（公园半径 T4）、`audit_city_systems.py`（休闲使用率只能人工/代理）。**盲区**：`leisure_venue_capacity_visitors`。`[doc: docs/capability-truth-matrix.md §2.3]`
- **规划可控动作**：建/升级公园、广场、体育场馆、景点；维护库/预算；服务预算；Park District（1.7 DLC）；政策（公园政策、城市/区政策）；选址与步行/公交接驳。
- **不模拟的工程细节**：绿化率/绿量/碳汇、公园设计规范、景区最大承载量核定公式、游憩设施工程标准、无障碍设计细部；游戏只有覆盖、Appeal、容量、维护效率与满意度。

### 1.11 邮政（Post）— 主责：07

- **模拟内容**：居民/公司/城市服务寄收邮件；Post Office 收发本地/城市外邮件（车/卡车从邮箱收取，居民也可到局投递）；Post Sorting Facility 分拣本地与长途邮件（无分拣设施时所有寄出邮件按长途送往外部，只有外部邮件能在城内配送）；邮件车队/容量、分拣速度、邮箱容量、存储；有良好邮政→居民福祉与公司/服务效率提升；缺邮政→福祉/效率下降；外联邮件。`[kb: services §List of services/Communications/Post][enc: postalservices, postoffice][kb: service-buildings §Service buildings (Post)]`
- **可观测**：Post InfoView（邮件服务可用量、覆盖、建筑邮件累积）；MCP 无邮件字段（`cs2_city_services` 仅电水垃圾）；脚本无邮件专项；盲区面板人工查看（`service_actual_coverage_capacity`）。
- **规划可控动作**：建/升级邮局、分拣中心（车库/装卸月台/自动分拣/存储升级）；服务预算；路网可达；外联。
- **不模拟的工程细节**：邮政编码/地址数据库、分拣自动化工艺参数、投递时效小时/天、邮资定价、最后一公里路径优化、邮政普遍服务义务指标。

### 1.12 电信（Telecommunications）— 主责：07

- **模拟内容**：基础广播/电视/互联网自动可用；高级电信服务（Radio Mast、Server Farm、Telecom Tower、Satellite Uplink 及其升级）提供覆盖范围+网络带宽容量；居民/员工/学生按人消耗带宽，信号强度随距离衰减；电信改善福祉/休闲（娱乐）、提高商业销售、降低工业原料成本/提高利润；Radio Mast 在紧急时广播警报加速反应；Satellite Uplink：全城 +50 Leisure Entertainment、+20% 网络容量、+10% 旅游吸引力（Wiki 1.6 表）；建筑有维护费/耗电/耗水/垃圾/岗位。`[kb: services §List of services/Communications/Telecommunications; service-buildings §Service buildings (Telecom); enc: telecommunications]`
- **可观测**：Telecom InfoView（设施、建筑网络质量、地形覆盖）；MCP 无电信字段（盲区，需人工看面板）；脚本无专项。
- **规划可控动作**：建/升级电信设施（Radio Mast、Server Farm、Telecom Tower + Satellite Uplink 等）；服务预算；覆盖与容量选址；紧急广播（被动效果）。
- **不模拟的工程细节**：移动通信制式（4G/5G）、频段/频谱许可、基站铁塔结构、电磁辐射（EMF）评估、光纤骨干拓扑、QoS/SLA、真实 Gbps 工程容量测算。

### 1.13 灾害控制 / 应急（Disaster Control & Emergency）— 主责：09、13（联动 15/07/01/14）

- **模拟内容**：基础版自然灾害 **林火（Forest fire）、冰雹（Hail storm）、龙卷风（Tornado）** 可在新游戏/读档时开关；灾害造成交通中断/事故、建筑与市民损伤/死亡、设施损毁、火灾蔓延；市民前往 Emergency Shelter（灾害中不可摧毁）或满员时沿灾害反方向逃离；大型避难所具有容量与疏散巴士（按人口密度/优先学校+诊所+医院路径）；Early Disaster Warning System 提前探测并通知，提前准备的建筑受损更小；Fire & Rescue 搜救坍塌被埋者/扑救火灾；Event Journal 记录事件；`Disaster Control` 服务建筑负责探测与安置；1.7 加入 4 种生物群系与新地图（Park Adventures 附带）和 4 种新树草等为美术/地图内容，不改变灾害类型清单。`[kb: climate §Natural disasters; enc: extremeweather, disastercontrol, forestfires, drawbridges, eventjournal; service-buildings §Service buildings (Early Disaster Warning/Emergency Shelter); kb: patch-1-7 §Base Game Changes]`
- **可观测**：Disaster Control InfoView（避难所可用量/覆盖、疏散巴士、损毁建筑、避难人数、建筑损伤白-红）；Event Journal；MCP `cs2_notifications`（countsByType/notifications 含灾害/火灾/水损通知）；无直接天气/避难容量字段（见盲区 `downwind_weather_temperature`）。
- **规划可控动作**：开局/读档切换灾害开关；预先建小型/大型紧急避难所、EDWS、消防站/瞭望塔/直升机库、医院/警局；预留应急通道与多路径；疏散巴士由大型避难所自动部署；`Import City Services`（消防/医疗/警察/垃圾外联）；服务预算；区划避让高风险（林区、工业、油井、水边）。
- **不模拟的工程细节**：地震烈度/抗震设计、防洪堤/水库调度与洪水演进、龙卷风 EF 等级风工程、林火可燃物模型与火行为模拟、避难所建筑规范、人员疏散秒级仿真、灾害保险与灾后重建融资。
- **关于“洪水/地震”的证据边界**：本地语料无“洪水灾害事件”或“地震灾害”条目；只有水体模拟的 **Water damage / Flood alert 通知**（建筑被水淹受损）与“floodwater pools in valleys”的新手提示（`notifications §7`、`beginner-s-guide §18`）。`docs/manual/13-public-safety-and-emergency.md` 表格把“洪水/龙卷风/林火/冰雹等”并列，其中“洪水”作为灾害事件**未被本地语料证实**，见 §12 待修正项。

---

## 2. 财政、经济与供应链

### 2.1 预算（Budget）、CAPEX/OPEX 与统计

- **收入/支出面板**：Budget 页展示月收入、支出、月结余与分项；点击项目显示右侧拆分与占比条；月结余为当前收支推算；`cs2_budget` 返回 `totalIncome,totalExpenses,totalTaxIncome,balance,moneyDelta,income{},expenses{}`；`cs2_city_overview` 给 `money`；`cs2_tiles_info` 给 `ownedTiles, upkeepEnabled, upkeepCostMultiplier`，`cs2_list_map_tiles` 给 `permitsRemaining, money, tiles[]`。`[kb: economy §Introduction][enc: budget][doc: docs/capability-truth-matrix.md §1]`
- **CAPEX/OPEX 对应**：建筑/道路/升级一次性 `Cost`（建造/购买）与每月 `Upkeep`（维护）；服务预算按 50%–150% 调整（Wiki 1.0：50%→25% 效率，150%→125% 效率；影响车辆数/容量与部分覆盖范围）；道路维护库/公园维护库/垃圾/消防等车辆与薪资含在建筑维护与预算中；地图格购买价与月度维护费；贷款月还款。`[kb: services §Budget; service-buildings; kb-research: economy-2-0-developer-diaries §Findings; kb-research: tile-upkeep-explained §Findings]`
- **版本断点**：1.1.5 前政府补贴随收支自动变化，1.1.5（Economy 2.0）**移除政府补贴**（城市起步更难）；城市服务维护费上调；1.1.5 还提高道路建设与维护费、地图格维护费、降低拆路退款。`[kb: patch-1-1-x §1.1.5f1]`、`[kb-research: economy-2-0-developer-diaries §Findings]`

### 2.2 税费、服务费、补贴、票价

| 工具 | 游戏内机制 | 可调范围/默认（标注版本敏感） | 证据 |
|---|---|---|---|
| 土地/区划税 | Residential 按居民**月工资**征；Commercial/Industrial/Office 按公司**月利润**征；可按 Zone 大类设总税率，并展开按教育水平/产品类型细调；低税帮助建筑更快升级；负税率=城市补贴 | 每项 **−10% 至 30%**；Taxation 在里程碑解锁（economy 页面：解锁于 2） | `[kb: economy §Taxation]`、`[enc: taxation]` |
| 服务费 | 可收费：道路（停车）、电力、给水、医疗、垃圾、教育、交通票价；MCP `cs2_get_fees` 返回每资源 `fee, estimatedMonthlyIncome, sliderRange{min,max,defaultValue}` | Wiki 1.0 快照：电 0.2、水 0.3、医疗 ₡100/月/住院者、垃圾 1.0、基础教育 ₡50/高中 100/学院大学 200 每月每人；停车费 `economy §Service Fees` 写可调 ₡0–50，`policies` 页写道路停车费/停车场费滑块 ₡1–50（两页范围略异，以当前面板为准）；交通票价逐线设置 | `[kb: economy §Service Fees]`、`[kb: services §Service fees]`、`[kb: policies §District/Building policies]`、`[doc: docs/capability-truth-matrix.md §1]` |
| 服务费弹性 | Wiki 1.0：电/水费每低于 100% 1% → 消耗 +0.2%、公司效率 +0.2%、幸福度 +0.05；每高于 100% 1% → 消耗 −0.4%、效率 −0.4%、幸福度 −0.1（**版本/平衡敏感，仅作机制说明，不得作硬阈值**） | — | `[kb: services §Service fees]` |
| 政策相关收费 | `Roadside Parking Fee`（区，停车费 ₡1–50）、`Parking Fee`（建筑/停车场 ₡1–50）、`Taxi Minimum Fare`（起步最低收费，按实际里程加价） | 需相应里程碑解；详见 §3.2 | `[kb: policies]`、`[kb: services §Service fees]` |
| 政府补贴 | 1.0：收入越高政府补贴越低直至停止；**1.1.5 起移除**；负税率仍可作定向补贴 | — | `[kb: economy §Introduction]`、`[kb: patch-1-1-x §1.1.5f1]` |

### 2.3 贷款与财政类行政建筑

- **贷款**：按里程碑授予借款上限（Wiki 列 ₡100,000–₡26,100,000，旧快照）；可部分/全部提前还款；月还款增加月度支出；Wiki 文字为“每月增加借款额 2.3%–20%”（版本敏感）；unlimited money 下贷款页不显示；MCP `cs2_get_loan` 返回 `currentLoan{amount,dailyInterestRate,dailyPayment}, creditworthiness`。`[kb: economy §Loans][enc: loans][doc: docs/capability-truth-matrix.md §1]`
- **City Hall / Central Bank**：`services §List of services/Administration` 称 City Hall 降低贷款利率与进口成本、减犯罪/建筑升级成本等；`economy §Loans` 称 City Hall 降利率 1%、Central Bank 降 2%；`service-buildings` 表则载 City Hall 降低服务建筑维护/进口服务价并解锁 City Promotion；Central Bank 标“−50% Loan Interest（city-wide）”并称降低进口成本、提升出口利润。**不同页冲突，见 §12，不得写入精确百分比为当前定论。**`[kb: services §List of services/Administration][kb: economy §Loans][kb: service-buildings §Service buildings]`

### 2.4 地价、租金、建筑等级与需求

- **地价（Land Value）**：沿道路扩散到邻近建筑并缓慢变化；居民/公司愿意付更高租金才推高地价；影响因素包括服务（只有居民/公司觉得有用才加成）、购物/学校/工作可达、无污染、需求高低；高需求可抬升租金/地价；高税率可抑需求；服务建筑附近提升地价（1.1.0 起医疗/教育/警察/电信覆盖影响地价）。`[kb: zoning §Land value][enc: landvalue][kb: patch-1-1-x §1.1.0f1]`
- **租金与建筑等级（Economy 2.0）**：移除虚拟房东；租客均摊建筑 upkeep；`Rent = (LandValue + (ZoneType × BuildingLevel)) × LotSize × SpaceMultiplier`（开发者日志 2024-06）；付足 upkeep→建筑状况/等级上升；付不起→状况下降、最终弃置/坍塌；高租金通知基于收入而非当前现金；被弃建筑可被无家可归者占用并最终坍塌。等级 1–5：升级提高容量/效率，同时提高维护/租金；高等级住宅每户水/电消耗降低，商业/制造/办公每单位水/电/垃圾/污染降低，商业/工业/办公产出更高。`[kb-research: economy-2-0-developer-diaries §Findings][kb: patch-1-1-x §1.1.5f1][kb: zoning §Building level/Land value][enc: buildinglevels]`
- **需求（RCIO + Storage）**：住宅按密度（低/中/高）给需求；商业/工业/办公/仓储；需求由家庭组成、财富、就业、消费者、公司、空置、税收、服务/学校容量、无家可归等综合决定；MCP `cs2_demand` 返回 `residential{householdDemand, buildingDemand{low,medium,high}, factors}`, `commercial`, `industrial`, `office`, `storage`。1.6.2 修正住宅需求对城市规模的敏感；1.6.0 商业需求下调；1.5.7/1.6.x 修正办公室需求缺陷（详见 §0.2）。`[kb: zoning §Demand][doc: docs/capability-truth-matrix.md §1][kb: patch-1-6-x §1.6.2f1][kb: patch-1-5-x §1.5.7f1]`

### 2.5 公司经济、生产、就业与国际贸易

- **公司**：Commercial/Industrial/Office 建筑由具名/品牌公司入驻（公司有 logo、颜色、资源专长）；公司购买投入、付工资/租金/税、销售产出；本地销售利润高于出口（出口距离越远利润越低；市场会过饱和）；公司数量/行业会随需求调整；效率默认 100%，因素含员工幸福、员工数量、城市生产专门化、城市级签名建筑加成、电价、水费、邮递、教育匹配、生病/受伤缺勤等；公司利润可在 Company Profitability InfoView 看平均利润，但 MCP 无逐企业盈利/租金/投诉字段（盲区）。`[kb: economy §Production/Companies/Efficiency; kb: zoning §Zone Types and Densities; citizens §Employment; enc: companyprofitability; doc: docs/capability-truth-matrix.md §2.3]`
- **工资与补贴（1.3.3f1 快照，版本敏感）**：工资仅由教育等级决定：Highly Educated ₡2700/月、Well Educated ₡2400、Educated ₡2100、Poorly Educated ₡1800、Uneducated ₡1500；税对超过 `Residential Minimum Earnings` ₡1400/月 的收入计；外联通勤工不在本市缴税、不入住、不列入人口/工作地信息；通勤工资乘数 1.1；家庭补贴儿童 ₡400/月、老人养老金 ₡1200、失业救济 ₡800 最多 10 天（游戏外部转移，不扣公司/家庭/市政账）。`[kb: citizens §Employment/Wages/Conditions]`
- **生产链（基础版）**：
  - 原料（专门化工业/进口）：Wood（林业）、Grain（谷物农场）、Livestock（畜牧）、Vegetables（蔬菜）、Cotton（纺织纤维）、Crude Oil（石油钻井）、Metal Ore（矿石）、Coal（煤矿）、Rock（石矿）。
  - 加工品（工业区）：Timber、Paper、Furniture、Beverages、Convenience Food、Food、Meals、Textiles、Chemicals、Petrochemicals、Plastics、Pharmaceuticals、Electronics、Vehicles、Steel、Metals、Machinery、Concrete、Minerals 等；可继续用于建筑升级/城市服务/消费者/出口或被商业/办公转化为 immaterial goods（Software/Financial/Media/Telecom/Lodging/Entertainment/Recreation/Meals 等）。`[kb: economy §Production (Materials/Material goods/Immaterial goods)]`
- **进口/出口**：任何资源短缺自动进口、盈余自动出口；本地生产/销售更有利；公司小库存需仓库缓冲；货物流向影响卡车流；`cs2_production` 返回每个 `resource, unit, tradable, production, consumption, balance, status, households, companies, breakdown, panelFinalConsumers, importExport, stored, maxProduction`；`topDeficits/topSurpluses`。进口依赖精确占比无字段（盲区）。`[kb: economy §Production][kb: zoning §Demand][doc: docs/capability-truth-matrix.md §1/§2.3]`
- **外部连接与贸易线路**：道路/铁路/海运/航空/水电管线外联；货运火车/货船/货机降低卡车流；1.3.6 调整资源链与公司盈利、仓库车辆 3→10、建筑升级资源配送改由工业公司/仓库/外联多目标配送（1.4.2 进一步降低需求高峰卡车流）。`[kb: patch-1-3-x §1.3.6f1][kb: patch-1-4-x §1.4.2f1][kb: transportation §Cargo transport]`
- **Supply Chains CCP（2025-12-03，内容创作者包）**：新增 **27 个签名建筑 + 9 个配套升级**，按原料生产的资源积累 + 里程碑逐级解锁；示例：Particleboard Factory/Antique Store/Wood Veneer/Interior Design Studio（wood 链）、Cereal Mill/Baker and Confectionary/Boxing, Shipping, and Sugar/Television Production Studio（grain 链）、Livestock Processing/Farmers Market/Meat Packing Logistics Center/Livestock Exchange（livestock）、Steelworks/Foundry/Fabrication Unit/Milling and Rolling Unit/Steel Building（ore）等；建筑给城市级工业效率、出口利润、进口成本、娱乐等加成。它**不新增底层生产/供应链规则**，是签名建筑与升级内容；核心生产链仍属基础版。`[kb: supply-chains §Introduction/Features][kb: downloadable-content §Content Creator Packs][kb: signature-buildings §Industrial/Office buildings][kb: patch-1-7 §Known Issues]`
- **Bridges & Ports 对经济的影响**：新增渔业（捕捞/开放水域养殖/内陆养殖）、海上石油、模块化港口（3 规模/23 升级/4 类仓储/Intermodal Train Terminal 干港）、渡轮/客船/油轮，扩大水运与资源产业；1.3.6 基础版同时重排资源链与污染/卡车流量。`[kb: bridges-and-ports §Features][kb: patch-1-3-x §1.3.6f1][kb-research: how-to-use-new-modular-ports-and-ferries-tutorial §Findings]`

---

## 3. 区划类型、密度、主题、专门化工业与官方政策

### 3.1 区划体系、密度与主题

- **五大区划大类**：Residential、Commercial、Industrial、Office、Specialized Industry；游戏由需求驱动自动生长，未区划地不建设。`[enc: zonetypes][kb: zoning §Introduction]`
- **密度/类型（基础版，Wiki 表）**：
  - Residential：Low（单户/半独立，1 户/栋，4–24 格，2×2–4×6）、Medium Row（联排，2–6 格，1×2–1×6）、Medium（小公寓，4–36 格，2×2–6×6）、High（大公寓，4–36 格，2×2–6×6）、Mixed（底商上住，4–36 格，2×2–6×6）、Low Rent（低租金公寓，4–36 格，2×2–6×6）。
  - Commercial：Low（商店/精品/加油站/超市/餐馆/汽车旅馆/酒吧等，4–30 格，2×2–5×6）、High（超市/商场/酒店/影院/音乐厅/剧院/健身等，4–36 格，2×2–6×6）。
  - Industrial：无密度；Office：Low（小型办公，4–36 格）、High（摩天楼/大型办公，4–36 格）。
  - 住房容量公式（Wiki）：`Households = 每格户密度(1–6) × 区划格数(2–36) × 建筑等级加成(每级+25%，5 级约翻倍)`；Low 始终 1 户；按 Wiki 表 Level 1 每格户密度：Row 1.0、Medium 1.5、Mixed 2.0、Low Rent 4.0、High 6.0（High 最高）；Wiki 原文同时指出对幸福度负效应最大的是 Low Rent Housing，而不是 High Density。`[kb: zoning §Zone Types and Densities][kb: residential §Zoned Buildings][kb: patch-1-7 §Base Game Changes]`
- **DLC/补丁新增区划**：Beach Properties Low Density Waterfront Housing（2024-03-25 资产包，2024-04-25 起免费并入基础版；NA/EU 主题）；Mediterranean Heritage 的 Medium Density Mediterranean Housing（CCP 2025-03-18）；Dragon Gate 的 Low Density Chinese Business（CCP 2025-03-18）；1.4.2 免费补丁的 EU/NA Mixed Old Town-Style Apartment Buildings 与 Low Residential 变体；Bridges & Ports 的 EU/NA Low Density Waterfront Business（商业滨水，21 建筑/63 资产每套）；Office Evolution 的 High-Density Office Zone 成长型（实为视觉中高密办公，沿用高密办公机制；CCP 2026-03-18）。`[kb: zoning §Theme-Based Zoning][kb: patch-1-4-x §1.4.2f1][kb: bridges-and-ports §New growable building zones][kb: downloadable-content §Content Creator Packs][kb-research: city-stations-office-evolution-tutorial §Findings]`
- **主题（Theme）**：基础版 European / North American；主题决定道路标线/限速牌/信号灯/部分车辆与部分资产，可在任意时间切换但仅影响之后新区划；区划建筑与签名建筑两主题均可建（同一签名建筑可各建一次）。Region Packs（Paradox Mods 区域资产）提供法/德/英/日/东欧/中/美西南/美东北/荷兰区域风格的成长型建筑与部分服务/签名建筑（2024-10-28 至 2025-09-30；本地语料未标注价格）。`[kb: zoning §Themes][enc: zoningtoolsandthemes][kb: theme][kb: region-packs §Regions]`
- **工具与版本**：Fill/Marquee/Paint；右键删除；1.5.6 起可逐道路两侧开关区划（Zone toggling）；1.7 起可开关区划/区域可见性并改进资产菜单；1.7 新增平行模式换边、围栏方向、反向车道与 Replace 翻转；`cs2_zoning` 返回 `scope, zonableCells, zonedCells, byZone{zone:{cells,occupied,empty}}`，`cs2_list_zones` 仅返回可分区类型名；**盲区**：无地块多边形几何（`zoning_landuse_polygons`）。`[kb: zoning §Tool mode][kb: patch-1-5-x §1.5.6f1][kb: patch-1-7 §Base Game Changes][doc: docs/capability-truth-matrix.md §1/§2.3]`
- **建筑等级**：1–5 级；高等级更低能耗/垃圾/污染并提高容量/产出；等级与租金/维护联动。`[kb: zoning §Building level][enc: buildinglevels]`

### 3.2 专门化工业（Specialized Industry）

- **放置方式**：先放 Area Hub（谷仓/仓库/加工设施等），再在 hub 可视半径内画生产区域（节点定义、可改）；特殊工业建筑不会“弃置”，但公司仍随吸引力进出。多数需在对应自然资源上；Wiki 文本称 **Livestock Farming 与 Stone Mining 不需要自然资源即可运营**。`[kb: zoning §Specialized industry][enc: specializedindustry, industryhubandarea]`
- **基础版类型与原料产出**：Livestock Farming（Livestock，无资源要求）、Grain Farming（Grain，需 Fertile Land）、Vegetable Farming（Vegetables，需 Fertile Land）、Textile Fiber Farming（Cotton，需 Fertile Land）、Forestry（Wood，需 Forest）、Stone Mining（Rock）、Coal Mining（Coal）、Ore Mining（Metal Ore，需 Ore）、Oil Drilling（Crude Oil，需 Oil）。注意 Wiki 表格将 Coal Mining 列在 Ore 资源项下、Stone Mining 列在无资源要求文本中，精确对应见 §12 未确认项。`[kb: zoning §Specialized industry][kb: economy §Materials]`
- **Bridges & Ports 专属专门化工业（DLC）**：
  - **Fishing & Open Water Fish Farming**：Fishing Harbor + 岸线码头 + 划定 Fishing Area / Open Water Fish Farming Area + Boatway 连接 + 渔船航线（Fishing Route Tool）+ Cold Storage 升级；需要水域鱼群浓度、Boatway 不穿过养殖区；捕鱼/养鱼产出 Fish。`[kb: patch-1-3-x §1.3.6f1][enc: fishingarea, fishingandopenwaterfishfarming, fishingroute, coldstorageunits][kb-research: how-to-use-new-modular-ports-and-ferries-tutorial §Findings]`
  - **Inland Fish Farming**：陆上鱼塘区（Area Hub + 区域，无需航线）；受附近工业/地面污染影响；Cold Storage 升级。`[enc: inlandfishfarming, buildinganinlandfishfarmingarea]`
  - **Offshore Oil Drilling**：Offshore Oil Drilling Hub（岸线、下方有海底油矿）+ 升级菜单：深水用 Semi-Submersible Oil Platform，需 Boatway/Seaway + Oil Tanker Route（油轮到 hub 的 Oil Harbor Pier）；近岸用 Compliant Tower，不经油轮，直接油管连接到 hub；另有储罐等升级。`[enc: offshoreoildrilling, offshoreoildrillinghubandupgrades, oilharborpier, oiltankerroutetool, seaway][kb-research: how-to-use-new-modular-ports-and-ferries-tutorial §Findings]`
- **增值比较**：本地专门化工业延长供应链、增加就业、平衡进出口和货源；有资源位时专门化区税收更高；但重工业/采矿带来噪声/空气/地面污染与高火灾风险；专门化区无资源时只做加工需进口原料。`[kb: natural-resources §Exploitation][kb: zoning §Specialized industry][kb: economy §Materials]`

### 3.3 官方政策清单（City / District / Building / Park）

> 名称以 Wiki 页面/补丁的英文名为准；部分条目在 Wiki 表格中的“Effect 名称”与“解锁文本”不一致，已并列标注；中文官译未在本地语料确认，**不臆造中文名**。解锁里程碑来自 `policies §City/District policies` 与 `progression`（多为 1.0–1.1.5 快照），**版本敏感**。MCP `cs2_policies` 返回 `policies{name,title,active,adjustment,hasSlider,locked}`，区政策由 `cs2_district_policies` 返回。`[kb: policies §Introduction–Building policies][kb: progression §Milestones][kb: patch-1-4-x §1.4.2f1]`

| 层级 | 政策名（英文/页面标签） | 里程碑（Wiki 旧值） | 游戏内效果（Wiki/补丁原文口径） |
|---|---|---|---|
| City | **Taxi Minimum Fare**（表格标签另有 `Taxi starting fee`） | 4 | 每次出租行程收最低起步费，按实际距离附加。`[kb: policies §City policies]` |
| City | **Import City Services** | 1.1.5 新增（解锁见 Grand Village/进程表） | 允许外部连接派警/医疗/殡葬/垃圾/消防等服务车辆；关闭时外联不派车；费用随人口规模计；默认关闭。`[kb: patch-1-1-x §1.1.5f1][kb-research: economy-2-0-developer-diaries §Findings]` |
| City | **Pre-Release Programs**（表格标签 `harsh prison sentences`） | 5 | 囚犯服刑期间参加教育项目，释放后更易融入社会、降低再犯概率。`[kb: policies §City policies]` |
| City | **Advanced Pollution Management** | 6 | 工业过滤器降低工业区空气和地面污染，但产生更多垃圾。`[kb: policies §City policies][kb: patch-1-3-x §1.3.3f1]` |
| City | **City Promotion** | 10 | 广告提升城市吸引力（1.7 后对应 Tourist Appeal），带来更多游客，但景点周边犯罪率上升。`[kb: policies §City policies]` |
| City | **High-Speed Highways** | 10 | 取消高速公路限速；车流更快，噪声污染增加，事故率略升。`[kb: policies §City policies][repo: cs2-traffic-mechanics.md §3.2]` |
| District | **Energy Consumption Awareness** | 5 | 区内用电量减少 5%。`[kb: policies §District policies]` |
| District | **Recycling** | 5 | 鼓励居民回收，减少资源消耗，但减少空闲时间。`[kb: policies §District policies]` |
| District | **Roadside Parking Fee**（表格标签 `Paid Parking`） | 5 | 对区内路侧停车收费，滑块 ₡1–50。`[kb: policies §District policies]` |
| District | **Speed Bumps** | 5 | 降低区内车辆速度，降低事故概率、显著降低噪声污染。`[kb: policies §District policies]` |
| District | **Heavy Traffic Ban**（表格标签 `Heavy Ban`） | 6 | 禁止卡车及重型车辆进入该区（高速公路不受影响）；减少噪声/空气污染、缓解拥堵。`[kb: policies §District policies]` |
| District | **Gated Community** | 7 | 仅允许区内居住/工作的人进入；提升居民福祉、降低区内犯罪；不影响城市服务车辆。`[kb: policies §District policies]` |
| District | **Combustion Engine Ban** | 10 | 燃油车辆禁止进入，区内居民/企业车辆除外；降低区内噪声和空气污染。`[kb: policies §District policies]` |
| District | **Urban Cycling Initiative**（1.4.2 新增） | 随版本/进程 | 降低家庭保留/预留小汽车的概率，使自行车进入三方式比较；小幅健康加成；1.5.7 将骑行使用提升由 20% 调为 50%。`[kb: patch-1-4-x §1.4.2f1][kb: patch-1-5-x §1.5.7f1][kb-research: everything-new-bike-patch-tutorial §Findings]` |
| District | **Bicycle Restriction**（补丁原文；教程称 `Bicycle Traffic Restriction`） | 随版本/进程 | 区内禁止自行车走普通车行道，只能走自行车道/路径或绕行；可能造成自行车停车点被限制切断。`[kb: patch-1-4-x §1.4.2f1][kb-research: everything-new-bike-patch-tutorial §Findings]` |
| Building | **Parking Fee** | 随建筑 | 对该建筑/停车场停车收费，滑块 ₡1–50。`[kb: policies §Building policies]` |
| Park District（Park Adventures DLC / 1.7） | 26 条公园政策（见下） | 通过公园升级逐步解锁 | 公园升级后解锁，有些互斥（同组只能启用一条）；部分给全市效果；**本地语料只列名称，逐条数值/效果未公开**。`[kb: patch-1-7 §New Paid Content]` |

**Park Adventures 公园政策（DLC/1.7；补丁页称 26 条，仅名称与存在性确认；逐条效果 `[未确认]`）**：
Park tiers（Free Entry、Small Park、Standard Park、Premium Park）、Aggressive Sales Tactics、Central Park、Classic Leisure Specialization、Corporate Sponsorship、Electric Boogaloo、Free Soda、Friends of the Park、Garbage Ban、High Standards、Increased Safety Regulations、Land Trust、Local Favourite、Maximum Intensity、Open After Dark、Open Grounds、Park Attractions Specialization、Preventive Maintenance、Pride of the City、Research Collaboration、Silent Retreat、Soundproofing、Tourist Destination、Tourist Specialization。`[kb: patch-1-7 §New Paid Content]`

> 计数备注：`patch-1-7 §New Paid Content` 原文写“Added 26 new Park policies”，但所列 `Park tiers (Free Entry, Small Park, Standard Park, Premium Park)` 按括号展开为 4 项、其余 23 项，共 **27 个名称**（按逗号项算 24 组）。差异原因未在本地语料说明，标 `[未确认]`，不得自行凑数或删改。

**政策备注**：
- 所有政策可随时启停；部分有数值滑块（已确认仅停车类 ₡1–50；其他滑块是否存在以 `cs2_policies.hasSlider/adjustment` 实时为准）。`[enc: citypolicies][doc: docs/capability-truth-matrix.md §1]`
- 1.7 将区政策移到区域信息面板独立标签页，更新政策工具提示与图标；完整“当前版本 全政策清单”在本地语料中不存在，需以实机 `cs2_policies`/`cs2_list_zones` 面板核对（见 §12）。
- 政策名/效果存在历史补丁调整（如 Urban Cycling Initiative 20%→50%），高税率、需求、城市吸引力的具体数值也随补丁调整。

---

## 4. 专门化工业与自然资源

### 4.1 资源清单、再生性与用途

| 资源 | 生成/显示 | 可再生/回补 | 利用方式 | 污染/枯竭 | 证据 |
|---|---|---|---|---|---|
| **Groundwater 地下水** | 地图资源网格；地下水矿床（蓝色 overlay） | **可再生**，有恒定回补率；超采可暂时抽干，减/停抽后回补 | Groundwater Pumping Station 取水；Geothermal Power Plant 发电需要地下水矿床 | 接触地面污染→整个矿床被污染→抽出脏水；去除污染源后按回补速率自净 | `[kb: natural-resources §Groundwater/Depletion][kb: pollution §Groundwater pollution]` |
| **Fertile Land 沃土** | 可绘制/可导入资源图；黄色 overlay | **可再生**（显式回补率，InfoView 显示） | Grain/Vegetable/Textile Fiber Farming | 地面污染会耗竭沃土、降低回补；污染移除后恢复 | `[kb: natural-resources §Depletion][kb: map-creation-resources §Fertile Land][kb: info-views §Natural Resources]` |
| **Forest 森林** | 来自地图上的树（密度越高资源越丰富）；绿色 overlay | **可再生**（回补率显示） | Forestry 产 Wood | 地面污染耗竭森林；林火会烧毁林木资源 | `[kb: natural-resources §Depletion][kb: map-creation-resources §Forest Resources][enc: forestfires]` |
| **Ore 矿石** | 可绘制/导入；蓝/紫 overlay | **不可再生**，开采后逐渐枯竭 | Ore Mining（Metal Ore）、Coal Mining（Coal）、Stone Mining（Rock）等采矿类 | 消耗性；采矿工业有噪声/地面/空气污染（Wiki 表） | `[kb: natural-resources §Depletion][kb: map-creation-resources §Ore][kb: economy §Materials]` |
| **Oil 石油** | 可绘制/导入；棕色/黑 overlay | **不可再生**，开采后逐渐枯竭 | Oil Drilling 产 Crude Oil；B&P 海上石油（海底矿床） | 消耗性；Oil Drilling 更高火灾风险；海上平台需管线/油轮外运 | `[kb: natural-resources §Depletion][kb: map-creation-resources §Oil][kb: zoning §Specialized industry][kb: bridges-and-ports §Features]` |
| **Fish 鱼（B&P DLC）** | 由水体自动生成（不可直接绘制）；受水深与污染影响；水体越深越干净潜力越高 | **可再生**（`map-creation-resources §Basic of Resources` 称 Fish naturally regenerate over time；具体回补速率本地语料未给 `[未确认]`） | Fishing Area / Open Water Fish Farming / Inland Fish Farming 产 Fish | 陆上鱼塘受周边工业/地面污染影响；Fish 由水体自动生成，非可绘制资源 | `[kb: map-creation-resources §Basic of Resources/Fish Resources][enc: inlandfishfarming][kb: bridges-and-ports §Features]` |

### 4.2 资源利用、供应链与污染耦合

- **资源叠加 | 开采—加工—制造**：资源点建专门化区抽/种/采→加工品（见 §2.5 生产链）→工业区制造→仓储/货运/出口；无资源点的专门化区只做加工并依赖进口原料；资源丰富区专门化税基更高。`[kb: natural-resources §Exploitation][kb: economy §Production]`
- **资源地图编辑**：可绘制 Fertile Land、Ore、Oil、Groundwater（256×256 内部资源格，从灰阶图导入只用红通道；树木生成 Forest，水体生成 Fish）；地图编辑器还控制气候/水源/水流量/外联。`[kb: map-creation-resources §Resource Inspector–Importing Resource Maps][kb: map-creation-editor-basics §Workspace Panel]`
- **枯竭与污染反馈**：地下水/沃土/森林可再生但受污染/林火与超采影响（地下水污染使全城健康下降；地面污染消灭沃土/森林、向水体扩散成水污染）；石油/矿石不可再生，枯竭后开采建筑继续存在但进/出公司随经济吸引力变化。`[kb: natural-resources][kb: pollution §Ground/Water pollution][kb: zoning §Specialized industry]`
- **B&P 海上石油/渔业链**：Hub 岸线建筑 + 区域/码头 + 升级：深水（Semi-Submersible Oil Platform + Oil Tanker Route）与近岸（Compliant Tower + 油管）两套路径；渔业（Fishing Harbor + Fishing Area/Open Water Fish Farming Area + Fishing Route + Cold Storage）。`[enc: offshoreoildrilling, oilharborpier, oiltankerroutetool, fishingarea, fishingroute, coldstorageunits][kb-research: how-to-use-new-modular-ports-and-ferries-tutorial §Findings]`
- **可观测**：Natural Resources InfoView 显示每种资源总可用量/利用率，Fertile Land/Wood 还显示回补率；MCP `cs2_resources` 返回 `resource, approach, resolution, worldMin/worldMax, cellSize, unit, totals, clusterThreshold, clusters[], values[]`，`cs2_production` 返回产出/消费/结余/进出口；脚本 `audit_city_systems.py` 用资源栅格算热点/缓冲；**盲区**：`nonrenewable_remaining_depletion`（不可再生剩余%/枯竭速度）、`aquifer_fertile_fishing_zones`（含水层/沃土/渔区容量）。`[kb: info-views §Natural Resources][doc: docs/capability-truth-matrix.md §1/§2.3]`

---

## 5. 旅游、休闲、酒店、景点、公园、地标与 Park Adventures

### 5.1 基础版旅游与休闲机制

- **吸引力/游客量**：`City Attractiveness`（1.7 起建筑与城市 Attractiveness 改名 **Tourist Appeal**）由公园与休闲建筑、旅游景点、地标及部分签名建筑提供；地形特征（海岸、森林、山脉、遗址等）对其附近建筑吸引力有正加成；吸引力决定来城游客数量；季节/天气影响游客量。`[kb: tourism §Attractiveness][enc: cityattractiveness][kb: patch-1-7 §Base Game Changes]`
- **酒店/Lodging**：酒店是出售 immaterial good “Lodging”的商业公司，出现在低/高密度商业及部分签名商业建筑；游客停留超一天需住宿；1.7 前修过酒店客户数显示与可达性（步行可达酒店）等 bug。`[kb: tourism §Hotels - Lodging][kb: patch-1-5-x §1.5.9f1][kb: patch-1-7 §Bug fixes]`
- **休闲目的地与选择**：居民与游客可去商店、公园、体育场馆、地标、餐馆/酒吧等；游客每天决定是否离开酒店去景点，按“距离酒店 × Attractiveness”择优；`Attractions` 是吸引力最高的休闲目的地，游客更倾向优先选择；市民休闲选择综合收益与寻路成本，天气/季节决定室内/室外偏好。`[kb: tourism §Leisure Destinations/Attractions; citizens §Happiness/Leisure; kb-research: citizen-simulation-and-lifepath-developer-diary §Findings]`
- **1.7 基础版 Leisure Rework + 公园维护改动**：休闲成为规律行为而非仅在不幸福时才去；休闲类型是偏好而非硬需求；建筑有访客容量、Appeal（随建筑效率缩放）、当前访客数；市民/游客避开拥挤、超容量不去；满意度受访问质量与距上次休闲时长共同影响；可能提前离开；休闲建筑犯罪累积大幅减少；公园维护库可按区指派、维护车走道路；维护效率在 >75% 保持满效率（此前 <100% 即效率下降），<80% 派维护车（原 90%）；公园服务解锁从里程碑 4 提前至 2；新增 Leisure Appeal/Commercial Leisure 信息视图；城市/建筑吸引力改名 Tourist Appeal。`[kb: patch-1-7 §Base Game Changes][kb-research: city-corner-series-9-11 §Findings]`
- **内容分层（避免把资产包当机制）**：
  - 基础版：Parks & Recreation 服务建筑（公园/广场/游乐场/运动场等）、Tourist Attractions、部分 Signature Buildings（带旅游/休闲/福祉效果）。
  - **Landmarks**：Wiki `landmarks` 明确“非基础游戏，需通过 C:S Treasure Hunt 或预购包解锁”；Landmark Buildings 资产包含 9 座地标+坦佩雷地图（2023-10-24 预购）。`[kb: landmarks §Introduction][kb: downloadable-content §Cosmetic]`
  - **Leisure Venues CCP**（2025-03-18）：7 个公园 + 23 个签名建筑（餐厅、酒吧、影院、博物馆、水族馆、电竞馆等，含休闲/吸引力/福祉效果）。`[kb: leisure-venues §Features][kb: downloadable-content §Content Creator Packs]`
  - **Bridges & Ports**（2025-10-29）：4 个灯塔（Small/Large/Old 等，Parks & Recreation/Large Park/Tourist Attractions 分类）、9 个大型公园（Bouncy Castle、Carousel、Haunted House、Ferris Ride 等）、8 个休闲码头（Leisure Piers，Pathways，需要步行连接）、4 个商业签名建筑、7 个公园升级/海滨资产；属于 DLC 资产，不能写成基础版必需项。`[kb: patch-1-3-x §1.3.6f1][kb: bridges-and-ports §Features]`
  - **City Stations / Skyscrapers / Region Packs / 音乐包**：提供带休闲/吸引力的站点/广场/塔楼/区域建筑，但属资产/CCP，不是新旅游规则。`[kb-research: city-stations-office-evolution-tutorial §Findings][kb: skyscrapers][kb: region-packs]`
  - **City Vacations**：计划 2027 Q2 发售，未在本地语料显示已实现；官方描述（游客导向建筑、季节敏感旅游、 arrivals/交通方式/游客类型管理）**只能标为未来计划，不得当现机制**。`[kb: city-vacations §Introduction][kb: downloadable-content §Expansions]`

### 5.2 Park Adventures（资料片，2026-12-02，1.7.0f1）

**总体**：资料片新增 **Park Districts**、modular 公园建造、动物/游乐设施、公园经营与 5 类新休闲类型；在 1.7 基础改版（休闲/公园维护/游客 Appeal）之上叠加。`[kb: park-adventures §Introduction/Features][kb: patch-1-7 §New Paid Content]`

| 机制 | 游戏内容（证据口径） |
|---|---|
| Park District | 新区域类型：把一组休闲建筑划成一个公园，**叠加在普通 District 上**（建筑同时受两者影响）；可单独删除或连同内部建筑一起删除；有 `Park Status` 开关一次性关闭/开放所有公园内服务建筑。`[kb: patch-1-7 §New Paid Content]` |
| 经营（Economy） | 每个 Park District 可设**门票价格、员工预算、维护预算**；收入/成本/Appeal/访客到达方式可查；门票收入与公园维护费分别进入 Economy 的 `Park Fees` / `Park District Upkeep` 与 Parks & Recreation 服务预算；**Park District upkeep 取决于面积与地价**；Park Maintenance Building 在区内自动服务该区。`[kb: patch-1-7 §New Paid Content]` |
| 评分（Rating） | 访客按 **Appeal、Amenities、Crowdedness、Convenience、Value for Money、Maintenance** 六维打星；可看各因素升降与访客评论。`[kb: patch-1-7 §New Paid Content]` |
| 升级（Unlocks） | 游客为每个公园类型累积城市级 Exp（按每座公园评分与盈利缩放）；提升公园类型等级解锁更大景点/建筑；满级公园可解锁带全城效果的政策。`[kb: patch-1-7 §New Paid Content]` |
| 管理/统计面板 | 每 Park District 有 Economy、Rating、Statistics、Unlocks、Policies 标签；Statistics 对比各建筑表现（拥挤度等）与 amenities 是否跟得上访客。`[kb: patch-1-7 §New Paid Content]` |
| 政策 | 26 条公园政策（见 §3.3）；随公园升级解锁，部分互斥；部分有城市级效果。`[kb: patch-1-7 §New Paid Content]` |
| 新休闲类型/建筑 | 5 类：Amusement Parks、Zoo、Nature Reserve、City Park、Amenities；96 个新建筑：Amusement Park 30、Zoo 24、City Park 19、Nature Reserve 13、Amenities 8、Park Maintenance 2；12 种动物（熊、野牛、大象、鹿、火烈鸟、长颈鹿、河马、马、狮、企鹅、犀牛、虎）；20+ 游乐设施（过山车、跳楼机、旋转木马、碰碰车等）；19 条公园道路、8 条路径、10 个公园大门、4 个新道具。`[kb: patch-1-7 §New Paid Content]` |
| Environment Needs | 动物园/自然公园/城市公园对**噪声、空气、地面污染**敏感，超过耐受即降低效率；建筑信息面板显示各建筑耐受值与当前接近程度。`[kb: patch-1-7 §New Paid Content]` |
| 开发树/里程碑 | 新增 `Park Adventures` 开发节点（2 开发点）解锁 Park District 工具；首个 Park District 划出后开启公园冒险并解锁第一批公园建筑；里程碑 6、7 各多给 1 开发点（老存档追溯补发）。`[kb: patch-1-7 §New Paid Content]` |
| 新地图/生物群系 | **DLC 新地图 5 张**：Jade Cliffs、Faint Mist Lake、Red Rock Ridges、Ember Valley、Lazuli Strait；**1.7 基础版免费补丁**另加 4 种新生物群系（Alpine、Arid、Mediterranean、Tropic）、16 新树草、9 新地表、29 道具、34 围栏；**DLC**另含 14 个新环岛、140 新音效等（逐项见 patch-1-7）。`[kb: patch-1-7 §Base Game Changes/New Paid Content][kb: park-adventures §New maps]` |
| 观测 | 1.7 新增 Park District 信息视图模式与 Economy 的 Recreation 标签；公园/休闲/旅游面板可看容量/访客/Appeal/评分；MCP 无 Park District/门票/rating 直读字段（`leisure_venue_capacity_visitors` 为盲区）。`[kb: patch-1-7 §UI][doc: docs/capability-truth-matrix.md §2.3]` |

---

## 6. 客运与货运方式

### 6.1 客运方式

| 方式 | 解锁/类型与 DLC | 基础设施与运营 | 关键机制/版本证据 |
|---|---|---|---|
| **公交 Bus** | 基础版；早期里程碑解锁（公交与出租先于开发树其他方式） | Bus Depot（可选电动公交/额外车库升级；Wiki 25 车）、Bus Stop/Shelter/Station；线路成环，停靠点/站按顺序连接，自动走正确车道；可开行城际公交 | 受道路交通影响；可线路票价/车辆数/时段/车型；车站可升级出租停靠、地铁接口、停车等；City Stations CCP 增站点/车库（不改变底层规则）。`[kb: transportation §Bus][enc: buslines, busstops][kb: patch-1-4-x §1.4.2f1]` |
| **出租车 Taxi** | 基础版；与公交相近早期 | Taxi Depot（25 车；小型 8 车；可升级调度中心、电动出租）；无固定线路，默认只 Taxi Stand 上下客，调度中心后全城可叫车 | 低容量、制造拥堵也受拥堵影响；电动车降低噪声/空气污染；政策 `Taxi Minimum Fare`；1.5.7 停止新居民/搬出用出租车以减少搬家潮；早期易出租给新居民。`[kb: transportation §Taxi][kb: patch-1-5-x §1.5.7f1][kb-research: spring-cleaning-livestreams §Findings]` |
| **有轨电车 Tram** | 基础版；交通开发树解锁 | Tram Depot（10 车）；可独立铺轨（地面/高架/桥/填挖/隧道；单线/双线）或 Replace 工具在既有道路上加轨（高速/巷弄/砂石路/部分桥不可）；站点可设轨道侧 | 安静、无空气污染；初始成本高于公交；坡度/急弯影响；可与其他方式换乘。`[kb: transportation §Tram][repo: cs2-traffic-mechanics.md §7.2]` |
| **地铁 Subway** | 基础版；交通开发树解锁 | Subway Yard（10 车）/Terminal Subway Yard（5 车）；专用轨道（双线/单线；地下/地面/高架/桥/填挖/隧道）；地下/地面/高架站 | 快速、高容量、地下占地小；常被时间敏感市民偏好；城市站点 CCP 增地铁站/广场（如 Sunken Subway Park 提供公园休闲/4 站台等）。`[kb: transportation §Subway][enc: subway][kb-research: city-stations-office-evolution-tutorial §Findings]` |
| **客运火车 Passenger train** | 基础版；交通开发树解锁 | Rail Yard（10 车）/Railway Depot（8 车；可加轨道/维护库升级）；客运站（小/中/标准/终点/中央等）；轨道双线/单向/高架/桥/隧道/填挖；车站预置轨道自动生成道岔 | 适合城际也可本地高容量；列车可前进后退、用道岔；线路连接车站/外联；换乘可接地铁/公交/出租；1.5.7 修复公交/电车/地铁/火车在繁忙站永久 boarding 卡死。`[kb: transportation §Passenger train][kb: patch-1-5-x §1.5.7f1]` |
| **轮渡 Ferry** | **Bridges & Ports DLC（2025-10-29）** | Ferry Depot（可升级扩充船队；示例需+10 船）、ferry stops（可附码头/岸线）、Ferry Terminal（可组合 bus terminal）、Ferry Line Tool、Narrow Boatway | 城内水上客运（与对外客船分工不同）；Wiki 称载 100 乘客；需水域/boatway 连通、车库有船；水陆换乘点可做 multimodal；1.4.2 修复 Ferry Terminal 崩溃。`[kb: transportation §Ferry][kb: bridges-and-ports §Patch notes][kb-research: how-to-use-new-modular-ports-and-ferries-tutorial §Findings][kb: patch-1-4-x §1.4.2f1]` |
| **客船 Passenger ship** | 基础版（客船/港口）；B&P 增加模块化港运 Passenger Terminal | Harbor（1 泊位、Comfort 50；可加泊位/交通枢纽）；港口需连 seaway 与外联航线 | 城际客运，带来游客/新居民；需要 seaway 到地图边缘/外联点；注意低桥净空。`[kb: transportation §Passenger ship][enc: passengershipoutsideconnections, seaways]` |
| **客运飞机 Passenger plane** | 基础版；开发树解锁机场 | Airport（5 gates；可升级服务/商务休息室/货运站）或 International Airport（18 gates，含 2 火车站台+2 公交站台+800t 货运存储；带多重建城级加成）；需跑道型地块与道路接驳；Passenger Airplane Line Tool 连接机场与机外连接点/其他机场 | 快速城际；机场比火车/船载量小；机场跑道两端限制周边建筑限高（显示起飞/降落区）；城际航线带来游客/新居民；Airport +5% Attractiveness、+3% Office Efficiency；International +10% Attractiveness、+10% University Education Interest、+10% Software Demand（Wiki 表，版本敏感）。`[kb: transportation §Passenger plane][enc: airports, passengerairlines]` |

### 6.2 货运方式

| 方式 | 类型/基础设施 | 机制/容量（Wiki 快照） | 证据 |
|---|---|---|---|
| **道路配送**（货车/厢式车） | 基础版自动；仓储/货站外会发生大量卡车流 | 公司自动订购/销售；货运车容量有限、可多目标配送（1.4.2）；1.3.3 修复货运动输可载所有原料/加工品/邮件，不载 immaterial goods 与垃圾；仓储（>泛用仓库）缓解库存/销售节奏；重卡禁行区需改道 | `[kb: services §List of services/Transportation][kb: patch-1-3-x §1.3.3f1/§1.3.6f1][kb: patch-1-4-x §1.4.2f1]` |
| **货运火车 Cargo train** | Cargo Train Terminal / Cargo Transfer Station（15.5kt，可升级仓储与轨道）；线路用 Cargo Train Line Tool；可连外联 | 即使没有货运线路，货站也可像配送中心给公司存储/取货；火车从外联运货到站后由卡车分发；比公路外运便宜快捷；产生大量场站卡车流；城市站点 CCP 提供 Cargo Transfer Station（过轨站） | `[kb: transportation §Cargo train][kb: patch-1-3-x §1.3.3f1]` |
| **货运飞机 Cargo plane** | 在 Airport 上升级 Cargo Terminal，使用 Cargo Airplane Route Tool | 比火车/船载量小，但最快、不受城市交通/水路限制；可连接机场/外联 | `[kb: transportation §Cargo plane][enc: cargoairlines]` |
| **货船 Cargo ship** | Cargo Harbor（15.5kt，可加铁路连接/起重机/仓库）；需 Seaway 外联；Cargo Ship Route Tool | Wiki 称 1000 吨载量、比火车慢但不受道路拥堵；港口产生大量货车集疏运；1.3.3 修复多类货船/货站存储 bug；仅货运拖车可载全部原料/加工品/邮件，不含 immaterial goods/垃圾 | `[kb: transportation §Cargo ship][kb: patch-1-3-x §1.3.3f1]` |
| **模块化港口 Port（B&P DLC）** | Small / Medium / Large Port 主门（建成后不能换尺寸）+ 23 个升级/子建筑（Customs Office 中/大门可用，Reach Stacker Garage 仅大门用等）；所有子建筑须在主门 1 km 内；集装箱/仓库/罐区/散货堆场四类仓储；岸桥/客运码头必须放 Port Quay；可加 Intermodal Train Terminal 形成干港 | 4 类仓储各 Overfit 专用资源：Cargo Container Yards/Warehouses（通用原料/加工品/邮件）、Tank Farms（油/石化/化学品）、Bulk Storage Yards（矿石/煤/石/水泥等）；升级多由海运货物吞吐量解锁；**绕过主门/辅门直接用普通道路连内部仓储会使港口效率 −50%**（开发者日志口径，工具/教程整理）；Reach stackers 走 Port Roads 搬运，但缺 Reach Stacker 不阻断货物流（正常道路/替代路径仍可）；1.5.7 修复建筑不用 B&P 港口进口的 bug；1.5.7 修复港口邮件转运寻路 | `[kb-research: how-to-use-new-modular-ports-and-ferries-tutorial §Findings][kb: patch-1-3-x §1.3.6f1][enc: ports, portfunctionality][kb: patch-1-5-x §1.5.7f1]` |
| **油轮 Oil tanker（B&P）** | Offshore Oil Drilling Hub 的 Oil Harbor Pier + Oil Tanker Route；深水 Semi-Submersible Oil Platform 需油轮航线与 seaway；近岸 Compliant Tower 用油管直连 hub | 油轮运海底原油到岸上 hub；与普通货船不同，是海上石油专门链路的专用船舶；不是玩家独立“货运线路”UI 的通用货船模式 | `[enc: offshoreoildrillinghubandupgrades, oilharborpier, oiltankerroutetool, seaway][kb-research: how-to-use-new-modular-ports-and-ferries-tutorial §Findings]` |
| **渔船/渔港（B&P）** | Fishing Harbor + Fishing Area / Open Water Fish Farming Area + Fishing Route + Cold Storage；或 Inland Fish Farming 陆上区 | 渔船按 Fishing Route 在渔区与渔港间作业；Cold Storage 扩展存储（不强制道路连接但需在 hub 范围）；内陆养殖区不需要船路 | `[enc: fishingarea, fishingroute, coldstorageunits, inlandfishfarming][kb-research: how-to-use-new-modular-ports-and-ferries-tutorial §Findings]` |

### 6.3 交通可观测字段与盲区

- **面板**：Transportation InfoView（各方式线路数、游客/居民运输量、货运线路数/吨/月；线路图与车辆图标）；Overview 线路总览与 Line Details（长度、站点数、当前乘客、使用率%、改名/颜色/启停、票价、车辆数、运营时段 day/night/both、可选车型）。`[kb: transportation §Transportation Info View][kb: info-views §Transportation]`
- **MCP 字段**：`cs2_list_transit_stops`（type、passenger/cargo、outsideConnection、station、road、active、lines[]、position）；`cs2_list_transit_lines`（type、isCargo、schedule、stops、vehicles、passengersOnBoard、usage、lengthMeters、stopList?）；`cs2_line_policies`（policies{name,title,active,adjustment,slider,locked}）；`cs2_line_vehicles`（transportType、vehicles/车型清单）。`[doc: docs/capability-truth-matrix.md §1]`
- **盲区**：`transit_daily_riders_capacity`（`/transit/lines` 的 usage 是瞬时在车/容量，不保存逐线日客流历史；daily_riders/daily_capacity/trips_per_day 无字段）；`freight_flow_paths`（无货运路径/货流 OD 直读）；无逐路段排队/车道/限速。`[doc: docs/capability-truth-matrix.md §0/§2.3]`
- **脚本**：`audit_multimodal_transit.py` 用 stops/lines/usage/vehicles 计算高负载（>90% 建议加车）与低负载（<30%）、换乘/喂给空白（轨道站 150 m 内无公交为规则代理）、高速/主干路开口间距、工业货流穿居住片区（输入可为多边形/流量，非全部来自 MCP）；`run_audit.py` 汇总。`[code: scripts/audit_multimodal_transit.py docstring]`
- **不模拟的工程细节**：时刻表/班次间隔精确控制（只有运营时段与车辆数）、线路自动调度/信号优先、票价清分/换乘优惠、跨城市时刻协调、轨道牵引供电/限界/车辆段容量工程、船舶吃水/航道疏浚/泊位装卸效率定量、机场跑道/滑行道/空管、港口机械装卸效率精确模型（仅抽象为仓储/车辆/升级效果）。

---

## 7. 气候、季节、天气、温度与灾害

### 7.1 气候与季节模型

- **气候类型**：地图有 Temperate / Continental / Polar 三类基础气候（各自温度范围、降水、季节差异不同）；地图编辑器可复制并自定义 Climate 预制体：纬度/经度（影响日照与昼夜长度）、最大太阳高度角、冻结温度（降水≤该温度下雪）、天气预设（云量从 Clear 到 Stormy）、任意数量季节（实例：1 季/2 季干湿/4 季/6 季，季节可渐变混合）、每季平均温度/昼夜温差/云量/降水概率/强度/湍流/Aurora/随机种子。`[kb: climate §Introduction][kb: map-creation-climate §Basics of Climates–Create a Custom Climate]`
- **基础时间**：基础地图通常四季；Wiki 称“每月一昼夜周期、每季三个月”（旧页措辞，实际昼夜长度随地图气候与季节变化）；地图编辑器允许自定义季节数量与非 4 季气候。`[kb: climate §Months and seasons][kb: map-creation-climate §Seasons]`

### 7.2 天气/温度/季节的模拟效果

| 因素 | 模拟效果 | 证据 |
|---|---|---|
| 温度 | 城市用电随温度变化：18–22°C 最低，偏离则增加，−18°C 以下或 58°C 以上可达 200%（Wiki 1.0 口径，版本敏感，仅作定性/快照） | `[kb: climate §Weather]` |
| 云量/日照 | 多云天气光伏发电 −25%；昼夜/季节影响太阳高度与夜间灯光；太阳最大高度可在地图设置限制 | `[kb: climate §Weather][kb: patch-1-5-x §1.5.4f1]` |
| 风 | 风驱动空气污染扩散稀释（随风向移动/稀释）；风电机组出力取决于选址与天气；地形 InfoView 可显示风速/风向；风/水流可视箭头二选一 | `[kb: pollution §Air pollution][kb: services §Electricity][enc: windpower][kb: patch-1-3-x §1.3.6f1]` |
| 雨 | 降雨减少空气污染；雨/雪/冷天市民与游客转向室内休闲（购物/娱乐），晴暖转向公园户外；水循环/地表径流属水模拟，游戏没有雨量-径流数值公开 | `[kb: pollution §Air pollution; kb: climate §Weather; citizens §Happiness/Leisure]` |
| 雪/寒冷 | 寒冷季节降雪覆盖地面/道路；Road Maintenance 的扫雪车清雪保路况；1.6.0 增加隐藏雪景视觉开关（明确不影响 gameplay simulation）；寒冷但不结冰时可发生冰雹（Hail Storm） | `[kb: climate §Months and seasons/Disasters][kb: patch-1-6-x §1.6.0f1]` |
| 季节 | 影响旅游吸引力/游客量；昼夜长短与太阳高度变化；不同地图半球季节时点相反；1.1.10f1 修复季节天气效果（舒适温度正效应、过冷/过热负效应） | `[kb: tourism §Attractiveness][kb: climate §Weather][kb: tourism §Bugs and Patches]` |
| 水体/地形 | 水模拟在 GPU 运行（流动/压力/地形交互）；玩家可改地形/水位/水流量；建筑被淹出现 Water damage / Flood alert，建筑受损；1.6.0 修复水相关视觉与自定义地图水设置保存 | `[kb-research: city-corner-series-1-8 §City Corner #4][kb: notifications §7][kb: patch-1-6-x §1.6.0f1]` |

### 7.3 自然灾害与应急

- **确认的灾害类型**：**Forest fire、Hail storm、Tornado**（基础版）；灾害可在新游戏/读档时开关。`[kb: climate §Natural disasters][enc: extremeweather]`
  - **Forest fire**：可在所有气候发生，风险受降水/温度影响（干燥更易）；烧毁森林资源、可蔓延至附近建筑；Firewatch Tower 降概率/响应时间；消防车可扑救靠近道路的林火，直升机可扑救无水路可达处；影响木材资源与救援负担。`[kb: climate §Disasters/Forest fire][enc: forestfires]`
  - **Hail storm**：冷但不结冰天气可能发生；损坏建筑但不摧毁，修复资金/资源来自居民（来自原本用于建筑维护/升级的收入），可造成交通事故，市民偏好室内。`[kb: climate §Hail storm]`
  - **Tornado**：最极端灾害；穿行时损伤/摧毁建筑、伤/亡市民、破坏车辆并引发交通拥塞/事故；需避难所与预警。`[kb: climate §Tornado]`
- **响应与避难**：市民自行前往紧急避难所或由 Evacuation Bus 接送；大型避难所有疏散巴士，按人口密度规划路线，优先学校、诊所、医院；避难所不可被灾害摧毁；满员时市民向灾害反方向逃离；EDWS 提前探测并减少已准备建筑的结构损坏；Event Journal 记录事件/时间/结果；消防/医疗/警察/道路维护按需响应；贸易与城市服务可能受阻。`[kb: climate §Natural disasters; enc: disastercontrol, extremeweather; service-buildings §Service buildings (Early Disaster Warning System/Emergency Shelter); citizens §Conditions]`
- **未确认/不存在**：**地震（Earthquake）**、**独立洪水灾害事件（Flood disaster）**、海啸、干旱、暴风雪作为灾害清单——本地语料未发现；仅有水模拟盈溢造成的 Water damage/Flood alert 与新手提示里的 floodwater；台风/飓风未出现。**不要把现实中常见灾害 automaticaly 写进手册**；如需引用须查官方当前补丁/实机。

### 7.4 可动桥（Bridges & Ports 资料片）

- 10 座可动桥：5 座开合桥（Drawbridge：2/4/6 车道、斜拉人行开合桥、人行上开桥 Bascule）与 5 座垂直升降桥（Liftbridge：高速+双铁路双层、双向铁路、双铁路、双有轨电车、双地铁）；另有 10 座固定式新桥（斜拉/悬索/拱/桁架等），部分可加公交/电车升级。`[kb: bridges-and-ports §New bridges][kb: patch-1-3-x §1.3.6f1][kb-research: bridges-developer-diary §Findings]`
- 可动桥在跨越 **Narrow Seaway**（或 seaway/boatway）时，有船接近会先停两端交通、清空桥上车辆/行人，再开桥/抬升，船过后复位恢复；开合期间陆路交通等待，可能比红灯长；桥型/位置适合通航水域处，否则选固定高桥或替代通道。`[enc: drawbridges, liftbridges][kb-research: bridges-developer-diary §Findings]`
- 未确认：开合触发距离/时长/清桥超时/应急车辆优先/船舶排队优先级未在语料给出；不得编造秒数。

### 7.5 气候/灾害可观测与不模拟

- **可观测**：天气/温度/季节/风向面板（Air Pollution / Weather InfoView、地形叠加风速风向和地表水流）、Event Journal、避难所可用量与损毁建筑 InfoView、`cs2_notifications` 灾害/火灾/水损通知、`cs2_notifications.countsByType`。**MCP 无温度/风向/季节/冬季峰值/光伏拆分字段** → `downwind_weather_temperature` 盲区；温度/事故系数与精确气候参数必须人工看面板。`[doc: docs/capability-truth-matrix.md §2.3]`
- **不模拟的工程细节**：气候模式/全球变暖、温室气体清单与碳交易、洪水频率/重现期与淹没水深流速、地震危险性/抗震设防、风工程风洞、坡面水文/泥沙/河床演变、林火蔓延物理模型与可燃物含水率、龙卷风 EF 分级破坏、疏散秒级模拟。

---

## 8. 横向反馈：人口、教育、就业、福祉、健康、无家可归、犯罪、水电气垃圾

### 8.1 反馈链总表

| 驱动/环节 | 实际模拟的因果链（含版本） | 证据 |
|---|---|---|
| 人口与年龄 | 四阶段：Children（不工作、健康加成、有小学学位即上学）、Teens（健康加成、可工作但多继续上学、选最便宜路线）、Adults（可工作/进修、选最快路线）、Seniors（不工作、健康上限下降直至死亡、不可再教育、选最舒适路线）；年龄结构可在 Population 面板与 `cs2_labor.ageStructure` 查看；1.6.2 新成人延迟搬出父母家直到能负担住房；1.1.5 青少年/成人返校、死亡曲线平滑（旧存档可能有死亡潮）；1.5.4 按一天分布计算死亡、Easy 模式可老死。 | `[kb: citizens §Age][kb: patch-1-6-x §1.6.2f1][kb: patch-1-5-x §1.5.4f1][doc: docs/capability-truth-matrix.md §1]` |
| 幸福度、福祉、健康 | **Happiness = Well-being + Health** 的综合；幸福度因素表：教育服务、Leisure 时间/可及、娱乐、医疗覆盖/可靠、邮政、互联网、噪声污染、财富、住房大小、税率等；Well-being 受电/水/污水、垃圾、三污、服务覆盖、犯罪、休闲/消耗/住房适配/邮件/电信影响；Health 受医疗、污染、垃圾、疾病/伤势影响；健康低→易病/“Weak”/死亡；福祉低→“Malcontent/Unwell”且可能犯罪。 | `[kb: citizens §Happiness/Health][kb-research: city-services-developer-diary §Findings]` |
| 教育→就业→公司效率 | 5 级教育；学校毕业生 +1 级；毕业概率受图书馆/升级/研究设施影响；公司/市政岗位按教育等级分层；教育错配造成岗位空缺→效率/产出下降；高等级公司更需高教育；员工快乐/健康影响公司效率；研究机构需高教育并辅助毕业/资源利用/城市级修正。 | `[kb: citizens §Education/Employment; services §List of services/Education; enc: research]` |
| 就业/失业/薪资 | 公司及市政提供岗位；岗位分复杂度匹配教育；员工可做≤自身教育的岗位但按岗位等级计效率；薪资只按教育等级（1.3.3f1 快照见 §2.5）；失业超期→付不起房租→抱怨高租金→搬走；外联工人不纳入税收/人口、偏好本市工作。 | `[kb: citizens §Employment/Wages][kb: patch-1-1-x §1.1.5f1]` |
| 无家可归/住房 | 付不起租且无处可去者成为 Homeless，住在城市公园；弃置建筑可被无家可归者占用、逐渐坍塌；`cs2_labor` 有 homelessCitizens/homelessnessRate；1.1.5 家庭无成年人会搬走、富裕家庭偏好高价好服务区、贫困家庭偏好低房租宽容区、按可支配收入算需求。 | `[kb: citizens §Conditions][kb: zoning §Land value][kb: patch-1-1-x §1.1.5f1][doc: docs/capability-truth-matrix.md §1]` |
| 低保/犯罪→警务 | 低收入/低福祉/失业提高成为罪犯概率；按目标建筑 crime probability 比较选目标；作案耗时→警报→警察延迟派车→赶上则逮捕→拘留→部分判刑入狱/外联服刑→释放重置身份；监狱降低犯罪；Gated Community、Pre-Release Programs、城市规模等影响；1.4.2 把监狱本地减罪效果从绝对值改为相对值。 | `[kb: citizens §Criminals][kb: services §List of services/Police][kb: patch-1-4-x §1.4.2f1]` |
| 电力/水/污水/垃圾→健康/公司 | 断电/断水/污水外溢/垃圾堆积降低福祉与健康、公司效率下降甚至破产；垃圾长期堆积产生地面/空气污染；脏水/污染水使全城健康下降；缺水/污水倒灌触发污水问题；高级服务（医疗/消防/教育/垃圾/邮政/电信）通过覆盖与效率反哺健康/福祉/公司产出。 | `[kb: services §List of services; citizens §Health; pollution §Ground/Air/Water pollution; kb-research: city-services-developer-diary §Findings]` |
| 污染/噪声→健康/地价/资源 | 地面污染降低居民健康、杀死树木、毁灭沃土、污染地下水与水体；空气污染随风扩散、居住区健康受损、降雨减轻；水污染随水流稀释、取水口受害；噪声降低居民福祉（交通/工业/商业/风机/道路）；污染区地价受压；资源开采/工业反过来影响环境。 | `[kb: pollution §Introduction–Noise pollution][kb: zoning §Land value][kb: natural-resources §Depletion]` |
| 交通/休闲/旅游→经济与福祉 | 基建/公交可达提高就业/购物/休闲选择；停车可用性与费用进入方式/路径选择；拥堵降低服务响应并影响效率；旅游吸引力带动酒店/商业/就业但可能推高地价与景点周边犯罪（City Promotion 明确增加景点周围犯罪）；公园/休闲提升福祉与地价。 | `[repo: cs2-traffic-mechanics.md §4–7; kb: policies §City policies; kb: tourism; services §List of services/Parks & recreation]` |
| 需求与人口增长回路 | 新居民迁入→住房需求；就业/商业/工业/办公互需；空置房降低住宅需求；1.1.5/1.6.2 调整家庭/公司生成与需求算法；1.6.2 住宅需求按城市规模修正；商业需求按商店平均库存与消耗；1.7 商业需求因家庭转向办公品消费而下降的问题修正。 | `[kb: zoning §Demand][kb-research: economy-2-0-developer-diaries §Findings][kb: patch-1-6-x §1.6.2f1][kb: patch-1-7 §Base Game Changes]` |

### 8.2 关键盲区与人工核对

- MCP 直读/可算：`cs2_city_overview`（人口、平均幸福/健康、金钱、XP、日期）、`cs2_labor`（就业/失业率、无家可归数/率、岗位按教育、年龄结构）、`cs2_city_services`（电水垃圾流量）、`cs2_statistics`（含 CrimeRate 时序）、`cs2_demand`。
- 盲区（必须人工盯面板）：`births_deaths_counts`、`wellbeing_factor_breakdown`、`company_rent_profit_complaints`、`education_capacity_enrollment`、`building_occupancy_households`、`service_actual_coverage_capacity`、`import_dependence_exact_share` 等（完整 24 项见 §12）。`[doc: docs/capability-truth-matrix.md §2.3]`
- **注意**：AMA 指出存在“代理级结果 vs 城市级需求修正”不完全一致（如高税让公司亏损但全局 demand 修正仍维持需求）；不能把单个总指标直接当成所有代理行为的充分解释。`[kb-research: iceflake-studios-reddit-ama §Agent simulation and performance]`

---

## 9. 附属机制

### 9.1 地图格与解锁（Map Tiles）

- 每张地图为 21×21 网格（Wiki 称 441 格、每格约 0.4 km²；首 9 格已购；距离/成本系数标注 needs verification，勿引用为当前硬规则）；购新格需金钱 + Expansion Permits（每次里程碑给许可）；新格无需与已有格相连（Wiki 口径）；购格成本随已购格数、可建面积、资源含量等变化；前 9 起始格免维护费，其余格按购价×递增比例（2024 开发者日志：比例由 5% 升向 25%，适用于已购计费格；后续补丁/平衡可能变化，以实机 `cs2_tiles_info.upkeepEnabled/upkeepCostMultiplier` 与面板为准）。`[kb: progression §Map Tiles][kb-research: tile-upkeep-explained §Findings][enc: maptiles][kb: patch-1-1-x §1.1.5f1]`
- 地图设置可开启 “Unlock all map tiles”，同时禁用成就与地图格维护费（tile upkeep）。`[kb-research: tile-upkeep-explained §Findings][kb: patch-1-1-x §1.1.5f1]`
- MCP：`cs2_tiles_info`（totalTiles, ownedTiles, availableToPurchase, upkeepEnabled, upkeepCostMultiplier）、`cs2_list_map_tiles`（totalTiles, ownedTiles, permitsRemaining, moreMilestonesGrantPermits, money, tiles[]）；`scripts/source_contract.py` 中对应指标 `map_tiles_and_money`（供 `run_audit.py` 等读取）。注意 `FULL_REQUIRED_BLOCKS` 的 19 个 full 快照必需块**不含独立 tiles 块**，地图格数据需单独调用或补证，不得因 full 快照通过就假定有完整 tiles 证据。`[doc: docs/capability-truth-matrix.md §1/§3][code: scripts/source_contract.py]`

### 9.2 里程碑、开发树与解锁

- **里程碑**：按 XP 累计升级（XP 来自人口、幸福度、建造道路/建筑/连接等）；Wiki 列 20 个里程碑（Tiny Village → Megalopolis，旧页/1.1.5 口径）；每级奖励金钱、开发点、扩张许可，并提高贷款上限；解锁服务/区划/政策/功能；1.1.5 大幅下调各里程碑现金奖励（如第 1 个 ₡600,000→₡25,000，后续见原文表）。1.7 里程碑 6、7 各多给 1 开发点。`[kb: progression §Milestones][kb: patch-1-1-x §1.1.5f1][kb: patch-1-7 §New Paid Content]`
- **开发树**：每个城市服务一棵树；节点分层 T1=1 点、T2=2 点、T3=4 点、T4=8 点；T1 基础节点随里程碑自动解锁；分支可跨节点购买而不必全清；部分服务（公交、出租）随里程碑解锁，其他交通方式靠交通开发树；开发点仅来自里程碑。`[kb: progression §Development][kb: transportation §Introduction][enc: developmenttree]`
- **解锁的现实**：从 1.1.5 起部分专门化工业默认解锁（Livestock、Stone、Grain、Forestry），后续里程碑再开其他（Vegetable、Coal、Textile Fiber、Ore、Oil 等）；Beach Properties 2024-04-25 起免费并入基础版；DLC 建筑/地图/政策只在拥有对应包时出现/可用（如 Ferry、Park District、公园政策等）。`[kb: progression §Changes in Version 1.1.5f1][kb: beach-properties][kb: patch-1-7 §New Paid Content]`

### 9.3 寻路、模拟性能与 Agent

- **架构与瓶颈**：Unity 2022.3 + 大量定制的 HDRP、DOTS/ECS；水模拟在 GPU；CPU 主要瓶颈是 **pathfinding**（路径请求数量与搜索范围）和人口规模，人口增大时模拟速度下降（视硬件与玩家容忍度），**没有有意设置的硬性人口上限**；AMA 明确不会把交通改成统计抽象，仍保留代理模拟；一些背景属性更新频率低；存在城市级需求修正与代理结果不一致的混合层。`[kb-research: iceflake-studios-reddit-ama §Engine and rendering constraints/Agent simulation and performance][kb-research: city-corner-series-1-8 §City Corner #4]`
- **寻路状态更新**：四维代价 Time/Comfort/Money/Behavior；1.6.0 起按出行类型（work/school/shopping/leisure）限制寻路范围，无可行路径时：迁出者直接移出地图、工人丢工作、休闲者先在家等待再试（已知学生长距离步行遗留问题）；1.6.0 修理购物只选库存最多店忽略距离的 bug；1.5.9 减少 U 形掉头、更早选转向车道（官方澄清只是减少非消除）；1.6.0 再调合法/非法 U 形掉头成本；自行车 1.4.2 因性能原因不加入四方式同台比较，而先判断家庭车辆可用性；1.6.2 降低家庭重找住房频率。`[kb: patch-1-6-x §1.6.0f1][kb: patch-1-5-x §1.5.9f1][kb-research: lets-talk-transit-and-traffic §Findings][kb-research: everything-new-bike-patch-tutorial §Findings][kb-research: city-corner-series-1-8 §City Corner #8]`
- **可观测**：`cs2_game_state.simulation{paused, selectedSpeed, effectiveSpeed, frameIndex, gameDateTime, forcedPause}`；暂停与 3 档速度（`enc: simulationpauseandspeed`）；`cs2_wait_simulation`；`cs2_benchmark` 不是 MCP 工具但游戏内 Benchmark（1.5.7 主菜单/启动参数）可测 CPU/GPU/FPS；`scripts/forecast_trends.py`、`audit_road_hierarchy.py` 等提供工程侧路径/拓扑分析，但 CPU 算力阈值（如“20 万+人口红线”）是规划院 T1/T4 工具规则，**不是游戏引擎常量**。`[doc: docs/manual/INDEX.md][doc: docs/standards/TAXONOMY_REVIEW.md §2][code: scripts/source_contract.py]`
- **不模拟/未确认**：无 `agent 总数/路径请求队列/模拟帧耗时` 的 MCP 字段；不要用 fps 或人口推算声称游戏上限；精确游民/车辆 agent 计算模型与性能公式未公开。

### 9.4 外部连接（Outside Connections）与服务贸易

- **类型**：公路（在可玩区边缘修高速即自动生成外联点）、铁路（双线/单线/两线轨道到边界）、海运（Narrow/Medium/Wide Seaway 到边界，港口需航道水深与桥高注意）、航空（放置 Airplane Outside Connection 资产，至少两个以生成航线）、高压电（高压线到边界，经 Transformer Station 接入）、水/污水管（管道接到地图边界）。地图创建可预置外联；地图至少自带一条公路外联。`[kb: map-creation-outside-connections §Adding Outside Connections/Connecting Networks][enc: mapconnections, outsideconnections, importingandexportingofbasicutilities][kb: services §Service trade]`
- **功能**：新居民/游客/通勤者进出；货物进出口（卡车/火车/船/飞机）；电力、水、污水进出口/交易（盈余自动卖、需求增时少卖）；服务进出口：基础版/旧 Wiki 列 Electricity、Water & Sewage、Road Maintenance、Healthcare、Garbage Management、Fire & Rescue、Police、Education；1.1.5 起外联派救护车/灵车/消防车/警车/垃圾车受 `Import City Services` 政策控制，关闭则外联不派服务车；费用随人口规模计；教育可外联就读（可能搬走）。`[kb: services §Service trade][enc: trading][kb: patch-1-1-x §1.1.5f1][kb-research: economy-2-0-developer-diaries §Findings]`
- **Outside Connections InfoView**：进出口图表 + 每个外联连接图标；地图上的 abstract external city 不是逐一模拟的邻城（AMA 口径）。`[kb: info-views §Outside Connections][kb-research: iceflake-studios-reddit-ama §Findings]`

### 9.5 维护费（Upkeep）

- 所有建筑/道路/升级均有月度 Upkeep（见各建筑表）；服务预算 50%–150% 影响效率与容量；道路维护库/公园维护库派车；地图格维护费（1.1.5 起，已启用时计入 Expenses，Statistics 面板包含）；外联服务进口费；贷款月供；公园 District upkeep 由面积与地价决定（1.7 DLC）。`[kb: services §Budget][kb: patch-1-1-x §1.1.5f1][kb: patch-1-3-x §1.3.3f1][kb: patch-1-7 §New Paid Content]`
- MCP 可观测：`cs2_budget` expenses 分项、`cs2_service_budgets`（services[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}]）、`cs2_tiles_info`；**盲区**：`maintenance_cost_exact`（精确维护费需人工看预算/建筑面板；脚本估算仅为代理）。`[doc: docs/capability-truth-matrix.md §1/§2.3]`

### 9.6 Mod 与 DLC/内容包差异

- **Mod**：官方提供 Paradox Mods、资产编辑器、地图编辑器、代码 mod 支持与工具链（1.1.0 起）；mod 可改资产/地图/脚本/UI，**本清单不以 mod 行为作为 CS2 原生证据**。官方会吸收 mod 灵感（重着色、区划开关等），但不等同 mod 全部行为；UI 框架/SDK 升级曾要求代码 mod 重编（1.5.7、1.6.2 等）。`[kb: patch-1-1-x §1.1.0f1][kb: patch-1-5-x §1.5.7f1][kb: patch-1-6-x §1.6.2f1][kb-research: iceflake-studios-reddit-ama §Mods and the base game]`
- **DLC/内容包分级**（`[kb: downloadable-content]`、`[kb: region-packs]`）：
  - **Expansion Pack（改变玩法机制）**：
    - **Bridges & Ports（2025-10-29）**：渡轮、模块化港口/客运码头/Intermodal Train Terminal、10 可动桥+10 固定桥、码头/突堤、渔业（捕捞/开放水域养殖/内陆养殖）、海上石油（Hub/平台/油轮/管线/储罐）、灯塔/公园/休闲码头、滨水商业区、5 张新地图。1.3.3 部分码头/桥提前免费进入基础版；1.4.2 修复 Ferry Terminal 崩溃、1.5.7 修复港口进口/邮件寻路。
    - **Park Adventures（2026-12-02，1.7.0f1）**：Park District、公园门票/预算/员工/维护/评分/升级/26 政策、5 类休闲、96 新建筑、12 动物、游乐设施、Environment Needs、5 张地图等（见 §5.2）。
    - **City Vacations（计划 2027 Q2，未发售）**：不得写入当前机制。
  - **Content Creator Pack（CCP，多为资产+少量新建筑/区划变体，使用既有系统）**：Modern Architecture（21 服务建筑）、Urban Promenades（5 服务建筑+混合住宅成长区 27 设计）——2024-12-02；Leisure Venues（7 公园+23 签名建筑）、Mediterranean Heritage（4 服务+4 签名+地中海中层住宅）、Dragon Gate（低密中式商业区+高中+酒店/公园）——2025-03-18；Supply Chains（27 签名建筑+9 升级，按生产进度解锁）、Skyscrapers（15 签名+2 服务+23 升级，最高 600 m）——2025-12-03；City Stations（22 服务建筑+20 升级+14 props，含交通枢纽/天桥/公园广场）、Office Evolution（高密办公成长区+3 签名）——2026-03-18；First Response（15 消防/警察/急救服务建筑）、Modern Suburbs（低密联排/混合联排+服务建筑）——计划 2027 Q1（未发售）。`[kb: downloadable-content §Content Creator Packs][kb: city-stations][kb: skyscrapers][kb: leisure-venues §Features][kb: mediterranean-heritage §Introduction][kb: dragon-gate §Introduction]`
  - **Cosmetic/Asset Pack**：Landmark Buildings（预购 9 地标+坦佩雷地图）、San Francisco Set（首购/终极版：金门大桥、旧金山地图、Muscle Car Garage 等）、Beach Properties（2024-03-25 资产包，2024-04-25 起免费并入基础版：滨水住宅区+6 签名建筑）、Downtown Market Set（2026-09-15，Expansion Pass 2 专属：集装箱商业 hub+餐车+翡翠河口地图）。这些以资产/地图/建筑为主，不应当作新机制；Landmarks 非基础版。`[kb: downloadable-content §Cosmetic][kb: landmark-buildings][kb: beach-properties]`
  - **Region Packs（Paradox Mods 区域包）**：France、Germany、UK、Japan、Eastern Europe、China、USA Southwest、USA Northeast、Netherlands（2024-10-28 至 2025-09-30）——区域风格成长建筑、部分服务/签名建筑、主题资产；属区域/主题资产，不应作为机制差异（本地语料未标注价格）。`[kb: region-packs §Regions]`

---

## 10. 旧 10 册 vs 新 15 册主责映射表

### 10.1 新 15 册主责（单一主责、与 `docs/manual/INDEX.md` 一致）

| 新册 | 专职 Agent | 主责模拟系统 | 主要承接旧册 |
|---|---|---|---|
| 01 路网、高速与高架 | road-network-agent | 路网骨架/等级/几何、高速/高架/地下环道、匝道/交织、Z 轴分层、曲线几何、桥隧几何 | 旧 01（几何/骨架部分） |
| 02 轨道交通与公交 | transit-rail-agent | 公交、出租、电车、地铁、客运火车、换乘枢纽、TOD、票价/频率 | 旧 02 |
| 03 慢行与停车 | active-parking-agent | 步行/自行车/超级街区/过街、路内停车、P+R、寻泊、15 分钟慢行可达 | 旧 03（部分 15 分钟接口归 05/08） |
| 04 陆路货运与铁路物流 | freight-logistics-agent | 货车/货运铁路/物流园区/仓储/重卡禁行/多式联运陆侧（港口/机场本体归 14） | 旧 04（陆侧部分） |
| 05 用地、住房与增长 | landuse-housing-agent | 区划类型密度/地价/租金/住房阶梯/无家可归/生活圈配建/TIA/增长时序 | 旧 05；旧 10 的区划工具/政策；旧 06 的租金/地价部分 |
| 06 经济、财政与预算 | economy-fiscal-agent | 预算/OPEX/CAPEX/税费/服务费/补贴/贷款/票价/公司经济/就业/需求/地价税概念 | 旧 06（财政与公司部分）；旧 10 的财政政策 |
| 07 能源与市政生命线 | utilities-grid-agent | 电力、给排水、污水、垃圾、邮政、电信、卫星站、市政冗余/养护 | 旧 07 |
| 08 教育、科研、医疗与福祉 | public-services-agent | 教育/科研、医疗/殡葬、福祉/幸福度、健康/无家可归、15 分钟公共服务覆盖、公园休闲公共覆盖、人口结构 | 旧 08；旧 09 的健康/福祉接口；旧 03 的 15 分钟设施接口；旧 06 的人口部分 |
| 09 生态、气候与防灾韧性 | eco-resilience-agent | 空气/水/土/噪声污染、蓝绿/通风、气候/季节、自然灾害风险与空间韧性、水坝/海岸/地形 | 旧 09 |
| 10 城市设计、治理与平台性能 | urban-design-perf-agent | 横向：滨水/天际线人类 T0、设计审查、政策组合跨册复核、20 万+ CPU/寻路算力红线 | 旧 10（保留横向职责，剥离专属政策/地标/财政） |
| 11 产业、资源与供应链 | industry-resources-agent | 专门化工业/农林矿油渔、资源枯竭、加工制造/供应链、进出口、工业就业/污染边界 | 旧 06（产业/供应链/资源部分） |
| 12 旅游、休闲与吸引力 | tourism-leisure-agent | 旅游吸引力、酒店/Lodging、景点/地标、休闲目的地、Park Adventures、承载力/地价外溢 | 旧 06（旅游/Park Adventures 部分）；旧 10（地标旅游部分） |
| 13 公共安全与应急 | public-safety-agent | 警察/犯罪/行政、消防与救援、应急避难/响应覆盖、公共安全公平 | 旧 08（警察/消防/应急部分）；旧 09（应急响应接口） |
| 14 航空与水运 | aviation-maritime-agent | 机场/客运货运飞机、轮渡/客船/货船/油轮、港口/航道/滨水噪声与安全 | 旧 02/04/10 中散落的机场/港口/水运部分 |
| 15 交通组织、信号与车道 | traffic-control-agent | 路口控制/信号灯/停牌/让行、车道/单行/限速、事故与道路养护、寻路行为、应急车辆通道 | 旧 01（交通组织/信号/车道部分） |

### 10.2 旧 10 册拆分/去向与诊断（依据 `docs/standards/TAXONOMY_REVIEW.md §1–2`）

| 旧册（旧 INDEX 标题） | 原范围/问题（TAXONOMY_REVIEW 诊断） | 新主责去向 | 边界说明 |
|---|---|---|---|
| 旧 01 高速与路网 / 四级路网 | 路网几何与交通组织/信号/车道混在一起；信号、车道、限速、事故、养护、寻路无独立归属 | **01**（几何/骨架/立体/曲线） + **15**（信号/车道/限速/事故/养护/寻路） | 01 管“建什么路/在哪建”，15 管“路怎么用/灯怎么控/车道怎么配” |
| 旧 02 轨交与公交 | 以轨道+常规公交为主；机场/客运飞机、轮渡/客船散落旧 02/04/10 | **02**（公交/出租/电车/地铁/客运火车/枢纽/TOD） + **14**（机场/客运飞机/轮渡/客船/港口） | 04 保留货运铁路/陆侧物流；14 管空海门户本体及集疏运接口 |
| 旧 03 慢行与停车 | 基本对应慢行+停车；15 分钟生活圈/设施覆盖与 05/08 边界未清 | **03**（慢行/自行车/超级街区/停车/P+R/寻泊） + **05/08**（生活圈/TIA/公共服务覆盖） | 自行车政策（1.4.2）归 03 运营侧，与 15 的交通控制区分；设施覆盖主责 08/05 |
| 旧 04 客货分离与港口 | 标题含港口，实际港口/海运/空运无统一主责；陆路货运与港口混编 | **04**（陆路货运/货运铁路/物流园/重卡禁行/陆侧集疏运） + **14**（机场/港口/船舶/飞机本体） | 14 提空海岸线与噪声约束；04 提陆侧货运走廊与枢纽衔接 |
| 旧 05 用地住房与增长 | 用地、住房、地价、TIA 混合；区划工具需与 06/10 划清 | **05**（区划/住房/地价/租金/无家可归/TIA/增长） | 区划政策工具主责 05；06 管税费/预算；10 做跨册政策组合复核 |
| 旧 06 经济财政与产业供应链 | 超载：财政+供应链+资源枯竭+旅游+Park Adventures | **06**（预算/税费/服务费/贷款/公司经济/就业/需求） + **11**（产业/资源/供应链/进出口） + **12**（旅游/酒店/休闲/Park Adventures） | 地价/租金联动 05；公用事业费与预算联动 07；06 不再包揽产业与旅游 |
| 旧 07 能源与市政生命线 | 电力/给排水/垃圾/邮政/电信；与 09 污染、06 财政接口需固定 | **07**（电力/给排水/污水/垃圾/邮政/电信/市政冗余养护） | 垃圾/污水/电厂二次污染与源头缓冲联审 09；预算/费率联审 06；资源取水联审 11 |
| 旧 08 人力资本与公共服务 | 教育/福祉/15 分钟+低保→犯罪+消防/医疗提及；公共安全无独立主责 | **08**（教育/科研/医疗/殡葬/福祉/健康/无家可归/公园公共覆盖/人口） + **13**（警察/犯罪/行政/消防/救援/应急响应） | 09 管灾害/污染风险源与空间韧性；13 管应急响应设施/避难/救援；08 管医疗/福祉结果 |
| 旧 09 生态与韧性 | 噪声/污染/蓝绿+防灾+动态水文；与 13 应急、11 资源环境重叠 | **09**（污染/蓝绿/气候/灾害风险源/空间韧性/水坝海岸地形） + **13**（避难/应急响应服务） + **11**（资源环境边界） | 09 回答“灾害从哪里来/往哪避”；13 回答“人/队/设施怎么响应”；11 回答资源开采/枯竭/污染边界 |
| 旧 10 形态政策与算力 | 最杂：滨水/天际线+人类审批+区划政策+地标旅游+CPU 算力；不是单一模拟系统 | **10**（跨领域设计治理/人类 T0 审批/政策组合复核/性能红线） + **05**（区划政策） + **06**（财政政策） + **12**（地标/旅游） + **07/15**（性能/交通组织） | 10 只保留横向治理与平台性能约束，不再独占专属机制 |

### 10.3 关键边界裁定（写入各分册时引用）

- **01 vs 15**：Roads/Road graph 共用，但 01 负责线形/等级/立体/几何/桥隧；15 负责路口控制、车道/单行、限速政策、事故养护与寻路。`[doc: docs/standards/TAXONOMY_REVIEW.md §2]`
- **04 vs 14**：04 陆路货运与货运铁路；14 机场/港口/船舶/飞机本体、空海岸线/噪声；陆侧集疏运由 14 提需求、04 落实走廊。`[doc: docs/standards/TAXONOMY_REVIEW.md §2]`
- **05 vs 06 vs 10**：05 区划/土地/住房；06 税费/预算/贷款/公司经济；10 只做跨册设计治理、政策组合复核、性能红线，不重复设硬阈值。`[doc: docs/standards/TAXONOMY_REVIEW.md §2]`
- **08 vs 13 vs 09**：09 灾害/污染风险与空间韧性；13 公共安全/消防/应急响应/避难设施；08 教育/医疗/福祉/健康结果。`[doc: docs/standards/TAXONOMY_REVIEW.md §2]`
- **11 vs 12**：11 生产/资源/供应链；12 旅游/酒店/景点/休闲消费/Park Adventures；公园公共覆盖/福祉归 08。`[doc: docs/standards/TAXONOMY_REVIEW.md §2]`
- **15 真实能力边界**：只写“信号灯开关/路口控制模式、道路附件禁转/停牌/斑马线、道路类型与车道配置、单行/反向、环岛/让行、限速政策、事故/养护、寻路行为”；原版无逐路口配时/相位/绿波 UI 的，不写为可执行步骤，标 `[未确认/excluded_non_cs2]`。`[repo: docs/research/cs2-traffic-mechanics.md §0/§10.2]`

---

## 11. CS2 不模拟清单（不得进入 manual）

> 规则：下列内容不得写入手册作为 CS2 游戏机制/硬阈值；如需保留，只能标 `excluded_non_cs2` / `参考概念`，或映射为“游戏内代理字段/工具 T4 阈值”并说明证据边界。依据：`docs/manual/INDEX.md` 开篇铁律、`docs/standards/COLLATION_RULES.md §7`、`docs/research/cs2-traffic-mechanics.md §9`、`docs/capability-truth-matrix.md §2.3`、语料缺失证据。

| 领域 | 明确不模拟/不得入库的条目 | 游戏内实际代理/可写替代 | 证据 |
|---|---|---|---|
| 道路工程 | 路面结构层/沥青配比/压实度/路基承载力/弯沉、隧道通风消防、桥梁结构计算/荷载等级/净空美学细节、道路排水、施工工期/工序 | 道路资产等级/车道数/限速档、路况衰减→维护车→事故/车速；桥型/可动桥/净空以游戏资产为准 | `[kb: services §List of services/Roads][repo: cs2-traffic-mechanics.md §3/§6/§9]` |
| 交通工程 | v/c、服务水平 LOS、HCM 延误、排队长度米、车道级信号配时/相位/绿波、任意逐路段限速值、逐车道手绘转向箭头、公交/电车信号优先、时刻表/运营图 | flowPercent/volume/bottlenecks（源码直读）；锁定 CS2MCP 路口 lights/nolights/stop/default；附件禁转/停牌/斑马线；道路资产限速/政策；线路车辆数/运营时段 | `[doc: docs/capability-truth-matrix.md §2.3][kb: roads][repo: cs2-traffic-mechanics.md §2/§3/§5/§11]` |
| 给排水/环境工程 | 管径/埋深/管材/水力坡降/泵扬程曲线、水处理工艺与化学指标（浊度/COD/氨氮）、水库调蓄曲线、漏损率、雨污分流/CSO 工程、水压 | 取水/污染/水流方向/水处理回用/污水外排与污染扩散；InfoView 与 `cs2_city_services.water` | `[kb: pollution §Water pollution][kb: natural-resources §Groundwater][doc: docs/capability-truth-matrix.md §2.3]` |
| 电力工程 | 电压等级 kV、交流潮流/频率/无功/短路电流、导线截面/阻抗、变压器 MVA、继电保护/N-1 校验、发电煤耗/碳核算/LCOE | 电厂/变压器/电池、低高压网络、瓶颈（超容量）、MW 供需/贸易/电池 kWh；冬季峰值/光伏拆分等为人工面板盲区 | `[enc: electricitynetwork, electricitybottleneck][doc: docs/capability-truth-matrix.md §2.3]` |
| 结构与消防工程 | 耐火等级/防火分区/喷淋烟感、消防水压/流量/消火栓间距、消防车道净宽净高、火灾动力学、消防站辖区 km²/分钟响应 | 火灾风险、覆盖、消防车/直升机/瞭望塔、建筑损毁/伤亡/救援；消防站规划半径/间距为 T4 代理 | `[kb: services §List of services/Fire rescue][kb: roads sources][doc: docs/capability-truth-matrix.md §2.3]` |
| 医疗/公共卫生 | 医院科室/设备配置/床位周转率、ICD 疾病分类/流行病学模型、临床指南、急救分钟数、墓园工程规范 | 抽象健康/生病/受伤/死亡、医院/诊所容量、救护车/灵车、平均健康；覆盖半径为 T4 代理 | `[kb: citizens §Health][enc: medicalclinicsandhospitals, deathcare]` |
| 垃圾/环境化学 | 垃圾组分/热值、焚烧烟气二噁英/重金属/飞灰、填埋防渗/渗滤液、恶臭、分类法规、车辆路径优化算法 | 垃圾累积/处理容量、填埋容量、回收资源、设施污染范围、垃圾车行为 | `[kb: services §Garbage management][enc: garbagemanagement]` |
| 教育/科研评估 | 生师比、课程标准、考试成绩/排名、科研论文/专利/影响因子、校园建筑规范 | 5 级教育、学校容量/覆盖/毕业概率、教育对岗位/工资/效率/水电垃圾的影响、少量研究设施城市级修正 | `[kb: citizens §Education; enc: research; service-buildings §Service buildings]` |
| 财政/经济 | GDP/CPI/通胀/汇率、复式记账/资产负债表/折旧/资本预算/债券、累进个人所得税法定税率表、企业三表/股价/信用评级、投入产出精确系数、政府间财政转移支付 | 月收支分项、建筑 Cost/Upkeep、税率 −10%–30% 与负税率补贴、服务费、贷款额度/利息、公司盈亏/效率、租金公式、生产链/进出口 | `[kb: economy][kb: patch-1-1-x §1.1.5f1][enc: budget, taxation]` |
| 城市规划法定程序 | 控规/修详规审批、环评/交评法定程序与资质、用地分类国标编码、日照/消防规范强条本身（除非经转换卡转成游戏代理） | 区划类型/密度/主题、覆盖、服务半径/缓冲等 T4 工具规则，并标注为规划代理 | `[kb: zoning][doc: docs/standards/TAXONOMY_REVIEW.md §3][doc: docs/manual/INDEX.md]` |
| 旅游/景区/生态工程 | 景区最大承载量核定公式、游客问卷/心理承载力、A 级景区评定、绿化率/绿量/碳汇、生态需水量、景观视觉评价数学模型 | 吸引力/Tourist Appeal、游客/访客容量、Appeal、评分、维护与满意度；公园覆盖/Appeal 而非生态学计算 | `[kb: tourism][kb: patch-1-7][kb: services §Parks & recreation]` |
| 气候/水文/灾害工程 | 全球气候模式、GHG 清单/碳交易、洪水重现期/淹没水深/流速、地震危险性/抗震设计、台风/海啸、林火物理蔓延模型、龙卷 EF 分级、疏散秒级仿真、防洪堤/水库调度工程 | 三类气候/自定义气候、温度对用电定性、云→光伏 −25%、雪→清雪、天气→休闲、三类灾害事件/避难/预警/Event Journal、水模拟洪泛损伤 | `[kb: climate][kb: map-creation-climate][enc: extremeweather]` |
| 航空/水运工程 | 跑道长度/等级/滑行道/空管间隔、飞机性能、港口水工结构/泊位装卸效率方程、船舶吃水/稳性/航道疏浚、净空限高精确数值 | 机场/港口建筑等级、航线、泊位/大门规模、仓储容量、升级、陆侧接驳、movable bridge 开合、Simple 限高区（机场地块限制） | `[kb: transportation][kb: bridges-and-ports][enc: airports, ports]` |
| 生产/农业/采矿工程 | 作物轮作/土壤肥力化学模型、矿区储量分级（探明/控制）、3D 地质建模、油气井生产曲线/采收率、工厂工艺/安全规程、温室气体/废水排放标准 | 5 类资源网格（含水层/沃土/森林/矿石/石油）、消耗/回补率、污染影响、专门化工业区/加工链/供需价格/进出口、渔区/海上石油 DLC 设施 | `[kb: natural-resources][kb: map-creation-resources]` |
| 人口/社会统计硬指标 | 每十万人犯罪率、精确出生率/死亡率/迁移模型、年龄金字塔人口预测方程、贫困线/基尼系数、残障/就业保障统计 | 代理级年龄/教育/就业/无家可归/福祉/健康/犯罪事件与统计面板；`UNOBSERVABLE_MANUAL_CHECK` 标缺字段 | `[kb: citizens][kb-research: iceflake-studios-reddit-ama][doc: docs/capability-truth-matrix.md §2.3]` |
| 错把未发售/非基础内容当当前机制 | City Vacations（2027 Q2 计划）、First Response/Modern Suburbs（2027 Q1 计划）的功能；把 Landmarks（预购/Treasure Hunt）或 Beach Properties 旧付费状态当基础版现状；把 mod 特有控制当原版功能 | 明确标注 DLC/CCP/计划版本与依赖；基础版 vs 拥有 DLC 分路径写 | `[kb: downloadable-content][kb: city-vacations][kb: landmarks][kb: beach-properties]` |

---

## 12. 未确认、版本敏感与盲区清单

### 12.1 证据冲突/版本敏感项（手册引用前必须标注或复核）

| 项 | 现状/冲突 | 处理建议 |
|---|---|---|
| 旧 Wiki 核心页版本 | `services/economy/policies/zoning/climate/tourism` 等大量章节 last verified 1.0；1.1.5–1.7 改动需补丁/研究覆盖 | 引用具体机制时优先补丁页/研究；旧数值（服务费弹性、温度→耗电、交通需求等）只能作“Wiki 旧快照/机制示意”，不能当当前版本精确值 |
| 政策解锁里程碑/名称 | Wiki 政策表多处“Effect 名 vs 解锁文本”不一致（Taxi Minimum Fare/Taxi starting fee、Pre-Release Programs/harsh prison sentences、Roadside Parking Fee/Paid Parking、Heavy Traffic Ban/Heavy Ban）；里程碑为 1.0–1.1.5 口径 | 列原名/标签并列，先实机 `cs2_policies`/`cs2_district_policies` 核对；中文官方名未确认，不造中文名 |
| Park Adventures 26 条公园政策效果 | 仅名单公开；不知道各政策数值/互斥分组/解锁等级 | 只写“存在可解锁公园政策，部分互斥/全市效果”；逐条效果标 `[未确认]` |
| City Hall/Central Bank 效果 | `economy §Loans` 称 City Hall −1%、Central Bank −2% 利率；`services §Administration` 与 `service-buildings` 表称 Central Bank −50% Loan Interest 并改变进口/出口/升级成本等；文本互相矛盾 | 不写精确百分比；以当前建筑信息面板/实测为准 |
| 贷款利息/额度/里程碑奖励 | 借款上限 ₡100,000–₡26,100,000、月还款 2.3%–20% 等为旧 Wiki；1.1.5 大改里程碑奖励与维护费 | 只写存在贷款/可提前还款/上限随里程碑提高；数值标旧快照 |
| 地图格成本/维护公式 | Wiki 格价系数自带 needs verification；1.1.5 后的 5%→25% 来自 2024 开发者日志，后续可能调；MCP 只给 `upkeepCostMultiplier` | 写“按已购格数/面积/资源定价、前 9 格免维护、维护比例递增”；引用具体 % 标 2024 口径 |
| 交通标志/信号细节 | 2 车道能否强制设灯、Stop Sign 是全向还是逐进口、Highway rules 精确规则、无灯路口让行顺序、转向箭头算法、信号配时参数、Bus lane 准入车型、电车信号/混行 | 均 `[未确认]`；见 `docs/research/cs2-traffic-mechanics.md §11` 全表 |
| 专门化资源对应 | Stone Mining 在 `zoning` 文本称不需自然资源；Coal Mining 在表中归 Ore 资源；Rock 不是五种地图资源之一 | 实机看资源 overlay 与能否建区；表中明确 `Stone Mining/Coal Mining` 资源依赖为 `[未确认]` |
| 自然灾害清单 | 基础版确认 Forest fire/Hail storm/Tornado；无 Flood disaster event/地震/海啸等证据；`docs/manual/13` 草稿提到“洪水” | 删除/改写 manual 13 的“洪水灾害”表述或补证；水损/Flood alert 归水模拟，非灾害事件 |
| 地形/水文/Dam | Wiki 有 Hydroelectric Power Plant（dam 跨河利用水流）、地形/水编辑器、水损通知；无“水库调蓄/泄洪调度”专门机制 | 只写水电厂依赖水流/水坝地形与水体模拟；不写水库防洪调度 |
| 1.7 Tourist Appeal 改名 | 1.7 基础补丁称 Building and city Attractiveness 改名 Tourist Appeal；旧页/百科仍用 Attractiveness/City Attractiveness；部分政策（City Promotion）旧效果文仍写 attractiveness | 新写文本用“Tourist Appeal（旧称 Attractiveness）”，并保留旧词便于查 |
| 公司/就业数值 | 工资、补贴、税率弹性、里程碑门槛均随补丁调整；1.5.7/1.6.x 政策/需求修复频繁 | 数值标“1.3.3f1 快照”等版本；不作为长期硬阈值 |
| 1.7 后语料时效 | 本地 wiki 抽取到 2026-12-05（1.7.0f1），res 报告止于 2026-07-23；安装版 `Game.dll` 文件时间 2026-12-03、百科缓存无版本元数据；当前日期 2026-12-19 | 实机先核对 build/Locale/DLC；如版本更新按 `docs/upstream-sync-sop.md` 重审 |

### 12.2 MCP 24 项盲区（不得以 0 伪造正常；输出 `UNOBSERVABLE_MANUAL_CHECK`）

来源：`docs/capability-truth-matrix.md §2.3`、`scripts/source_contract.py`（`blind_total=24`）：

1. `game_economy_mode_unlock_all`（/state 无 unlimited_money/economy_mode/unlock_all → 人工看选项/难度）
2. `traffic_v_c_queue_lanes_speed`（无 v/c、排队米数、车道数、限速）
3. `zoning_landuse_polygons`（/city/zoning 仅格数，无多边形几何）
4. `pollution_source_inventory`（仅 gridmap 数值栅格，无污染源实体/类型/缓冲）
5. `downwind_weather_temperature`（无风向/温度/季节字段）
6. `winter_peak_solar_split`（无冬季峰值/光伏占比）
7. `substation_loads_hv_ring_40mw`（无变电站负载/高压环网/40MW 低压细节）
8. `water_intake_sewage_flow`（无取水口/排污口上下游与管网流向）
9. `garbage_processing_backlog`（只有 accumulationRate，无处理能力/积压）
10. `education_capacity_enrollment`（无学校容量/在校生）
11. `births_deaths_counts`（无出生/死亡数；labor 仅年龄结构）
12. `company_rent_profit_complaints`（无企业租金/利润/投诉直读）
13. `import_dependence_exact_share`（无精确进口依赖占比）
14. `wellbeing_factor_breakdown`（仅总平均幸福/健康）
15. `nonrenewable_remaining_depletion`（无不可再生剩余%/枯竭速度）
16. `aquifer_fertile_fishing_zones`（无含水层/沃土/渔区容量）
17. `leisure_venue_capacity_visitors`（无休闲容量/访客）
18. `transit_daily_riders_capacity`（usage 为瞬时；无日客流/运力历史）
19. `freight_flow_paths`（无货运路径/货流 OD）
20. `service_actual_coverage_capacity`（几何覆盖是间接推算，无实际容量/覆盖）
21. `maintenance_cost_exact`（费用为分类/估算，无精确维护费口径）
22. `infrastructure_skeleton_flags`（无高压环网/枢纽骨架等布尔字段）
23. `building_occupancy_households`（仅实体/prefab/坐标；无入住率/容量）
24. `highway_opening_exact_attributes`（道路端点几何，无精确开口属性/曲线）

另外：`/city/zoning/cells`、`/city/mapdata`、`/infoviews` 等桥接端点**未注册为 MCP 工具**，脚本不得假设可调用；只能由人看面板/截图或等待上游升级。`[doc: docs/capability-truth-matrix.md §1/§2.3/§3]`

### 12.3 工具阈值 ≠ 游戏常量

- `scripts/audit_city_systems.py`：冬季 uplift=1.25、备用电量≥20%、变电站 >85%/95% 黄红灯、POLLUTION_BUFFER（industry 400m、heavy_industry/pp 800m、landfill/incinerator 1000m 等）、NOISE_BUFFER、SCHOOL_RADIUS、TIA 阈值等均为规划院 T4 代理/规划红线，不是 CS2 内部参数。`[code: scripts/audit_city_systems.py 常量]`
- `scripts/check_service_coverage.py`：15 分钟设施半径（幼儿园 300m、小学 500m、中学 1000m、诊所 300m、医院 1000m、公园 300/500/1000m、公交 300/500m、地铁 800m 等）为规划 T4 代理，不是游戏字段。`[code: scripts/check_service_coverage.py docstring]`
- `scripts/audit_road_hierarchy.py`、`audit_multimodal_transit.py`、`find_buildable_zone.py`、`forecast_trends.py`、`city_growth_check.py`、`detect_game_mode.py`：其输入/阈值/半径/冷却窗口属仓库规划规则；引用时必须标“工具代理/T4”，不得写成游戏原生机制。`[code: scripts/*.py]`
- `docs/manual/10` 的“20 万+人口 CPU 红线”为规划院平台性能规则；AMA 明确游戏无有意人口上限，模拟速度随人口/硬件下降。`[kb-research: iceflake-studios-reddit-ama §Agent simulation and performance][doc: docs/manual/INDEX.md]`

---

## 13. 主要证据索引（便于回查）

### 13.1 关键 Wiki 页面（`cities2-kb` `cities2-docs`）

`services`、`economy`、`policies`、`zoning`、`natural-resources`、`pollution`、`climate`、`tourism`、`transportation`、`progression`、`development-tree`、`districts`、`residential`、`citizens`、`traffic`、`roads`、`post`、`landscaping`、`map-creation-*`、`map-creation-resources`、`map-creation-climate`、`map-creation-outside-connections`、`map-creation-water`、`map-creation-terrain`、`map-creation-editor-basics`、`service-buildings`、`info-views`、`signature-buildings`、`landmarks`、`theme`、`region-packs`、`downloadable-content`、`bridges-and-ports`、`supply-chains`、`park-adventures`、`leisure-venues`、`city-stations`、`city-vacations`、`skyscrapers`、`beach-properties`、`modern-architecture`、`urban-promenades`、`mediterranean-heritage`、`dragon-gate`、`landmark-buildings`、`san-francisco-set`、`downtown-market-set`、`patch-1-0-x` 至 `patch-1-7`。

### 13.2 关键研究（`cities2-kb` `cities2-research`）

`economy-2-0-developer-diaries`（2024-06）、`tile-upkeep-explained`（2024-06-28）、`city-services-developer-diary`（2023-07-17）、`economy-and-production-developer-diary`（2023-08-14）、`citizen-simulation-and-lifepath-developer-diary`（2023-08-28）、`everything-new-bike-patch-tutorial`（2025-11-19）、`bridges-developer-diary`（2025-10-14）、`quays-and-piers-developer-diary`（2025-06-11）、`how-to-use-new-modular-ports-and-ferries-tutorial`（2025-11-05）、`city-corner-series-1-8`（2026-01-29）、`iceflake-studios-reddit-ama`（2026-05-06）、`lets-talk-transit-and-traffic`（2026-05-27）、`spring-cleaning-livestreams`（2026-04-22）、`map-making-in-summer-solstice`（2026-06-10）、`city-stations-office-evolution-tutorial`（2026-03-18）、`skyscrapers-by-rev0-developer-diary`（2025-12-01）、`city-corner-series-9-11`（2026-07-23）等。

### 13.3 游戏内百科条目（`[enc: entry_id]`）

已在本清单引用或核对的条目：`administration, airpollution, airports, buses, buslines, busstops, cargoharbor, cargorouteoutsideconnections, cargotrainterminals, cityattractiveness, citypolicies, citystatistics, coalpower, crime, deathcare, disastercontrol, districtpolicies, drawbridges, electricitybottleneck, electricitynetwork, electricitysources, education, educationlevels, educationpaths, extremeweather, ferries, fireandrescue, fireengines, firesafety, fishingarea, fishingandopenwaterfishfarming, fishingroute, forestfires, garbagemanagement, groundwaterpumpingstation, happiness, healthcare, industryhubandarea, inlandfishfarming, landvalue, landfill, liftbridges, mapconnections, maptiles, medicalclinicsandhospitals, noisepollution, officezones, offshoreoildrilling, offshoreoildrillinghubandupgrades, oilharborpier, oiltankerroutetool, otherpowersources, outsideconnectionpoints, outsideconnections, parksandrecreation, passengerairlines, passengerrailwaylinetool, passengershiplinetool, passengershipoutsideconnections, policestations, pollution, population, ports, portfunctionality, postalservices, production, productionchain, publictransportation, research, residentialzones, resourceavailability, resources, sewage, sewageoutlet, ships, specializedindustry, subway, taxation, taxis, telecommunications, tourism, touristactivities, trading, trafficaccidents, trafficlights, trafficsigns, tramdirections, tramlines, tramstops, tramtracks, transformerstation, transportationoverview, waterpollution, waterpumpingstation, watersources, watertower, windpower, workplaceavailability, zonedensities, zonetypes, zoningtoolsandthemes`。

注意：该百科缓存中**没有独立 `climate` 条目**；`weatherandtime` 仅说明 Photo Mode 可调天气/时间，不作为模拟机制证据。完整 230 条见 `entries.jsonl`。

### 13.4 仓库契约与脚本

- `docs/capability-truth-matrix.md`、`scripts/source_contract.py`（READ_ONLY_TOOLS 45 / WRITE_TOOLS 38 / METRICS 81；`FULL_REQUIRED_BLOCKS` 19 块；盲区 24 项）。
- `scripts/audit_city_systems.py`、`city_growth_check.py`、`check_service_coverage.py`、`audit_multimodal_transit.py`、`audit_road_hierarchy.py`、`find_buildable_zone.py`、`forecast_trends.py`、`detect_game_mode.py`、`run_audit.py`、`validate_snapshot_schema.py`、`render_dashboard.py`。
- 交通细节与未确认清单：`docs/research/cs2-traffic-mechanics.md`。
- 主责与分类依据：`docs/manual/INDEX.md`、`docs/standards/TAXONOMY_REVIEW.md`、`docs/standards/COLLATION_RULES.md`、`docs/standards/CS2_CONVERSION_MAP.md`。

---

## 14. 实机核对与版本校准清单（离线封板不依赖；按优先级）

1. **实机校准版本**：确认当前游戏 build（`1.7.0f1` 及后续热修/DLC 拥有状态），对照 `cs2_policies`/`cs2_list_zones`/`cs2_service_budgets`/`cs2_get_taxes` 输出，补齐政策清单与“当前里程碑/费用/容量”。
2. **修正/补证 manual 13 的“洪水”**：若保留洪水，必须给出官方灾害事件证据；否则改为“水模拟 Water damage/Flood alert（非灾害事件）”并移出灾害清单。
3. **Park Adventures 逐条政策效果**：实际拥有 DLC 后在 Park District → Policies 面板逐条读取说明/数值，或等待官方百科/补丁。
4. **服务贸易/财政条目复核**：City Hall/Central Bank 冲突、贷款/利率、门票/停车费、建筑 Cost/Upkeep 平衡值；不要沿用旧 Wiki 数值作当前常量。
5. **清单中的 `[未确认]` 项**：Stone/Coal 资源依赖、机场/港口容量/仓储平衡值、Ferry 载客 100、可动桥开合规则/时长、Bus lane 准入、Tram 混行规则、公司利润/租金面板口径等，逐项实机只读复核或明确降级为“定性描述”。
6. **监测语料更新**：`cities2-kb` wiki 语料抽取到 2026-12-05、research 到 2026-07-23；若上游出现 1.7 后补丁/新报告，按 `docs/upstream-sync-sop.md` 同步并重审本清单。
