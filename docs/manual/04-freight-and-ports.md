# 04 客货分离与港口物流（freight-logistics-agent）

> 目标：工业/货运站/港口独立接入高速或专用货运通道，与居住/商业客流走廊物理隔离。
> 前置：先由主控锁定 `finite` / `unlimited` 经济模式并绑定 `save_id`/`run_id`/`synthetic`/`revision`；模式未锁定不得出建设类提案。1 格 = 8 m，最大可生长地块 6×6 格。 [工具: detect_game_mode.py][机制: cities2-kb]

## 1. 客货分离红线

- 工业区、货运火车站、货运港必须独立接入高速/快速路或专用货运干道；
  - 不得与居住/商业客流走廊共线穿越。
  - [国标: CJJ 37-2012][论文: Urban freight congestion 2011]

- 居住片区内部（尤其学校/医院 150 m 内）禁止货运穿行；
  - 货运穿行居住片区日车次 ≥50 即判 `FREIGHT_THROUGH_RESIDENTIAL` 红灯。
  - [工具: audit_multimodal_transit.py 默认 50]

- 工业区与居住区边界缓冲 ≥400 m（50 格）；
  - 重污染工业 ≥800 m（100 格），垃圾/焚烧/填埋 ≥1000 m（125 格），电厂 ≥800 m（100 格）；
  - 均置下风向。
  - [国标: GB 50137-2011][工具: audit_city_systems.py POLLUTION_BUFFER][本手册 09 分册]

- 货运主廊道：优先外环高速/铁路/水运；
  - 重卡只走快速路—货运专用主干路—货运站；
  - 不得穿越市中心核心区（高穿行度动脉禁止重卡）。
  - [论文: Urban freight 2011][论文: Last mile logistics 2018]

## 2. 货运铁路/港口/多式联运

- 货运火车站：独立于客运站，设于工业区/港口边缘，直接接铁路干线与高速/主干路；
  - 站场周围 500 m（63 格）内避免住宅/学校/医院（噪声+货车）。
  - [国标: GB/T 50546-2018][国标: GB 3096-2008]

- 模块化港口（Bridges & Ports）：多式联运铁路终端 + 辅助大门 + 货运分流；
  - 港口/码头布置在城市下游、下风向，距居住/取水口符合 09 分册；
  - 港区道路独立接入高速。
  - [机制: cities2-kb v1.7 Bridges & Ports][理念参考]

- 水运/铁路减压：大宗农林矿油/进出口货物优先铁路/水运，减少公路重卡；
  - 每 1 列货运列车/1 艘货轮替代的重卡流量应体现在货运 OD 中，目标外部公路货运占比 ≤50%。
  - [论文: Last mile logistics 2018]

- 货运末端：城市配送中心设于外环/高速出入口 1–2 km（125–250 格）内，用小型货车/电动车完成末端配送；
  - 避免重卡进入中心区。
  - [论文: Last mile logistics 2018]

## 3. 重卡禁行与政策联动（跨册）

- 在居住区/学校/医院/步行街周边设置重卡禁行政策（District 政策）；
  - 工业区与货运站周边不设禁行。
  - [机制: cities2-kb 区划政策]

- 重卡禁行区必须为用户提供替代货运走廊，否则会导致货运绕行/配送失败；
  - 启用前用 `audit_multimodal_transit.py` 确认无 `FREIGHT_THROUGH_RESIDENTIAL`。

- 与 06 分册联动：本土“农林矿油→加工→商业”闭环缩短货运半径；
  - 与 01 分册联动：货运主廊道避开 Top 高穿行度动脉。

## 4. 检查清单

1. 列出所有工业/货运站/港口出入口与高速连接点。
2. 标记货运穿行居住区的路段/流线（edge_id / flow_id）。
3. 货运站/港口与最近住宅/学校/医院距离（≥500 m）与下风向/下游核验。
4. 模块化港口是否启用铁路终端与辅助大门；重卡禁行区是否有替代路径。
5. 产出提案卡 ≤20 行：调整的货运廊道坐标、需禁行的 District 名称、需人工接管的港口外观/铁路接轨点 `[人工接管]`。

## 5. 边界条件与例外（港口/货运站/配送/禁行/退界与分区）

### 5.1 港口、货运站与多式联运边界

