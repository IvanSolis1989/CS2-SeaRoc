# 10 城市形态、区划政策与算力红线（urban-design-perf-agent）
> 底线：AI 只在人类市长划定的开发红线、高度控制、留白清单内施工；美学与滨水天际线由人类拍板。

## 1. 天际线与滨水梯度
- 滨水低密退界：水域岸线外 50–100 m（6–13 格）为公共绿地/低密开放空间带；
  - 建筑限高 24 m（约 3–4 层）；
  - 不得贴岸建高密住宅/工业/仓储。
  - [理念参考: Waterfront public space 2021][国标: GB/T 51346-2019]
- 梯度拔高：由滨水向外 400–800 m（50–100 格）高度逐级抬升（低密→中密→高密塔楼）；
  - 每级高差 ≤50%，且不得超过人类设定的高度上限。
- 视线通廊：保留 ≥3 条通向山体/水体/地标的主要视线通廊（宽 ≥80 m / 10 格）；
  - 廊道内不建超过视点高度的建筑；
  - 关键视点由 `carto-visual-inspector` 出图。
  - [论文: Visual pollution / view corridors]
- 城市客厅：每 15 分钟生活圈至少 1 处 ≥5 hm² 公园/广场；
  - 市中心/滨水留白地不得全部改成高密火柴盒。
  - [国标: GB 50180-2018]
- 美学红线登记：每次规划前从 `logs/save-profile.json` 读取 `aesthetic_redlines`；
  - 未登记则要求人类市长先填（留白/限高/风貌）。

## 2. 人类市长拍板清单（必须先给 2 个备选方案）
- 重大片区定位与路网形态（方格/环放射/混合）二选一；不得强推纯功利方格网。
- 大型地标/体育场/机场/港口/电站选址（附 2 个备选坐标 + 交通/环境影响）。
- 滨水天际线、海堤/桥梁外观、保留山体/湿地/古树/公园留白。
- 拆除已有建成区/迁移市政设施/大规模改造（先存档 + 人类确认）。
- 批准后方可派发 `builder-ops`；未批准只能出方案图/审计报告。

## 3. 区划政策组合拳（v1.7）
- 重卡禁行：仅居住/学校/医院/步行街片区启用；同步规划替代货运走廊（见 04 分册）。
- 燃油车禁行：仅限核心 CBD/空气污染超标区；需同步高覆盖公交/轨交与 P+R，否则会窒息商业客流。
- 路边停车收费：中心区/拥堵商业街全部启用收费并取消主干路路内停车；外围 P+R 低费/免费。[国标: GB/T 51149-2016]
- 自行车推广：开启骑行政策后复测自行车流量；主廊道升级受保护自行车道，Bike+Rail 停放同步扩容（见 03 分册）。
- 税收政策：豪宅税/空置税/地价税用于平抑地价与空置，不搞全域高税；负税补贴精准投放到供应链短板。
- 政策评估：任何政策变更前后用 `snapshot-analyst` 对比 5 项 KPI（现金流/RCI/拥堵/幸福度/人口），恶化则回滚。

## 4. 标志性建筑与旅游吸引力
- 每个标志性建筑核对全局增益、建造费、维护费与周边交通容量；
  - `audit_multimodal_transit.py` 确认周边 v/c ≤0.85 再建。
- 放大型地标/枢纽/商业施工前执行 TIA 余量判定：v/c >0.85 不得放行；
  - v/c 为盲区时输出 `UNOBSERVABLE_MANUAL_CHECK` 并人工查游戏内道路面板/截图，不得默认绿灯；
  - 不得以端点弦线或未完成的全城扫描替代余量证明；`ENDPOINTS_ONLY` 须人工截图复核并单独 `--manual-check-confirm road_centerline_geometry`（不可由其它指标清单替代）。
- 地标周边 300 m 内配公交/步行/出租车/停车；
  - 地标产生噪声，按 09 分册退界（≥50 m 距住宅/学校/医院）。

## 5. 大城 CPU 寻路算力红线（20 万+人口）
- 20 万人口以上优先：
  - ① 减少断头路与超长绕行；② 快速路只接立交；
  - ③ 分区道路层级别过密；④ 避免全城单行迷宫；
  - ⑤ 优先集中公交/轨交换乘节点，减少无效绕行。
  - [机制: cities2-kb 性能经验]
- 模拟速度：若游戏速度 ≤1x 且人口 >20 万，暂停大范围施工；
  - 改用小步施工 + 降低画面/阴影/人口细节；禁止同时派发多个重度模拟/截图任务。
- 施工节奏：每批 `builder-ops` 工单 ≤20 个道路/分区步骤；每 2–3 批做一次存档与 KPI 采样。
- 性能红线：帧率 <20 FPS 或模拟明显卡顿 → 冻结新增高密分区/大型场站，先精简低效交通线路与冗余匝道。

## 6. 20 行提案卡字段
- 美学/人类审批项：滨水/天际线/地标/留白二选一方案（坐标/示意）；
- 区划政策组合与替代通道；KPI 前后对比；CPU/模拟性能观测；需人类签字项。

## 逐项验收清单（Checklist，供 20 行提案卡引用）

- [ ] 滨水低密退界：水域岸线外 50–100 m（6–13 格）为公共绿地/低密开放空间带；

- [ ] 建筑限高 24 m（约 3–4 层）；不得贴岸建高密住宅/工业/仓储。

- [ ] [理念参考: Waterfront public space 2021][国标: GB/T 51346-2019]


- [ ] 梯度拔高：由滨水向外 400–800 m（50–100 格）高度逐级抬升（低密→中密→高密塔楼）；

- [ ] 每级高差 ≤50% 且不得超过人类设定的高度上限。


- [ ] 视线通廊：保留 ≥3 条通向山体/水体/地标的主要视线通廊（宽 ≥80 m / 10 格）；

- [ ] 廊道内不建超过视点高度的建筑；关键视点由 `carto-visual-inspector` 出图。

- [ ] [论文: Visual pollution / view corridors]


- [ ] 城市客厅：每 15 分钟生活圈至少 1 处 ≥5 hm² 公园/广场；

- [ ] 市中心/滨水留白地不得全部改成高密火柴盒。[国标: GB 50180-2018]

- [ ] 美学红线登记：每次规划前从 `logs/save-profile.json` 读取 `aesthetic_redlines`；

- [ ] 未登记则要求人类市长先填（留白/限高/风貌）。


- [ ] 重大片区定位与路网形态（方格/环放射/混合）二选一；不得强推纯功利方格网。

- [ ] 大型地标/体育场/机场/港口/电站选址（附 2 个备选坐标 + 交通/环境影响）。

- [ ] 滨水天际线、海堤/桥梁外观、保留山体/湿地/古树/公园留白。

- [ ] 拆除已有建成区/迁移市政设施/大规模改造（先存档 + 人类确认）。

- [ ] 批准后方可派发 `builder-ops`；未批准只能出方案图/审计报告。


- [ ] 重卡禁行：仅居住/学校/医院/步行街片区启用；同步规划替代货运走廊（见 04 分册）。

- [ ] 燃油车禁行：仅限核心 CBD/空气污染超标区；需同步高覆盖公交/轨交与 P+R，否则会窒息商业客流。

- [ ] 路边停车收费：中心区/拥堵商业街全部启用收费并取消主干路路内停车；外围 P+R 低费/免费。[国标: GB/T 51149-2016]

- [ ] 自行车推广：开启骑行政策后复测自行车流量；主廊道升级受保护自行车道，Bike+Rail 停放同步扩容（见 03 分册）。

- [ ] 税收政策：豪宅税/空置税/地价税用于平抑地价与空置，不搞全域高税；负税补贴精准投放到供应链短板。

- [ ] 政策评估：任何政策变更前后用 `snapshot-analyst` 对比 5 项 KPI（现金流/RCI/拥堵/幸福度/人口），恶化则回滚。


- [ ] 每个标志性建筑核对全局增益、建造费、维护费与周边交通容量；

- [ ] `audit_multimodal_transit.py` 确认周边 v/c ≤0.85 再建。

- [ ] 放大型地标/枢纽/商业施工前执行 TIA 余量判定：v/c >0.85 不得放行；

- [ ] v/c 为盲区时输出 `UNOBSERVABLE_MANUAL_CHECK` 并人工查道路面板/截图，不得默认绿灯。

- [ ] 地标周边 300 m 内配公交/步行/出租车/停车；地标产生噪声，按 09 分册退界（≥50 m 距住宅/学校/医院）。


- [ ] 20 万人口以上优先：① 减少断头路与超长绕行；② 快速路只接立交；

- [ ] ③ 分区道路层级别过密；④ 避免全城单行迷宫；

- [ ] ⑤ 优先集中公交/轨交换乘节点，减少无效绕行。[机制: cities2-kb 性能经验]

- [ ] 模拟速度：若游戏速度 ≤1x 且人口 >20 万，暂停大范围施工；

- [ ] 改用小步施工 + 降低画面/阴影/人口细节；禁止同时派发多个重度模拟/截图任务。

- [ ] 施工节奏：每批 `builder-ops` 工单 ≤20 个道路/分区步骤；每 2–3 批做一次存档与 KPI 采样。

- [ ] 性能红线：帧率 <20 FPS 或模拟明显卡顿 → 冻结新增高密分区/大型场站，先精简低效交通线路与冗余匝道。


- [ ] 20 行提案卡字段：美学/人类审批项（滨水/天际线/地标/留白二选一方案坐标/示意）、区划政策组合与替代通道、KPI 前后对比、CPU/模拟性能观测、需人类签字项。

## 7. 边界与例外（形态/政策/TIA/算力）

- 滨水边界：水域岸线外 50–100 m（6–13 格）为公共绿地/低密开放空间带，建筑限高 24 m（约 3–4 层），不得贴岸建高密住宅/工业/仓储；梯度拔高仅适用于 400–800 m（50–100 格）外向陆一侧，每级高差 ≤50% 且不得超过人类设定高度上限；滨水天际线/留白/海堤外观属 T0，人类市长审批前只出 2 个备选方案图。[国标: GB/T 51346-2019][理念参考: Waterfront public space 2021][人工接管]