- 港口先决条件：地图必须有可通航水域与可用岸线；无水域/无水运外部连接时不得假设“港口可建”，改用货运铁路或公路货运站方案，并请人类市长在 2 个备选方案中拍板。 [机制: cities2-kb][人工接管]
- 货运港 `Cargo Harbor`：水岸放置，占位约 56×33 格，可升级铁路连接（Railway Connection）、货运吊机（Cargo Cranes）、仓储（Warehouses）；货船约 1000 吨/艘，卸货后产生大量配送货车出港，因此必须独立高速/快速路大门，禁止把港区出入口接进生活街坊或公交走廊。 [机制: cities2-kb Bridges & Ports]
- 货运火车站 `Cargo Train Terminal`：占位约 38×17 格，需铁路调车场与轨道接入，可升级仓储与加轨道；本质是“铁路—卡车”换装场，必须贴工业区/港区边缘，直接接铁路干线与货运干路；客运站与货运站分设，不共线。 [机制: cities2-kb][国标: GB/T 50546-2018]
- 既有“辅助大门/货运分流”表述是布局原则（客货/进出分流），不是原版必选升级件；实际可用升级以 `cs2_find_prefabs` 查得的 prefab 为准，缺项或需自定义外观时交人类手操 `[人工接管]`。 [理念参考][机制: cities2-kb]
- 港口/码头布置在城区与水体下游、主导风向下风向；取水口上游 500 m（63 格）及周边 200 m（25 格）禁止重污染工业、垃圾场、污水直排；滨水岸线外侧 50–100 m（6–13 格）为低密/公园/公共开放空间，不得贴岸建高密住宅或重工业。 [国标: GB 50137-2011][国标: GB 3096-2008][本手册 09/10 分册]
- 复杂港口外观、海岸线改造、填海、隧道/开启桥/非节点铁路接轨、地形平整不在 CS2MCP 自动施工范围，一律 `[人工接管]` + 人类市长 T0 审批 + 基准档。 [人工接管][机制: cities2-kb]

### 5.2 配送中心与末端配送边界

- 城市配送中心选址：外环高速/高速出入口 1–2 km（125–250 格）内、重卡禁行区之外、紧邻货运干路但不贴住宅/学校/医院；用小型货车完成末端配送，避免重卡进入中心区。 [论文: Last mile logistics 2018][国标: CJJ 37-2012]
- 原版没有独立“配送中心”必选 prefab；可用货运站/港口仓储升级、工业仓储分区或外环物流地块近似，具体可用资产先请 snapshot-analyst 用 `cs2_find_prefabs` 核对，缺失时方案标 `[人工接管]`，不得编造资产。 [机制: cities2-kb][人工接管]
- 外部公路货运占比目标 ≤50%；若现状 >50%，优先通过铁路/水运分流并由 02/06 复核，不得把外部公路重卡直接引进中心区。 [论文: Last mile logistics 2018][工具: audit_multimodal_transit.py]
- 0–5000 人冷启动阶段可用“外环/对外高速出入口 + 工业区货运干路”承担配送，不必先建配送中心；当货运量增长、工业/商业需求成形后再按 1–2 km 圈层补点。 [理念参考][论文: Last mile logistics 2018]

### 5.3 重卡禁行边界与例外

- `Heavy Traffic Ban`（重卡禁行，District 政策）：禁止卡车及其他重型车辆进入该 District，可降低噪声与空气污染、缓解拥堵；**高速公路不受该政策影响**。 [机制: cities2-kb policies]
- 启用前置条件（缺一即不得启用）： [工具: audit_multimodal_transit.py][机制: cities2-kb]
  - 已有绕开禁行区的替代货运走廊（外环/货运干路—货运站），并记录替代路径的坐标/路段； [机制: cities2-kb]
  - 启用前后均以 `audit_multimodal_transit.py` 核验 `FREIGHT_THROUGH_RESIDENTIAL` 冲突清零（阈值日车次 ≥50），而不是把冲突赶到隔壁居住区； [工具: audit_multimodal_transit.py]
  - 禁行 District 边界不包含工业区、货运站、货运港及港区大门。 [工具: audit_multimodal_transit.py][机制: cities2-kb]
- 例外与边界： [机制: cities2-kb 区划政策][人工接管]
  - 工业区/货运站/港区周边不设禁行；学校/医院/步行街优先纳入禁行，但必须与工业/货运点分属不同 District 边界。 [机制: cities2-kb 区划政策]
  - 禁行不能替代物理隔离与 400/500/800/1000 m 缓冲；不得用“已开重卡禁行”当作把货运走廊贴着居住区走的理由。 [国标: CJJ 37-2012][工具: audit_city_systems.py]
  - 垃圾清运、回收、污水/电力/消防等重型市政车辆路径必须在游戏内人工确认未被禁行区切断；若唯一通道被切断，先改边界或修替代路，不得假设存在豁免。 [人工接管][机制: cities2-kb]
  - 重卡禁行与燃油车禁行（`Combustion Engine Ban`）不是同一政策：后者仅适用于核心 CBD/空气污染超标区且须同步公交/轨交与 P+R，由 10 分册联审，不得由 04 单独启用。 [机制: cities2-kb][本手册 10 分册]
  - 任何禁行启用后 1 个模拟周期内复测工业缺货、商业配送、垃圾清运与相邻片区拥堵；恶化则回滚 District 政策。 [工具: audit_multimodal_transit.py][人工接管]