- 视线/美学边界：保留 ≥3 条通向山体/水体/地标的主要视线通廊（宽 ≥80 m / 10 格），廊道内不得建超过视点高度的建筑，关键视点由 `carto-visual-inspector` 出图；`logs/save-profile.json` 的 `aesthetic_redlines` 未登记（留白/限高/风貌）时不得套默认值开建，必须先请人类市长填写；未出图/视觉盲区标 `UNOBSERVABLE_MANUAL_CHECK`。[工具: carto-visual-inspector][人工接管]

- 地形与标高例外：≤6% 核心平地可常规布局；6%–12% 仅顺坡低密台地，禁止高密塔楼与大开挖；>12% 为生态禁建护坡，不划建设用地。`z_layer` 为相对地形抬升米数（非绝对海拔）：`+20/+10 m` 跨水桥/高架，`0 m` 地面超街区/地面轻轨，`-10 m` 地下连廊/车行环道，`-20 m` 常规地铁，`-30 m` 快轨/货运隧道；跨层/超差/缺地形不得硬贴层，`spatial_registry.py check X Z --z-layer <层>` 必须显式传层位，跨层冲突不得静默放行；未指定层位不得默认按 `0m` 放行，漏传写入的 `0m` 视为无效登记。[工具: find_buildable_zone.py][工具: spatial_registry.py][工具: find_buildable_zone.py]

- TIA 准入门槛：脚本常量 `TIA_DEFAULT_MAX_BLOCKS=2`、`TIA_DEFAULT_WARN_PCT=0.10`、`TIA_DEFAULT_HARD_PCT=0.15`、`TIA_DEFAULT_BOOTSTRAP_MAX_POP=1200`、`TIA_DEFAULT_MAX_VC=0.85`；须同时满足单次高密住宅 ≤2 个完整街坊、新增人口 ≤现有人口 10%（警戒）–15%（硬上限；0 人口 bootstrap ≤1200）、周边 v/c 人工确认且 ≤0.85；未人工确认 → `TIA_VC_UNCONFIRMED`、缺数值 → `TIA_VC_MISSING`、超限 → `TIA_VC_EXCEEDED`，任一 violation 存在即 `build_allowed=false`。输出 `tia_admission` 的 `build_allowed/admission(ALLOW|DENY)/status/violations`；`max(1200, 20% pop)` / `max(2400, 35% pop)` 只是事后搬家潮告警，不得当作准入绿灯。[工具: audit_city_systems.py][人工接管]

- 公园/生活圈边界：每个 15 分钟生活圈至少 1 处 ≥5 hm² 公园/广场（市中心/滨水留白不得全改高密火柴盒）；`check_service_coverage.py` 半径小游园/公园 300 m、社区公园 500 m、居住区/大型公园 1000 m，对应规模参考 5 分钟 0.4 hm²（宽 ≥30 m）、10 分钟 1.0 hm²（≥50 m）、15 分钟 5.0 hm²（≥80 m），面积与半径同时满足；紧急避难场所 500 m 覆盖见 09 分册（人均避险面积/最小宽度仅现实背景，不作 CS2 硬判据）。[国标: GB 50180-2018][国标: GB/T 51346-2019][工具: check_service_coverage.py]

- TOD/形态边界：轨交站点 400–800 m（50–100 格）为高强度混合开发协调圈/服务半径（不是站距），不得只画高密圈：须同时配可负担住房、绿地/公共设施（不得被高密挤占）、公交频次与可负担票价，否则居民仍开车；站距口径与 02 分册一致：中心区 600–1000 m（75–125 格）、外围 1200–1500 m（150–188 格），不得并列冲突值。[论文: Transit-Oriented Development 2022][国标: GB/T 51346-2019][工具: scripts/check_service_coverage.py]

- 教育/公共服务边界：学位饱和度（>85% 黄灯、>100% 红灯）在 current 工具中来自 legacy/manual_supplied 时标 `MANUAL_SUPPLIED_UNVERIFIED`，只作诊断不得当作 source_direct 绿灯；正式放行新增高密住宅前须游戏内教育面板实测人工确认或由 08 分册复核，学校/医院同时受 09 分册 1 类声环境与污染缓冲约束。[工具: audit_city_systems.py][工具: source_contract.py]

- 政策冷却边界：调税/票价 2 月、新轨交/立交（`transit_grade`）3 月、小学/大学 6 月；冷却期内 `forecast_trends.py` 仅冻结受影响指标（`tax_fare`→cash/land_value_index/high_rent_pct；`transit_grade`→land_value_index/high_rent_pct；`school`→elementary_saturation_pct），输出 `IN_COOLDOWN` 且 `rollback_blocked=true`，禁止因短期阵痛回滚或反调；仅 T1 红线（电力/水/垃圾/污染/现金等）可 `T1_REDLINE_OVERRIDE` 立即处置。[工具: forecast_trends.py][机制: 干预冷却期防震荡]

- 趋势阈值边界：`forecast_trends.py` 默认阈值为小学饱和度 >100%、电力备用 <20%、水备用 <20%、现金 <0、垃圾负载 >95%、地价指数 >150、高租金占比 >35%；`warn_steps=3` 期提前前馈，`T1_REDLINE_METRICS` 含电力/水/垃圾/污染/现金红线，可覆盖冷却；预报状态是滚动趋势诊断，不是施工许可，施工许可仍须 TIA/v/c/人类审批。[工具: forecast_trends.py]

- 禁行/停车政策边界：重卡禁行仅居住/学校/医院/步行街片区且必须同步替代货运走廊（04）；燃油车禁行仅核心 CBD/空气污染超标区，须同步高覆盖公交/轨交与 P+R，否则窒息商业客流；路边停车收费从中心区/拥堵商业街启动并取消主干路路内停车，外围 P+R 低费/免费；快速路/主干路/公交专用道/交叉口功能区（60–120 m）/人行道/消防通道禁止路内停车，路内泊位占比中心区宜 ≤5%、全市 ≤10%，P+R 按站点高峰客流 5%–15% 预留（规划参考）。[国标: GB/T 51149-2016][工具: audit_multimodal_transit.py]

- 地标边界：每个地标须核对全局增益、建造费、维护费与周边交通容量；施工前 `audit_multimodal_transit.py` 确认周边 v/c ≤0.85，否则否决；地标周边 300 m 内配公交/步行/出租车/停车，噪声按 09 分册 ≥50 m 距住宅/学校/医院；大型地标/体育场/机场/港口/电站选址必须给 2 个备选坐标 + 交通/环境影响并走 T0。[工具: audit_multimodal_transit.py][人工接管]

- 算力边界：20 万人口是重点检查线而非安全线；施工工单每批 ≤20 个道路/分区步骤、每 2–3 批存档与 KPI 采样；游戏速度 ≤1x 且人口 >20 万时暂停大范围施工，改小步施工+降画面/阴影/人口细节，禁止并发多个重度模拟/截图任务；帧率 <20 FPS 或明显卡顿即冻结新增高密分区/大型场站，先精简低效线路与冗余匝道。FPS/模拟速度/人口需人工面板或截图留证，不得凭感觉报绿。[机制: cities2-kb 性能经验][机制: cities2-kb 性能经验]

- 证据边界：`/state` 类接口只给 `flowPercent` 不给 v/c，v/c 盲区一律 `UNOBSERVABLE_MANUAL_CHECK` 并人工查道路面板/截图；`road_centerline_geometry=ENDPOINTS_ONLY` 仅缺曲线控制点 b/c（非缺 y），端点弦线不得替代 v/c/视觉余量证明，须人工截图并单独 `--manual-check-confirm road_centerline_geometry`，不能由其它指标清单替代。[工具: source_contract.py][工具: source_contract.py / carto-visual-inspector]

## 8. Anti-Patterns（严禁→连锁后果→正确替代）

- 严禁未读取/未登记 `aesthetic_redlines` 就按默认高度与留白开建 → 违反市长红线、返工拆除并触碰 T0 → 先读 `logs/save-profile.json`，缺项请人类市长填写留白/限高/风貌并给 2 个备选方案后再开单。[工具: detect_game_mode.py / logs/save-profile.json][人工接管]

- 严禁在滨水 50–100 m 带贴岸建高密住宅/工业/仓储或突破 24 m 限高 → 破坏滨水公共空间与天际线 → 该带只做低密/公园/公共开放空间且 ≤24 m，梯度拔高外移至 400–800 m、每级高差 ≤50% 且不超人类高度上限。[国标: GB/T 51346-2019][理念参考: Waterfront public space 2021]

- 严禁把市中心/滨水留白地全改成高密火柴盒或让高层板楼堵死视线/通风廊道 → 视觉污染、热岛与公共空间丧失 → 保留 ≥3 条 80 m 视线通廊且廊道内不超视点高度，通风廊道 ≥100 m 连续，关键视点由 `carto-visual-inspector` 出图。[论文: Visual pollution / view corridors][论文: CFD-GIS ventilation corridors 2018]

- 严禁高密住宅/地标/枢纽/大商业在 v/c >0.85、未人工确认或盲区时放行 → 拥堵瘫痪与搬家潮 → 执行 TIA 硬门禁（≤2 完整街坊、人口 ≤10%–15%、0 人口 bootstrap ≤1200、v/c 人工确认 ≤0.85），盲区保持 `UNOBSERVABLE_MANUAL_CHECK` 并人工查道路面板。[工具: audit_city_systems.py][工具: audit_multimodal_transit.py]

- 严禁用端点弦线估算或未完成全城扫描替代 v/c/视觉余量证明 → 假余量放行、事故后才发现瓶颈 → `ENDPOINTS_ONLY` 须人工截图复核并单独传 `--manual-check-confirm road_centerline_geometry`，不得以其它指标清单替代，也不得以端点弦线判绿灯。[工具: audit_multimodal_transit.py][人工接管]

- 严禁重卡禁行不配替代货运走廊、燃油禁行不配公交/P+R，或一边路边停车收费一边保留主干路路内停车 → 商业窒息、供应链断裂、拥堵转移 → 同步规划替代货运走廊/公交覆盖+P+R，取消快速路/主干路/交叉口功能区/公交专用道/人行道/消防通道路内停车，外围 P+R 低费。[国标: GB/T 51149-2016][工具: audit_road_hierarchy.py]