### 5.4 污染/噪声退界与分区例外

| 污染/噪声源 | 与敏感受体（住宅/学校/医院/取水口）的 CS2 红线 | 方向/附加条件 | 碰撞与允许例外 | 溯源 |
|---|---|---|---|---|
| 一般工业 `industry` | ≥400 m（50 格） | 主导风向下风向；下风向再按 1.25 倍校验 | 缓冲带仅允许 G 绿地/道路/市政走廊/停车场；禁止 R/A/B、学校、医院、养老院 | [国标: GB 50137-2011][工具: audit_city_systems.py] |
| 重污染工业 `heavy_industry` | ≥800 m（100 格） | 下风向 1.25 倍（1000 m）内且夹角 ≤35° 判 `DOWNWIND_POLLUTION_RISK`；独立工业组团、城区外围 | 不得与居住区仅隔一条支路；无“绿化抵消污染”例外；学校/医院碰撞为 critical | [工具: audit_city_systems.py][本手册 09 分册] |
| 垃圾焚烧/填埋 `incinerator`/`landfill` | ≥1000 m（125 格） | 下风向；与水源取水口 ≥1000 m 且取水口上游 500 m 禁止 | 地面污染最大；填埋场按实测污染半径外扩缓冲；缓冲内禁 R/A/B/学校/医院 | [工具: audit_city_systems.py][本手册 09 分册] |
| 电厂 `power_plant`、垃圾/电厂类重车流 | ≥800 m（100 格） | 下风向优先；电厂放工业组团边缘与负荷中心附近 | 与学校/医院碰撞为 critical；本地电厂门到货运廊道独立接入 | [工具: audit_city_systems.py][本手册 09 分册] |
| 回收/污水厂 `recycling`/`sewage` | ≥300 m（38 格） | 下风向、城区/水体下游；取水口上游 500 m 禁建 | 不得贴邻住宅/学校；配绿化隔离，服务可达但物流不穿生活街坊 | [工具: audit_city_systems.py][国标: GB 50318-2017] |
| 货运站/港口 `freight`/`port` | ≥500 m（63 格，污染缓冲） | 下游、下风向；港区/站场出入口独立接高速；噪声单独校核 | 噪声工具最小退界 150 m 不得替代 500 m 污染/敏感受体缓冲；学校/医院取严 | [工具: audit_city_systems.py POLLUTION_BUFFER/NOISE_BUFFER][国标: GB 3096-2008] |
| 交通噪声源 | 高速/快速路/主干路/铁路 50 m（7 格）；次干路 30 m（4 格）；支路 20 m（3 格）；商业 30 m；工业 100 m；港口/货运 150 m | 学校/医院执行 1 类声环境保护并设声屏障/隔声布局；树带仅辅助 | 4a/4b 类交通干线两侧应避开 1 类敏感建筑；不得用行道树替代 ≥50 m 退界或声屏障 | [国标: GB 3096-2008][工具: audit_city_systems.py NOISE_BUFFER] |
| 风向未知时（任一空气污染源） | `max(基础缓冲, 1000 m)` 保守缓冲 | `pollution_buffer_mode=wind_unknown_conservative_1000m` | 不得按 400/500 m 基础值放行住宅/学校/医院；污染源本身不可见时保持 `UNOBSERVABLE_MANUAL_CHECK` | [工具: find_buildable_zone.py][工具: audit_city_systems.py] |

- 分区边界例外：重污染企业可在同一工业组团内相邻，但退界从**最近敏感受体用地边界**起算，不从厂界/工业区外缘起算；把工业区外缘设仓储/市政缓冲可减轻视觉与交通冲击，不能降低 400/500/800/1000 m 法定校验距离。 [国标: GB 50137-2011][工具: audit_city_systems.py]
- 缓冲区唯一允许内容：防护绿地（G）、道路、市政走廊、停车场、隔离性基础设施；严禁在缓冲内划 R/A/B 或建学校、医院、养老院。 [国标: GB 50137-2011][本手册 09 分册]
- 建成区既成不相容冲突无自动豁免：只能由人类市长审批搬迁/更新/功能调整，或按 T1 红线立即处置；不得以“旧城既成事实”或“已设声屏障”降低污染缓冲。 [人工接管][国标: GB 50137-2011]
- 几何判定边界：噪声源若只有端点坐标（`ENDPOINTS_ONLY`），弦线距离只能预警，不得直接判合规，必须人工截图复核曲线路段并单独确认 `road_centerline_geometry`；查验结果才能作为提案卡依据。 [工具: audit_city_systems.py][人工接管]
- 工具判定出口：`audit_multimodal_transit.py` 用 `industrial_flows`/`freight_flows` 及 edge `freight_flow`/`truck_volume` 日车次 ≥50 判冲突；`audit_city_systems.py` 输出 `POLLUTION_BUFFER_VIOLATION`/`DOWNWIND_POLLUTION_RISK`/`NOISE_BUFFER_VIOLATION`/`WATER_INTAKE_CONTAMINATION_RISK`；`find_buildable_zone.py` 剔除水域（水深 >0.05 m）、坡度 >12%、污染栅格 >0.05、保留走廊/排除矩形与污染缓冲。目标均为红灯=0。 [工具: audit_multimodal_transit.py][工具: audit_city_systems.py][工具: find_buildable_zone.py]

## 6. Anti-Patterns（严禁→连锁后果→正确替代）

| 严禁 | 连锁后果 | 正确替代 | 溯源 |
|---|---|---|---|
| 在居住/学校/医院/步行街 District 启用重卡禁行，却不修替代货运走廊 | 货车绕行相邻居住区或配送失败、工业缺货、商业断供、垃圾/清运异常，拥堵转移 | 先由 01/04 定外环—货运干路—货运站替代路径，`audit_multimodal_transit.py` 确认无 `FREIGHT_THROUGH_RESIDENTIAL` 后再启用 District 政策 | [工具: audit_multimodal_transit.py][机制: cities2-kb] |
| 把货运主廊道或港口/货运站出入口接进生活街坊、公交走廊、支路 | 重卡穿区、学生/医院 150 m 高危、公交与客运被货车拖慢、MFD 片区连片拥堵 | 独立接入高速/快速路或专用货运主干路；外环/铁路/水运优先；把高穿行度动脉留给客运并做 01 过境剥离 | [国标: CJJ 37-2012][论文: Urban freight 2011] |
| 港口/货运站贴邻住宅、学校、医院或取水口上游，用行道树/绿篱替代退界 | 噪声/空气/水污染 T1 红线，健康与地价下滑，取水口水源风险 | 按 500 m 货运/港口缓冲、1000 m 垃圾/填埋、800 m 重污染/电厂、400 m 一般工业退界；下风向/下游布置；声屏障+退界由 09 复核 | [国标: GB 50137-2011][国标: GB 3096-2008][工具: audit_city_systems.py] |
| 风向未知或污染源不可见时，按 400/500 m 基础缓冲对外宣称合规 | 污染羽流覆盖住宅/学校，审计假绿灯，后续被迫拆改 | 空气污染源按 `max(基础缓冲,1000 m)` 保守退界；污染源不可见保持 `UNOBSERVABLE_MANUAL_CHECK`，人工截图/面板确认后才复核 | [工具: find_buildable_zone.py][工具: audit_city_systems.py] |
| 把重卡禁行当作物理隔离替代品，或把工业/港区划进禁行 District | 工业物流被切断、绕行穿区、港区配送失败，禁行与产业互相打架 | 先做物理客货分离与缓冲；禁行 District 仅覆盖居住/学校/医院/步行街，边界把工业/港区/货运站排除在外 | [机制: cities2-kb 区划政策][国标: CJJ 37-2012] |
| 在 0–5000 人阶段或 finite 现金紧张期抢建 `Cargo Harbor`/大型货运枢纽 | 高建造/维护费拖垮现金流，56×33 大占位与货车流在路网未成形时堵死港区 | 先跑 06 预算/OPEX 与 `city_growth_check.py`；冷启动只保留对外高速+工业货运干路，港口/铁路终端待产业需求与审批成熟再建 | [机制: cities2-kb][工具: city_growth_check.py][理念参考] |
| 货运火车站不接铁路干线/调车场，只接到支路或住宅侧；或与客运站共线 | 货列/货车折返溢出，支路转重卡，客运站被货运挤占 | 货运站独立设于工业区/港区边缘，接铁路干线与高速/主干路；02 复核客货分离与轨道接轨，复杂接轨交人工 | [机制: cities2-kb][国标: GB/T 50546-2018][人工接管] |
| 把城市配送中心设在市中心，或忽略港口卸货产生的配送货车流 | 重卡穿城、核心区噪声与空气恶化、公交/慢行被挤压 | 配送中心放外环/高速出入口 1–2 km 圈层，末端改小型货车；港区设独立高速大门并按 500 m 缓冲布局 | [论文: Last mile logistics 2018][机制: cities2-kb Bridges & Ports] |