- 严禁全域一刀切高税/撒胡椒面式补贴，或在冷却期内因短期波动误回滚与反调 → 财政/地价/投资震荡 → 用豪宅税/空置税/地价税精准平抑、负税补贴定向补供应链短板；调税/票价 2 月、轨交/立交 3 月、学校 6 月冷却内只观察 `IN_COOLDOWN`，仅 T1 红线走 `T1_REDLINE_OVERRIDE`。[工具: forecast_trends.py][国标: GB/T 51149-2016]

- 严禁 20 万+人口且模拟速度 ≤1x 时并发多批重型施工/截图，或单工单 >20 个道路/分区步骤 → 模拟卡死、寻路雪崩、帧率 <20 FPS → 暂停大范围施工，小步施工 ≤20 步/批、每 2–3 批存档与 KPI 采样、降画面/阴影/人口细节、禁止并发重任务；FPS<20 冻结新增高密分区/大型场站。[机制: cities2-kb 性能经验][机制: cities2-kb 性能经验]

- 严禁在 >12% 生态护坡划建设用地、在 6%–12% 台地建高密/大开挖，或漏传 `--z-layer` 把默认 0m 当有效登记 → 滑坡/排水失败/跨层冲突 → 按地形分级选址，>12% 禁建，6%–12% 仅低密顺坡退台；`spatial_registry.py check X Z --z-layer <层>` 必须显式传层并报告同层/跨层冲突报审，不静默放行。[工具: find_buildable_zone.py][工具: spatial_registry.py]

- 严禁未获人类市长批准就先派 `builder-ops` 拆改建成区/滨水天际线/海岸/水坝/大型地标 → T0 越权与不可逆破坏 → 未批准只出方案图/审计报告；重大定位给 2 个备选坐标+影响说明，先存档基准槽再等确认。[人工接管]

- 严禁用加公园/商业/地标旅游加成掩盖污染/给排水/噪声健康负分 → 健康类问题拖成 T1 红线 → 先按 07/09 治污染源、给排水与噪声，再评估地标全局增益、建造费与维护费；`HEALTH_DEFICIT` 未清不批新地标。[工具: audit_city_systems.py][机制: cities2-kb v1.7]

- 严禁把人口 <20 万或当前 FPS≥20 当作永久性能安全 → 人口增长与大型场站落地后寻路成本突增、卡顿复发 → 每 2–3 批及每次大型开发后复核 FPS、模拟速度、断头路/冗余匝道与人口阈值，提前精简低效线路。[机制: cities2-kb 性能经验]

- 严禁把 TOD 简化成站点画高密圈却挤占绿地/公共设施或不配频次与可负担票价 → 居民仍开车、公共设施与绿地被挤占，TOD 失效 → 站点 400–800 m 协调圈内混合开发同时配可负担住房、绿地/公共设施与可负担公交频次，15 分钟生活圈 ≥5 hm² 公园不被挤占。[论文: Transit-Oriented Development 2022][国标: GB 50180-2018]

- 严禁把学位饱和度等 `MANUAL_SUPPLIED_UNVERIFIED` 字段当作 source_direct 绿灯放行高密住宅 → 学校爆满、搬家潮与代际服务断档 → 正式 build 前查游戏内教育面板实测并由 08 分册复核；>85% 纳入下一轮 CAPEX，>100% 立即扩建后再议新增高密。[工具: audit_city_systems.py][工具: source_contract.py]

## 9. 跨局联动触发条件