## 7. 跨局联动触发条件（04 ↔ 01/02/03/06/07/09）

> 未命中触发条件不唤醒对应局；触发所需输入缺失时，先请 snapshot-analyst 补对应 `audit_*.json` 摘要或请人类查面板，不得按 0/绿灯假设。 [工具: run_audit.py][人工接管]

| 联动局 | 触发条件（命中即联审） | 先查哪个局/工具 | 04 输出与回执要求 | 溯源 |
|---|---|---|---|---|
| 01 路网 | 货运主廊道/港口/货运站出入口落在高穿行度动脉、市中心或过境捷径上；重卡禁行后替代路径需要改主干路/跨河桥/立交/地下环道；新增道路有 Braess 风险 | 先查 `audit_road_hierarchy.py`（`shortcut_routes`、割边/割点）与 `audit_multimodal_transit.py`（高穿行度/开口密度） | 04 给货运廊道坐标、出入口、替代路径与冲突 `edge_id/flow_id`；01 确认四级路网、过境剥离和单点冗余；跨河/立交/开启桥/地形标 `[人工接管]` | [工具: audit_road_hierarchy.py][国标: CJJ 37-2012] |
| 02 轨交公交 | 拟建货运铁路终端、港口铁路连接、水运/铁路替代公路重卡；货运站与客运站/铁路走廊交叉；目标外部公路货运占比 >50% 需转铁路/水运 | 先查 `audit_multimodal_transit.py` 的客货流与 02 分册轨道条件；缺轨道层数据先补 `cs2_list_transit_lines` 摘要 | 04 确认站址贴工业/港区边缘、给出铁路终端与公路集疏运需求；02 确认客货分离、接轨可行与换乘/客运不受挤占；复杂接轨交人类 | [国标: GB/T 50546-2018][论文: Last mile logistics 2018] |
| 03 慢行停车 | 重卡禁行/货运走廊靠近学校、医院、步行街或公交站；港区/货运站装卸影响路内停车、自行车道、行人过街或道路开口 | 先查 03 分册 + `audit_multimodal_transit.py` 的 `dense_openings`（快速路 <1000 m、主干路 <150 m 开口） | 04 提供替代货运走廊与禁行 District 名单；03 核对慢行安全、装卸位与过街冲突；冲突未清不得启用禁行或新增沿街装卸口 | [工具: audit_multimodal_transit.py][国标: GB 3096-2008] |
| 06 经济财政 | 涉及本土供应链闭环（农林矿油→加工→商业）、`import_dependence_pct` >50%、外部公路货运占比 >50%、或 finite 模式新增港口/货运站/配送中心；现金低于储备红线或 OPEX 偏高 | 先查 06 分册 + `audit_city_systems.py` 供应链/预算字段 + `city_growth_check.py`（现金储备红线 100,000 默认） | 04 提出铁路/水运分流与配送中心选址；06 核算建造/维护费、产业需求与进口替代；finite 现金不足时 04 只能保留低成本干路方案 | [工具: city_growth_check.py][工具: audit_city_systems.py][论文: Last mile logistics 2018] |
| 07 市政生命线 | 工业/垃圾/回收/污水/电厂产生重车流；垃圾积压或拟启用高级工业污染治理；重卡禁行边界可能切断环卫/回收/市政车辆通道 | 先查 07 分册 + `audit_city_systems.py`（垃圾/水电负载 ≥80% 扩容、≥85% 预警、≥95% 红灯；`GARBAGE_OVERFLOW_SECONDARY_POLLUTION`） | 04 核验货运/环卫车辆路线与缓冲，不把垃圾/回收设施划进禁行区；07 确认清运/处理余量足够后再批政策或新增工业分区 | [机制: cities2-kb v1.7][工具: audit_city_systems.py] |
| 09 生态韧性 | 工业/港口/货运站/货运走廊落入 400/500/800/1000 m 污染缓冲、取水口上游 500 m、噪声敏感退界内；风向未知；涉及含水层 300 m/沃土 150 m/渔场 300 m/通风绿廊/滨水留白 | 先查 09 分册 + `audit_city_systems.py` + `find_buildable_zone.py`（污染栅格、保留走廊、下风向/风向未知保守 1000 m） | 04 给源点/廊道坐标与距离表；09 判污染/噪声/水体/生态红线；任一人为红线未清零不得进入提案卡施工项；风向/源不可见标人工核验 | [工具: audit_city_systems.py][工具: find_buildable_zone.py][国标: GB 50137-2011] |

## 8. 0–5000 人口冷启动开荒与人机手操接力

### 8.1 0–5000 人阶段判据（物流冷启动口径，非脚本硬阈值）

- 0–5000 人城市优先打通“对外高速/对外铁路连接 + 工业区货运干路 + 最近居住区隔离带”，**默认不抢建 `Cargo Harbor`**（56×33 格、高维护费、依赖水域与大规模配送货车流）；`Cargo Train Terminal` 仅在已有可用铁路接入、产业确有外运需求、06 预算与 09 缓冲核验均通过且人类市长批准时提案。 [机制: cities2-kb][工具: city_growth_check.py][理念参考]
- 冷启动期间每批只做与当前产业需求匹配的货运设施：工业区可直接沿对外货运干路布局；港口/大型铁路终端属于新片区/重大定位，须走 System 2 慢深思 + 人类市长 2 备选审批，不在 System 1 快反射内。 [理念参考][人工接管]
- 冷启动验收底线：`audit_multimodal_transit.py` 的 `freight_residential_conflicts=0`；`audit_city_systems.py` 污染/噪声/取水口红线无 critical/high；货运干路不穿市中心高穿行度动脉；重卡禁行（如确需）有可用替代走廊。 [工具: audit_multimodal_transit.py][工具: audit_city_systems.py]

### 8.2 人机分工与接力细则

| 阶段 | AI 规划/平台侧（只读或持锁执行） | 人类市长手操/确认 | 回执与判据 | 溯源 |
|---|---|---|---|---|
| 1 模式与身份 | 主控确认 `logs/save-profile.json` 已锁定模式；snapshot 绑定 `save_id`/`run_id`/`synthetic`/`revision`；改版后旧 revision 产物失效 | 模式未知时人工确认 `finite`/`unlimited` 与 `unlock_all`，由主控写画像 | 无模式不进入提案；`IDENTITY_*` 失败硬阻断 | [工具: detect_game_mode.py][工具: run_audit.py] |
| 2 现状采数 | snapshot-analyst 只读采数并跑 full 体检；产出 `audit_multimodal_transit.json`/`audit_city_systems.json`/`find_buildable_zone` 摘要 | 风向、污染源位置、交通/道路面板等盲区由人类看游戏内视图/截图反馈 | 04 只读摘要，不读 `raw_*.json`；缺 `industrial_flows`/`freight_flows` 或风向时标 `UNOBSERVABLE_MANUAL_CHECK` | [工具: run_audit.py][人工接管] |
| 3 选址与通道 | 04 给工业/货运站/港口候选坐标、与最近敏感受体距离表、替代货运走廊、需禁行 District；01/09/06 分别复核路网/退界/预算 | 港口/码头/铁路接轨点/海岸/地形等重大定位在 2 个方案中拍板；确认无法自动判断的航道/岸线可用性 | 提案卡 ≤20 行；任一人为红线或 T1 污染红线未清不得入施工单 | [国标: GB 50137-2011][人工接管] |
| 4 原子工单施工 | 主控审批后仅派 builder-ops；先取 `logs/work-order.lock`（含 revision），0 倍速、5 槽基准档、dryRun；Phase A 先铺道路并回读真实 `road_id`，Phase B 再挂货运设施/港口升级 | 原版无法自动完成的港口外观、铁路接轨、地形/海岸/开启桥由人类手操；批准拆改/港址 | builder 回执 ≤15 行；失败 >2 次熔断；空闲无锁文件；更新 `city-log.md`/`spatial-registry.json` | [机制: cities2-kb][工具: work_order_lock.py][人工接管] |
| 5 政策接力 | 04 提禁行 District 名单与替代走廊证据；由 builder 在批准后按工单设置 District 政策；snapshot 复测冲突与配送 | 人类在游戏内 District 面板核对边界不含工业/货运站/港区，并确认环卫/市政重车通路 | 启用前后 `FREIGHT_THROUGH_RESIDENTIAL` 清零；1 个模拟周期复测，恶化回滚 | [机制: cities2-kb 区划政策][工具: audit_multimodal_transit.py] |
| 6 验收与留痕 | snapshot-analyst 复测 `audit_*.json`；carto 出 2D 图；主控汇总 KPI 与风险 | 人类最终验收；对无法观测项签注人工确认来源（截图/面板时间） | 回执列改前/改后冲突数、最近敏感距离、禁行区、人工项；不达标回滚对应基准槽 | [工具: run_audit.py][人工接管] |

### 8.3 04 提案卡必填（≤20 行）