| 联动对象 | 触发阈值/条件 | 先查工具 | 放行否决条件 |
|---|---|---|---|
| 01 路网骨架 | 重大片区定位/路网形态二选一、新主干路/立交/跨河桥、TIA 周边 v/c、地标 300 m 接驳 | `audit_road_hierarchy.py`、`audit_multimodal_transit.py`、`run_audit.py --profile traffic` | v/c >0.85 或未人工确认、`ENDPOINTS_ONLY` 未人工复核、无 2 个备选方案或未批即否决；快速路未只接立交、断头路/单通道未清零不批。[论文: Resilient by design][国标: GB/T 51328-2018] |
| 02 轨交公交 | TOD 站点 400–800 m 高密、燃油禁行需公交/轨交覆盖+P+R、地标 300 m 公交接驳、新轨交/立交冷却 3 月 | `audit_multimodal_transit.py`、`check_service_coverage.py`（`metro=800 m`、`bus_stop=300/500 m`）、`forecast_trends.py` | TOD 只画高密圈不配频次/票价/绿地/公共设施、公交覆盖不足或未配 P+R 就启用燃油禁行否决；冷却期内非 T1 不得回滚/反调。[论文: Transit-Oriented Development 2022][国标: GB/T 51328-2018] |
| 04 货运港口 | 重卡禁行、港口/机场/货运枢纽选址、替代货运走廊、敏感区 500 m 污染/150 m 噪声 | `audit_city_systems.py`、`audit_road_hierarchy.py`、`cs2_gridmap` | 无替代货运走廊即启用重卡禁行否决；居住/学校/医院落在 500 m 污染或 150 m 噪声内、货运穿越居住片区未消除否决。[国标: GB/T 50337-2018][工具: audit_road_hierarchy.py] |
| 05 用地住房 | 高密住宅/地标商业/新片区总规、TIA（≤2 街坊、人口 ≤10%–15%、bootstrap ≤1200、v/c ≤0.85）、滨水 50–100 m/24 m、15 分钟 ≥5 hm² 公园 | `audit_city_systems.py`（`tia_admission`）、`find_buildable_zone.py`、`check_service_coverage.py` | TIA 任一条件缺失/超限/v/c 未人工确认否决；滨水贴岸高密/工业/仓储、突破 24 m、占留白、>12% 坡度建设用地否决；未按 05 分期与 TIA 不批新片区。[国标: GB 50180-2018][工具: audit_city_systems.py] |
| 06 经济财政 | 调税/票价/补贴/地价政策、地标/公园 CAPEX/OPEX、冷却期 2/3/6 月、现金 <0 或 OPEX >85% | `run_audit.py --profile economy`、`forecast_trends.py` | 现金 <0 或月支出/收入 >85% 仍上高维护费地标未融资否决；冷却期内非 T1 回滚/反调否决；全域一刀切高税/无目标撒补贴否决。[国标: GB/T 51149-2016][工具: forecast_trends.py] |
| 07 能源市政 | 新高密分区/大型场站/地标/政策；40 MW、变电站 >85%/95%、实测冬季备用 <20%、垃圾负载 >80/85/95%、溢流、高级工业污染治理 | `audit_city_systems.py`、`forecast_trends.py` | 实测冬季备用 <20%、变电站负载 >85% 未扩容、水/污水/垃圾负载 ≥85% 未扩容、垃圾溢流未解除即启用高级工业污染治理、峰值 >40 MW 而变电站 <2/无高压环网均否决。[国标: GB/T 50293-2014][机制: cities2-kb] |
| 08 公共服务 | 15 分钟生活圈设施/学位/医院/≥5 hm² 公园/福祉负分；学位 >85% 黄/>100% 红；学校医院 1 类声环境保护 | `check_service_coverage.py`、`audit_city_systems.py`、`carto-visual-inspector` | 学位 >100% 或 >85% 未扩容、15 分钟设施/公园缺口未补、学校医院落噪声 50 m/污染缓冲内、健康负分未清即增加高密人口否决；学位 `MANUAL_SUPPLIED_UNVERIFIED` 未实测不得当绿灯；不得用公园/商业掩盖健康负分。[国标: GB 50180-2018][工具: check_service_coverage.py] |
| 09 生态韧性 | 地标噪声退界 ≥50 m、通风廊道 ≥100 m、滨水 50–100 m、电厂 800 m/焚烧填埋 1000 m、坡度 >12%、水坝/海岸/填海/地形平整 | `audit_city_systems.py`、`find_buildable_zone.py`、`carto-visual-inspector` | 缓冲/噪声/视线/通风廊道被挡、生态护坡划建设、未过 T0 的滨水天际线/海岸/水坝/地形平整均否决；地标/枢纽不得先建后补污染治理。[国标: GB 3096-2008][国标: GB/T 51346-2019] |
| T0 人类市长 | 重大片区定位/路网形态、大型地标/体育场/机场/港口/电站、滨水天际线/海堤/桥梁外观/保留山体湿地古树公园留白、拆建成区/迁市政/大改造、水坝/海岸/填海/地形平整 | `logs/save-profile.json`（`aesthetic_redlines`）、`carto-visual-inspector` 出图、2 个备选方案 | 未登记 `aesthetic_redlines`、未给 2 个备选坐标/方案、未存档基准槽、未获人类签字即派 `builder-ops` 一律否决；未批只能出方案图/审计报告。[人工接管][理念参考: Waterfront public space 2021] |

- 联动执行序：先 05/01 定选址、形态与 TIA → 07/09 核生命线/污染/噪声/通风/坡度 → 02/04/08 核接驳/货运替代/公共服务 → 06 核财政/冷却 → 10 汇总美学红线、政策组合与算力评估 → 提交 T0 审批；任一否决项未清零不得派 `builder-ops`。[工具: run_audit.py --profile full]

- 跨册证据一致性：10 输出的 TIA/v/c 盲区、`ENDPOINTS_ONLY`、`IN_COOLDOWN`/`T1_REDLINE_OVERRIDE`、5 项 KPI 对比（现金流/RCI/拥堵/幸福度/人口）与 `save_id`/`run_id`/`synthetic`/`revision` 必须同源同 revision，不得在跨册引用时改写为绿灯或复用旧 revision 地图/审计。[工具: run_audit.py / source_contract.py]

## 10. 0–5000 人冷启动开荒与人机手操接力（本专业）

- 冷启动前置：先锁定 finite/unlimited 模式并读 `logs/save-profile.json` 的 `aesthetic_redlines` 与既有 `audit_summary.json`；红线未登记先请人类市长填留白/限高/风貌并给 2 个备选方案；记录 `revision` 与 `save_id`/`run_id`/`synthetic`；未锁定模式不派施工工单。[工具: detect_game_mode.py / logs/save-profile.json][人工接管]