- `[依据]` 引用的本册条款/脚本证据；`[现状]` 工业/货运站/港口出入口、货运穿行 `edge_id/flow_id` 与日车次、最近敏感受体距离、风向与下游信息；`[提案]` 货运廊道/替代路径坐标、候选港址/站址（2 选 1 时列全）、禁行 District 名单、需 01/02/03/06/07/09 联审项；`[冲突仲裁]` T 级；`[风险/审批]` `[人工接管]` 清单与 `UNOBSERVABLE_MANUAL_CHECK` 项。 [工具: audit_multimodal_transit.py][人工接管]

## 9. 来源缺口与人工校核

- 风向：CS2MCP 无专用风向字段，风向未知时脚本按 `max(建筑/工业基础缓冲,1000 m)` 保守；须人类看游戏内空气污染/风向视图反馈 `downwind_deg`，未取得前不得宣称完成下风向校核。 [工具: find_buildable_zone.py][人工接管]
- 污染源清单：`cs2_gridmap` 只有污染栅格数值，不返回源类型/位置/半径；污染源不可见时 `pollution_source_inventory=UNOBSERVABLE`，不得按无源放行。 [工具: audit_city_systems.py][人工接管]
- 货运 OD/货车日车次：`cs2_traffic` 只给 flowPercent/volume/bottlenecks，无按车型/OD 的每日货车流；`industrial_flows`/`freight_flows` 须由快照摘要或人工统计提供，缺失时冲突判定只能标盲区。 [工具: audit_multimodal_transit.py][人工接管]
- 重卡禁行实际影响：工具不暴露各车型是否被禁、是否含豁免、绕行后逐街流量；须启用前后审计 + 人工看配送/清运面板。 [机制: cities2-kb][人工接管]
- 港口/铁路曲线与接轨几何：道路/轨道端点几何为 `ENDPOINTS_ONLY` 时弦线不得用于噪声/穿区/接轨结论，须人类截图复核并单独确认。 [工具: audit_city_systems.py][人工接管]
- 配送中心与港口升级件可用性：以 snapshot-analyst 的 `cs2_find_prefabs` 查得为准；无对应 prefab 时方案标 `[人工接管]`，不编造建筑资产。 [机制: cities2-kb][人工接管]

## 逐项验收清单（Checklist，供 20 行提案卡引用）

- [ ] 工业区、货运火车站、货运港必须独立接入高速/快速路或专用货运干道；

- [ ] 不得与居住/商业客流走廊共线穿越。

- [ ] [国标: CJJ 37-2012][论文: Urban freight congestion 2011]


- [ ] 居住片区内部（尤其学校/医院 150 m 内）禁止货运穿行；

- [ ] 货运穿行居住片区日车次 ≥50 即判 `FREIGHT_THROUGH_RESIDENTIAL` 红灯。

- [ ] [工具: audit_multimodal_transit.py 默认 50]


- [ ] 工业区与居住区边界缓冲 ≥400 m（50 格）；

- [ ] 重污染工业 ≥800 m（100 格），垃圾/焚烧/填埋 ≥1000 m（125 格），电厂 ≥800 m（100 格）；

- [ ] 均置下风向。

- [ ] [国标: GB 50137-2011][本手册 09 分册]


- [ ] 货运主廊道：优先外环高速/铁路/水运；

- [ ] 重卡只走快速路—货运专用主干路—货运站；

- [ ] 不得穿越市中心核心区（高穿行度动脉禁止重卡）。

- [ ] [论文: Urban freight 2011][论文: Last mile logistics 2018]


- [ ] 货运火车站独立于客运站，设于工业区/港口边缘，直接接铁路干线与高速/主干路；

- [ ] 站场周围 500 m（63 格）内避免住宅/学校/医院（噪声+货车）。

- [ ] [国标: GB/T 50546-2018][国标: GB 3096-2008]


- [ ] 模块化港口（Bridges & Ports）：多式联运铁路终端 + 辅助大门 + 货运分流；

- [ ] 港口/码头布置在城市下游、下风向，距居住/取水口符合 09 分册；

- [ ] 港区道路独立接入高速。

- [ ] [机制: cities2-kb v1.7 Bridges & Ports][理念参考]


- [ ] 水运/铁路减压：大宗农林矿油/进出口货物优先铁路/水运，减少公路重卡；

- [ ] 每 1 列货运列车/1 艘货轮替代的重卡流量应体现在货运 OD 中，目标外部公路货运占比 ≤50%。

- [ ] [论文: Last mile logistics 2018]


- [ ] 货运末端：城市配送中心设于外环/高速出入口 1–2 km（125–250 格）内，用小型货车/电动车完成末端配送；

- [ ] 避免重卡进入中心区。

- [ ] [论文: Last mile logistics 2018]


- [ ] 在居住区/学校/医院/步行街周边设置重卡禁行政策（District 政策）；

- [ ] 工业区与货运站周边不设禁行。

- [ ] [机制: cities2-kb 区划政策]


- [ ] 重卡禁行区必须提供替代货运走廊，启用前用 `audit_multimodal_transit.py` 确认无 `FREIGHT_THROUGH_RESIDENTIAL`。

- [ ] 与 06 分册联动：本土“农林矿油→加工→商业”闭环缩短货运半径；

- [ ] 与 01 分册联动：货运主廊道避开 Top 高穿行度动脉。

## 扩充验收清单（边界/反模式/联动/冷启动）

- [ ] 港口先查可通航水域/岸线与外部连接；无水域不用水运方案；`Cargo Harbor` 约 56×33 格、`Cargo Train Terminal` 约 38×17 格且需铁路接入并独立接货运干路。 [机制: cities2-kb]

- [ ] 港口占地/升级以 `cs2_find_prefabs` 为准；原版无独立配送中心 prefab 时方案标 `[人工接管]`，不编造资产。 [机制: cities2-kb][人工接管]

- [ ] 港口/货运站 500 m 污染缓冲与敏感受体校核；噪声最小 150 m 不得替代 500 m；学校/医院取严。 [工具: audit_city_systems.py][国标: GB 3096-2008]

- [ ] 重污染工业 800 m/垃圾焚烧填埋 1000 m/电厂 800 m/回收污水 300 m/风电 300 m/变电站 100 m 退界完整；下风向 1.25 倍且夹角 ≤35° 校验；风向未知按 `max(基础,1000 m)`。 [工具: audit_city_systems.py][工具: find_buildable_zone.py]

- [ ] 缓冲带仅 G 绿地/道路/市政走廊/停车场；禁止 R/A/B 与学校/医院/养老院；无绿化抵消污染例外。 [国标: GB 50137-2011][本手册 09 分册]

- [ ] 取水口上游 500 m/周边 200 m 禁污染源；港口/污水厂位于下游/下风向；滨水 50–100 m 留白。 [国标: GB 50137-2011][本手册 09/10 分册]

- [ ] `Heavy Traffic Ban` 生效范围仅 District 内且高速公路不受影响；启用前替代走廊已建、`FREIGHT_THROUGH_RESIDENTIAL` 归零、District 不含工业/港区/货运站；环卫/市政重车通路人工确认。 [机制: cities2-kb policies][工具: audit_multimodal_transit.py][人工接管]

- [ ] 0–5000 人冷启动默认不抢建 `Cargo Harbor`；新建港口/铁路终端/新片区走 System 2 + 人类 2 方案审批；finite 先过 06 预算与现金储备红线。 [理念参考][工具: city_growth_check.py][人工接管]

- [ ] 施工接力仅 builder-ops 持 `work-order.lock`（含 `revision`）执行，先路后楼、dryRun、>2 次失败熔断；港口外观/铁路接轨/地形海岸由人类手操 `[人工接管]`。 [机制: cities2-kb][工具: work_order_lock.py][人工接管]

- [ ] 04 提案卡 ≤20 行含 `[依据]/[现状]/[提案]/[冲突仲裁]/[风险/审批]`；builder 回执 ≤15 行；人工核验项逐条注明来源与时间。 [人工接管]

- [ ] 6 条跨局触发条件（01/02/03/06/07/09）命中即联审；未命中不唤醒；缺输入先补 `audit_*.json` 摘要或人工面板，不按 0 假设。 [工具: run_audit.py][人工接管]

- [ ] 覆盖/健康门禁：仅 `--profile full` 且 19 个 `FULL_REQUIRED_BLOCKS`（`state`/`city_overview`/`budget`/`demand`/`services`/`labor`/`roads`/`buildings`/`terrain`/`gridmaps`/`zoning`/`notifications`/`traffic`/`vehicles`/`road_graph`/`transit_stops`/`transit_lines`/`production`/`resources`）齐全且列表计数一致可输出施工放行语义 `build_allowed`；缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行；任一专项 `health_ok=false` 阻断 build；`service_coverage` 无需求点仅人口 0–5000 为 BOOTSTRAP、人口缺失或 >5000（含 26000）为 DATA_MISSING 且 health_ok=false；`economy_mode` 画像跨 revision 持久、`profile.revision` 仅最近确认不因与 summary revision 不同而阻断，current 审计/地图/时序/决策同 revision；显式 `--run-id` 严格单 run、缺省同 save_id+synthetic 多 run 历史参与斜率，dashboard 仅画像 profile-only 也须完整 run_id。 [工具: run_audit.py][工具: validate_snapshot_schema.py]