- 市政走廊与水电先行：路网/绿廊/市政走廊一次预留，给排水、电力、通信管线随道路同沟预埋（共同走廊），并按 07 分册先核电源/抽水站/污水出口/垃圾去向再划住宅工业；不先建楼后补管线或让管线占绿廊/视线通廊；跨河/跨铁路生命线预留 2 条独立通道，复杂地下/管线节点标 `[人工接管]`。[工具: find_buildable_zone.py][人工接管]

- 形态与留白先行：首期选址优先 ≤6% 核心平地（`find_buildable_zone.py`），先划入保护清单：滨水 50–100 m 公共绿带/低密带与 24 m 限高、≥3 条 80 m 视线通廊、≥100 m 连续通风绿廊、15 分钟生活圈 ≥5 hm² 公园/城市客厅预留；重大片区定位与路网形态给方格/环放射/混合 2 个备选方案由市长拍板，不强推纯功利方格网。[工具: find_buildable_zone.py][国标: GB 50180-2018][人工接管]

- 起步强度：0–5000 人阶段以低/中密起步，不新开高密住宅大盘；单次高密住宅 ≤2 完整街坊、人口增量 ≤现有人口 10%–15%（0 人口 bootstrap ≤1200）、周边 v/c 人工确认 ≤0.85 才准 TIA 放行；大学/大医院/大枢纽/放大型地标商业先给 2 个备选坐标+交通/环境影响并走 System 2 与 T0。[工具: audit_city_systems.py][工具: check_service_coverage.py][人工接管]

- 政策起步：首期优先低冲击政策（自行车推广+受保护自行车道、外围 P+R 低费/核心区按需收费），重卡/燃油禁行只在替代货运走廊或高覆盖公交/轨交+P+R 就绪后启用；税收以精准工具稳地价/空置、负税补贴定向补供应链短板，不搞全域高税；每次政策变更前后用 `snapshot-analyst` 对比 5 项 KPI（现金流/RCI/拥堵/幸福度/人口），恶化评估回滚，冷却期内只记录观察。[国标: GB/T 51149-2016][工具: forecast_trends.py]

- 算力护栏：0–5000 人也按每批 `builder-ops` 工单 ≤20 个道路/分区步骤、每 2–3 批存档与 KPI 采样；人口 >20 万后按 5 条寻路原则控断头路/匝道/分区层级过密/单行迷宫/TOD 换乘；游戏速度 ≤1x 且人口 >20 万暂停大范围施工，降画面/阴影/人口细节，禁止并发重模拟/截图；FPS<20 或明显卡顿冻结新增高密分区/大型场站并精简低效线路与冗余匝道。[机制: cities2-kb 性能经验][机制: cities2-kb 性能经验]

- 人机接力：人类市长/操作者只需用自然语言给出目标或手改道路、分区、政策、地形，禁止要求人类在提示词里手写 `.py` 脚本名或技术参数；主控映射本册工具与子 Agent。人类手改后必须递增 `revision`，按新 `save_id`/`run_id`/`synthetic`/`revision` 全量重扫；模式画像按 `save_id`+`synthetic` 持久可跨 revision 复用，但 current audit、地图、`spatial-registry` 空间项与 timeseries 必须同 revision，旧 revision 一律作废，禁止增量拼接。[工具: run_audit.py / source_contract.py][人工接管]

- 审批红线与提案卡：拆除建成区、改核心主干路/立交、动滨水天际线/绿地/留白、开新片区总规、水坝/海岸/地形平整、放大型地标/大改造一律先暂停请示人类市长，给 2 个备选方案；不支持的操作标 `[人工接管]`；20 行提案卡必须列美学/审批项坐标示意、政策组合与替代通道、TIA/v/c 证据、5 项 KPI 前后、CPU/FPS/模拟速度观测、需人类签字项与来源盲区。[人工接管][理念参考: Waterfront public space 2021]

## 11. 补充验收清单（边界/联动/冷启动）

- [ ] 核 `aesthetic_redlines`：已从 `logs/save-profile.json` 读取并登记留白/限高/风貌；缺失时已请人类市长填写，未按默认值开建。[工具: detect_game_mode.py / logs/save-profile.json][人工接管]

- [ ] 核公园/生活圈：每 15 分钟生活圈 ≥1 处 ≥5 hm² 公园/广场，5/10/15 分钟 0.4/1.0/5.0 hm² 与 300/500/1000 m 服务半径、面积与半径同时达标，滨水/市中心留白未被高密火柴盒挤占。[国标: GB 50180-2018][工具: check_service_coverage.py]

- [ ] 核 TOD 与教育：站点 400–800 m 协调圈配混合开发+可负担住房+绿地/公共设施+公交频次票价；学位 `MANUAL_SUPPLIED_UNVERIFIED` 字段已经游戏内面板实测/08 复核，>85% 已列 CAPEX、>100% 已扩建或未新增高密。[论文: Transit-Oriented Development 2022][工具: source_contract.py]

- [ ] 核滨水 50–100 m（6–13 格）公共绿地/低密带与 24 m 限高；梯度拔高外移 400–800 m、每级高差 ≤50% 且不超人类高度上限。[国标: GB/T 51346-2019]

- [ ] 核 ≥3 条 ×80 m 视线通廊、关键视点 `carto-visual-inspector` 出图、廊道内建筑不超视点高度；未出图时标 `UNOBSERVABLE_MANUAL_CHECK`。[论文: Visual pollution / view corridors][人工接管]

- [ ] 核地形坡度三级与 `z_layer`：≤6% 核心平地、6%–12% 仅低密台地、>12% 生态禁建；`spatial_registry.py check X Z --z-layer <层>` 必须显式传层位，跨层冲突报审不静默放行，未把漏传 `--z-layer` 默认写入的 0m 当有效登记。[工具: find_buildable_zone.py][工具: spatial_registry.py]

- [ ] 核 TIA：`tia_admission.build_allowed=true` 且 ≤2 完整街坊、人口 ≤10%–15%（bootstrap ≤1200）、v/c 人工确认 ≤0.85；未用事后 max(1200,20%)/max(2400,35%) 告警替代准入。[工具: audit_city_systems.py][人工接管]

- [ ] 核 v/c 盲区已 `UNOBSERVABLE_MANUAL_CHECK` 并附道路面板/截图；`ENDPOINTS_ONLY` 已人工截图并单独 `--manual-check-confirm road_centerline_geometry`。[工具: audit_multimodal_transit.py][人工接管]

- [ ] 核禁行/停车政策：重卡禁行配替代货运走廊、燃油禁行配公交/轨交+P+R、主干路/交叉口功能区/公交专用道/人行道/消防通道无路内停车、外围 P+R 低费。[国标: GB/T 51149-2016][工具: audit_road_hierarchy.py]

- [ ] 核冷却与财政：调税/票价 2 月、轨交/立交 3 月、学校 6 月冷却内为 `IN_COOLDOWN`/`rollback_blocked=true`；仅 T1 红线走 `T1_REDLINE_OVERRIDE`；现金 <0 或 OPEX >85% 时未上高维护费项目。[工具: forecast_trends.py]

- [ ] 核每批施工 ≤20 个道路/分区步骤、每 2–3 批存档与 KPI 采样；>20 万人口且速度 ≤1x 时已暂停大范围施工/禁止并发重模拟截图；FPS<20 已冻结新增高密与大型场站。[机制: cities2-kb 性能经验]

- [ ] 核人类手改后 `revision` 已递增并全量重扫，旧 revision audit/地图/`spatial-registry` 空间项作废；模式画像可跨 revision 复用但 current 产物必须同 revision。[工具: run_audit.py / source_contract.py]

- [ ] 核审批：滨水天际线/海堤/桥梁外观/保留山体湿地古树公园留白/拆建成区/迁市政/水坝/海岸/填海/地形平整/大型地标均有 2 个备选方案与人类市长签字，未先派 `builder-ops`。[人工接管]

## 12. 来源缺口与人工复核

- `aesthetic_redlines`、市长留白/限高/风貌与审批签字不属于 CS2MCP 可读字段，只来自 `logs/save-profile.json` 与人类市长确认；缺项必须标 `UNOBSERVABLE_MANUAL_CHECK` 并请示，不得默认。[工具: source_contract.py][人工接管]

- `/state` 只给 `flowPercent` 不给 v/c 与排队米数；TIA 周边 v/c 须人工查游戏内道路面板/截图确认；盲区未确认即不得放行，不得用弦线或未完成扫描补齐。[工具: source_contract.py][人工接管]

- 视觉形态、滨水天际线、视线通廊遮挡、通风廊道连续性、留白与绿量需 `carto-visual-inspector` 2D 专题图/截图与人工视觉复核，距离表不能替代视觉结论。[工具: carto-visual-inspector][论文: Visual pollution / view corridors]

- 帧率、模拟速度、游戏速度、CPU 寻路压力无稳定快照直读口径，需人工查看性能面板/截图并记录采样时间与人口、revision；未采样时不得报算力绿灯。[机制: cities2-kb 性能经验][人工接管]

- 政策效果与冷却依赖 `logs/metrics/timeseries.jsonl` 中 interventions 记录与 `forecast_trends.py` 输出；缺记录时冷却状态不可判定，按保守只观察处理并补记录，不得凭短期波动回滚。[工具: forecast_trends.py]

- [ ] 覆盖/健康门禁：仅 `--profile full` 且 19 个 `FULL_REQUIRED_BLOCKS`（`state`/`city_overview`/`budget`/`demand`/`services`/`labor`/`roads`/`buildings`/`terrain`/`gridmaps`/`zoning`/`notifications`/`traffic`/`vehicles`/`road_graph`/`transit_stops`/`transit_lines`/`production`/`resources`）齐全且列表计数一致可输出施工放行语义 `build_allowed`；缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行；任一专项 `health_ok=false` 阻断 build；`service_coverage` 无需求点仅人口 0–5000 为 BOOTSTRAP、人口缺失或 >5000（含 26000）为 DATA_MISSING 且 health_ok=false；`economy_mode` 画像跨 revision 持久、`profile.revision` 仅最近确认不因与 summary revision 不同而阻断，current 审计/地图/时序/决策同 revision；显式 `--run-id` 严格单 run、缺省同 save_id+synthetic 多 run 历史参与斜率，dashboard 仅画像 profile-only 也须完整 run_id。 [工具: run_audit.py][工具: validate_snapshot_schema.py]
