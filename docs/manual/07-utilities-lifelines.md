# 07 能源与市政生命线（utilities-grid-agent）

> 目标：40 MW 低压瓶颈零发生、N-1 冗余、冬季取暖峰值安全、给排水流向隔离、邮政/电信/环卫闭环。

## 1. 电力硬规矩（cities2-kb 机制）

- 道路内置低压电缆有 40 MW 级输电瓶颈；高密度 CBD/工业区必须高压环网 + 多点变电站分片降压。[机制: cities2-kb electricitynetwork / cablecapacity]

- 变电站负载：>85% 黄灯、>95% 红灯；每座变电站预留 110 kV 进线/高压走廊与扩容空间。

- 高压环网：双电源/环网供电、N-1 准则；重要用户（医院/水厂/消防/轨交/数据中心）双回路。[国标: GB/T 50293-2014]

- 冬季取暖峰值（`audit_city_systems.py`）：source-aligned 无实测 `winter_peak_demand_mw` 时，实测字段 `winter_peak_demand_mw`/`winter_reserve_pct`/`generation_reserve_pct` 必须为 `null` 且 `winter_peak_status=UNOBSERVABLE`（`ELECTRICITY_WINTER_PEAK_UNOBSERVABLE`）；`estimated_winter_peak_demand_mw`/`estimated_winter_reserve_pct`（按当前峰值 ×1.25）只作诊断参考，**不得**据估算 <20% 触发预警、<0% 触发红灯，也不得据估算 ≥20% 报绿灯，须人工查看电力面板取得实测后复核。仅 legacy 非 source-aligned 旧夹具保留 `winter_peak_status=ESTIMATED` 的旧阈值诊断，回执须明确标 legacy 且不得用于真机放行。

- 夏季高温/寒潮：温度 ≤0°C 或 ≥32°C 触发季节峰值预警，每期复查电力负载。[工具常量]

- 光伏阴天折减（v1.7）：太阳能阴天出力 -25%；净装机 = 非光电源 + 光伏×0.75。source-aligned 无实测冬季峰值时 `cloudy_winter_reserve_pct` 为 `null`/`cloudy_winter_reserve_status=UNOBSERVABLE`，估算仅存于 `estimated_cloudy_winter_reserve_pct` 诊断（advisory），不得据估算 <20% 或不足以预警/红灯/绿灯；仅当有实测冬季峰值（或 legacy 旧夹具）才参与 `SOLAR_CLOUDY_WINTER_SHORTFALL` 阈值判定。太阳能装机不等于可靠容量。

- 跨区购电/储能：当本地净装机不足时，先建输电互联/储能，再谈新增高耗能分区。

- 扩容节奏：负载 ≥80% 启动规划、≥85% 施工、≥95% 立即投运。

## 2. 给水与排水

- 供水容量硬口径（CS2 可判）：取 `cs2_city_services.water` 的 `freshCapacity`/`freshConsumption`（及 `freshImport`/`freshExport` 流向）计算余量与负载率；负载 ≥80% 扩容、≥85% 预警、≥95% 红灯，`freshCapacity≤0` 直接 critical（`city_growth_check.py`）。人均综合生活用水 150–400 L/(人·d)、供水普及率/保证率 ≥95%（重要城市 ≥97%）为 GB 50282 现实规划背景，CS2 不模拟人均定额/普及率/保证率/漏损，不作硬门槛或红绿灯。[国标: GB 50282-2016][工具: scripts/source_contract.py]

- 水源冗余：以快照取水/抽水设施数量与 `cs2_gridmap`/`cs2_terrain` 水源位置人工复核，至少保留 2 处独立取水点或等效外部购水通道（`freshImport`/`freshExport` 可核）；CS2 无“应急供水能力 ≥设计水量 30%”字段，该数值仅作现实背景，不作硬门槛。[国标: GB 50282-2016][工具: source_contract.py]

- 给排流向隔离（流向为 blind 字段，须人工核对地形/面板/截图）：取水口在城区/污水厂上游；污水厂/排污口在城区下游；取水口 500 m 内禁止污染源/排污口（`audit_city_systems.py` 硬红线），周边 200 m 仅规划参考；不得凭平面距离猜上下游。[国标: GB 50318-2017][国标: GB 50282-2016][工具: source_contract.py]

- 地下水：抽水站远离工业渗漏区、垃圾填埋与污水厂；不得在污染羽流下游抽地下水。

- 排水容量口径：CS2 不模拟雨污分流制/合流制，不以“雨污分流”作游戏内硬判据；改判 `cs2_city_services.water.sewageCapacity`/`sewageConsumption`（含 `sewageExport` 流向）负载率 ≥80%/≥85%/≥95%，容量 ≤0 直接 critical；污水厂距居住/公共建筑 ≥300 m、下风向由 `audit_city_systems.py` 污染/噪声缓冲核验。[国标: GB 50318-2017][工具: source_contract.py]

- 负载：水（freshConsumption/freshCapacity）与污水（sewageConsumption/sewageCapacity）负载 ≥80% 扩容、≥85% 预警、≥95% 红灯；抽水站/污水厂必须在清洁水源与下游（流向 blind，人工核对）。

## 3. 垃圾与二次污染（v1.7 联动）

- 垃圾处理负载 ≥80% 扩容、≥85% 预警、≥95% 红灯；未清运垃圾积压触发地表/空气二次污染红灯。[机制: cities2-kb v1.7][工具]

- 回收/转运站 ≥300 m、焚烧/填埋 ≥1000 m 距居住区，且下风向；缓冲带内不得划住宅/学校/医院。

- 垃圾积压期间禁止启用“高级工业污染治理”政策（会增加垃圾/需处理余量）；先扩容垃圾处理，再评估政策。[机制: v1.7 跨系统耦合][INDEX 联审规则]

- 回收中心服务半径 ≤800 m（100 格）覆盖建成区；垃圾清运绕开拥堵主干路。

## 4. 邮政三级闭环（v1.7）

- 三级：信箱 → 邮局 → 分拣中心；分拣中心减少长途邮车数量、提升覆盖；每片区至少 1 邮局 + 足够信箱。

- 邮政不足 → 市民福祉下降（Mail 因子为负）→ 犯罪风险上升；不得用警察局替代邮政。[机制: cities2-kb v1.7][工具: LOW_WELLBEING_CRIME_LINK]

- 覆盖目标：邮局服务半径 ≤1000 m（125 格）；高密区每 2–3 km² 1 处；分拣中心靠近高速/货站。

- 负载：邮政/分拣能力达到 80% 提前扩容。

## 5. 电信与卫星上行站（v1.7）

- 高密度办公/商业区必须核查电信塔/网络覆盖率；网络不足会限制办公/高密度升级。[机制: cities2-kb v1.7]

- 电信塔覆盖：高密办公/商业 ≥95%；住宅/工业 ≥85%；覆盖盲区补塔或升级。
- 卫星上行站战略优先级：+50 娱乐、+20% 网络、+10% 吸引力；[机制: cities2-kb v1.7] 放在高教/办公/旅游片区，配稳定电力（双回路）并远离噪声/污染。
- 数据中心/服务器农场：高耗电，必须靠近高压环网与变电站；不得接入 40 MW 低压瓶颈区。

## 6. 通信/道路与管线协同
- 道路带电力/水管；所有扩容与道路同步，避免“先住人后通水电”。
- 施工前查 `cs2_gridmap`（地下水/污染层）与 `cs2_terrain`（水体/标高）；管线冲突以 `[人工接管]` 标注。
- 关键生命线（水厂、污水厂、主变电站、电信/卫星站）每片区至少 2 条独立道路通道。

## 7. 20 行提案卡字段
- 电力：实测峰值/实测冬季峰值（无实测标 UNOBSERVABLE，估算仅列 estimated_* 诊断）/净装机（含光伏阴天）/备用 %/变电站负载 %/高压环网缺口。
- 水/污水/垃圾/邮政/电信：负载 %、服务半径缺口、污染越线；建议扩容地点与容量；跨册联动（09 污染/政策）与需审批项。

## 逐项验收清单（Checklist，供 20 行提案卡引用）
- [ ] 道路内置低压电缆有 40 MW 级输电瓶颈；高密度 CBD/工业区必须高压环网 + 多点变电站分片降压。[机制: cities2-kb electricitynetwork / cablecapacity]

- [ ] 变电站负载：>85% 黄灯、>95% 红灯；每座变电站预留 110 kV 进线/高压走廊与扩容空间。

- [ ] 高压环网：双电源/环网供电、N-1 准则；重要用户（医院/水厂/消防/轨交/数据中心）双回路。[国标: GB/T 50293-2014]

- [ ] 冬季取暖峰值（`audit_city_systems.py`）：source-aligned 无实测 `winter_peak_demand_mw` 时，实测字段 `winter_peak_demand_mw`/`winter_reserve_pct`/`generation_reserve_pct` 必须为 `null` 且 `winter_peak_status=UNOBSERVABLE`（`ELECTRICITY_WINTER_PEAK_UNOBSERVABLE`）；`estimated_winter_peak_demand_mw`/`estimated_winter_reserve_pct`（按当前峰值 ×1.25）只作诊断参考，**不得**据估算 <20% 触发预警、<0% 触发红灯，也不得据估算 ≥20% 报绿灯，须人工查看电力面板取得实测后复核。仅 legacy 非 source-aligned 旧夹具保留 `winter_peak_status=ESTIMATED` 的旧阈值诊断，回执须明确标 legacy 且不得用于真机放行。

- [ ] 夏季高温/寒潮：温度 ≤0°C 或 ≥32°C 触发季节峰值预警，每期复查电力负载。[工具常量]

- [ ] 光伏阴天折减（v1.7）：太阳能阴天出力 -25%；净装机 = 非光电源 + 光伏×0.75。source-aligned 无实测冬季峰值时 `cloudy_winter_reserve_pct` 为 `null`/`cloudy_winter_reserve_status=UNOBSERVABLE`，估算仅存于 `estimated_cloudy_winter_reserve_pct` 诊断（advisory），不得据估算 <20% 或不足以预警/红灯/绿灯；仅当有实测冬季峰值（或 legacy 旧夹具）才参与 `SOLAR_CLOUDY_WINTER_SHORTFALL` 阈值判定。太阳能装机不等于可靠容量。

- [ ] 扩容节奏：负载 ≥80% 启动规划、≥85% 施工、≥95% 立即投运。

- [ ] 供水容量硬口径：`freshCapacity`/`freshConsumption`（含 freshImport/freshExport）负载 ≥80%/≥85%/≥95%；人均用水 150–400 L/(人·d)、普及率/保证率等现实标准仅背景，不作硬门槛。[国标: GB 50282-2016][工具: source_contract.py]

- [ ] 水源冗余：至少 2 处独立取水点或等效外部购水（freshImport/freshExport），人工/地形核对；30% 应急供水为现实背景，非 CS2 硬门槛。[国标: GB 50282-2016]

- [ ] 给排流向隔离（blind 人工核对）：取水口置城区/污水厂上游，污水厂/排污口置下游；取水口 500 m 内禁污染源/排污口，周边 200 m 仅规划参考。[国标: GB 50318-2017][国标: GB 50282-2016]

- [ ] 排水容量：不以雨污分流作 CS2 判据；核 `sewageCapacity`/`sewageConsumption`（含 sewageExport）负载 ≥80%/≥85%/≥95% 与污水厂 ≥300 m、下风向。[国标: GB 50318-2017][工具: source_contract.py]

- [ ] 负载：水/污水按 freshConsumption/freshCapacity、sewageConsumption/sewageCapacity 负载 ≥80%/≥85%/≥95%；抽水站/污水厂在清洁水源与下游。[工具: source_contract.py]

- [ ] 垃圾处理负载 ≥80% 扩容、≥85% 预警、≥95% 红灯；未清运垃圾积压触发地表/空气二次污染红灯。[机制: cities2-kb v1.7][工具]

- [ ] 回收/转运站 ≥300 m、焚烧/填埋 ≥1000 m 距居住区，且下风向；缓冲带内不得划住宅/学校/医院。

- [ ] 垃圾积压期间禁止启用“高级工业污染治理”政策（会增加垃圾/需处理余量）；先扩容垃圾处理，再评估政策。[机制: v1.7 跨系统耦合][INDEX 联审规则]

- [ ] 回收中心服务半径 ≤800 m（100 格）覆盖建成区；垃圾清运绕开拥堵主干路。

- [ ] 三级：信箱 → 邮局 → 分拣中心；分拣中心减少长途邮车数量、提升覆盖；每片区至少 1 邮局 + 足够信箱。

- [ ] 邮政不足 → 市民福祉下降（Mail 因子为负）→ 犯罪风险上升；不得用警察局替代邮政。[机制: cities2-kb v1.7][工具: LOW_WELLBEING_CRIME_LINK]

- [ ] 覆盖目标：邮局服务半径 ≤1000 m（125 格）；高密区每 2–3 km² 1 处；分拣中心靠近高速/货站。

- [ ] 负载：邮政/分拣能力达到 80% 提前扩容。

- [ ] 高密度办公/商业区必须核查电信塔/网络覆盖率；网络不足会限制办公/高密度升级。[机制: cities2-kb v1.7]

- [ ] 电信塔覆盖：高密办公/商业 ≥95%；住宅/工业 ≥85%；覆盖盲区补塔或升级。

- [ ] 卫星上行站战略优先级：+50 娱乐、+20% 网络、+10% 吸引力；[机制: cities2-kb v1.7] 放在高教/办公/旅游片区，配稳定电力（双回路）并远离噪声/污染。

- [ ] 数据中心/服务器农场：高耗电，必须靠近高压环网与变电站；不得接入 40 MW 低压瓶颈区。

- [ ] 施工前查 `cs2_gridmap`（地下水/污染层）与 `cs2_terrain`（水体/标高）；管线冲突以 `[人工接管]` 标注。

- [ ] 关键生命线（水厂、污水厂、主变电站、电信/卫星站）每片区至少 2 条独立道路通道。

- [ ] 水/污水/垃圾/邮政/电信：负载 %、服务半径缺口、污染越线；建议扩容地点与容量；跨册联动（09 污染/政策）与需审批项。

## 8. 边界与例外（工具口径/实测门槛）

- 电力低压瓶颈边界：`audit_city_systems.py` 仅在 `peak_demand_mw > 40.0` 且（变电站 `<2` 座或 `high_voltage_ring=false`）时输出 `LOW_VOLTAGE_40MW_BOTTLENECK_RISK`（high）；总峰值超过变电站总容量 `90%` 输出 `SUBSTATION_CAPACITY_SHORTAGE`（critical）；`capacity_mw=0` 而 `load_mw>0` 的变电站按 100% 计红灯。[工具: audit_city_systems.py]

- 变电站负载口径：按 `load_mw/capacity_mw` 逐座计算；`>85%` 黄灯（medium）、`>95%` 红灯（critical）出 `SUBSTATION_PRESSURE`；每座预留 110 kV 进线/高压走廊，重要用户双电源/双回路。[工具: audit_city_systems.py][国标: GB/T 50293-2014]

- 冬季实测门槛：仅 `winter_peak_demand_mw` 为正数值时判 `winter_peak_status=MEASURED`，才参与 `ELECTRICITY_RESERVE_LOW`（备用 `<20%` medium、`<10%` high）与 `ELECTRICITY_WINTER_SHORTAGE`（备用/发电裕度 `<0` critical）；无实测的 source-aligned 只出 `ELECTRICITY_WINTER_PEAK_UNOBSERVABLE`（advisory），实测字段保持 `null`，不生成可放行绿灯。[工具: audit_city_systems.py][工具: source_contract.py]

- 估算只读诊断：`estimated_winter_peak_demand_mw`（当前峰值 ×1.25）、`estimated_winter_reserve_pct`、`estimated_generation_reserve_pct`、`estimated_cloudy_winter_reserve_pct` 仅供人工定位风险；估算 `<20%` 只提示立即查看游戏内电力面板，不得触发实测红灯，也不得据估算 `≥20%` 报绿灯。仅 legacy 非 source-aligned 旧夹具保留 `ESTIMATED` 旧行为，回执须标 legacy 且不得用于真机放行。[工具: audit_city_systems.py]

- 光伏阴天边界：仅当 `solar_capacity_mw>0` 或 `cloudy/weather=cloudy` 才计算 `solar_cloudy_effective_mw`；净装机 = 非光装机 + 光伏×0.75，缺 `non_solar_capacity_mw` 时按 `max(0, capacity_mw-solar_capacity_mw)` 回推；有实测冬季峰值才出 `SOLAR_CLOUDY_WINTER_SHORTFALL`（净装机<冬季峰值为 critical，仅备用<20% 为 high），无实测仅出 `SOLAR_CLOUDY_WINTER_ESTIMATE_SHORTFALL` advisory。[工具: audit_city_systems.py][机制: cities2-kb v1.7]

- 季节触发：`temperature_c ≤0` 或 `≥32`，或 `season` 为 winter/summer/冬/夏 → `SEASONAL_PEAK_ALERT`（advisory），提示每周期复查电力负载；该提示不替代实测冬季峰值判定。[工具: audit_city_systems.py]

- 取水口水源红线：任一 `WATER_RISK_KINDS`（工业/重工业/填埋/焚烧/污水/电厂）距取水口 `<500 m` → `WATER_INTAKE_CONTAMINATION_RISK`（critical），优先于所有缓冲距离判定；取水口必须位于城区与污水厂上游，污水厂/排污口在下游。[工具: audit_city_systems.py][国标: GB 50282-2016][国标: GB 50318-2017]

- 给排水/垃圾/邮政/电信实测门槛：水/污水按 `freshCapacity`/`freshConsumption`、`sewageCapacity`/`sewageConsumption` 负载 ≥80% 扩容、≥85% 预警、≥95% 红灯；垃圾 `garbage.accumulationRate` 为 source_direct，但处理能力/积压/溢流为 blind（`services.garbage` 无 capacity 字段），不得虚构容量算红绿，须人工查垃圾面板并标 `UNOBSERVABLE_MANUAL_CHECK`；邮政/电信覆盖亦为盲区。工具服务覆盖表 `garbage` 兜底半径 1200 m 只作覆盖初筛，设计控制取回收/转运 ≥300 m、焚烧/填埋 ≥1000 m 与污染缓冲更严者。[工具: audit_city_systems.py][工具: source_contract.py][国标: GB/T 50337-2018]

- 垃圾溢流边界：`garbage_backlog.overflow=true`、`uncollected_tons > safe_storage_tons`、`garbage_secondary_pollution=true` 或垃圾 `consumption>capacity` → `GARBAGE_OVERFLOW_SECONDARY_POLLUTION`（显式 overflow 为 critical，其余为 high）；`forecast_trends.py` 将 `garbage_load_pct/garbage_overflow_pct` 列入 `T1_REDLINE_METRICS`，冷却期内也可 `T1_REDLINE_OVERRIDE` 立即处置。[工具: audit_city_systems.py][工具: forecast_trends.py]

- 健康/福祉归口边界：健康类负分因子（污染/医疗/给排水）优先归 `utilities-grid-agent`（`HEALTH_DEFICIT` high），不得用加公园/商业掩盖；福祉类负分（噪声/邮政/休闲/福利/犯罪）出 `WELLBEING_DEFICIT` high，叠加 `crime_rate ≥40%` 出 `LOW_WELLBEING_CRIME_LINK` high，先补邮政/降噪/休闲/福利院，不得只靠警察局压犯罪。[工具: audit_city_systems.py]

- 邮政/电信盲区：CS2MCP 未暴露邮局分拣能力、信箱覆盖、电信塔覆盖率时，按 `UNOBSERVABLE_MANUAL_CHECK` 记录并人工查看游戏面板/覆盖图层；不得把无字段当作无缺口放行。[机制: cities2-kb v1.7][工具: source_contract.py]

- 管线/流向边界：污雨水流向、地下水与污染层、地形标高依赖 `cs2_gridmap`/`cs2_terrain` 人工/工具核对；管线交叉与冲突标 `[人工接管]`；不得凭平面距离猜测取水口与排污口上下游关系。[工具: cs2_gridmap/cs2_terrain][人工接管]

- 道路变更边界：手改道路/立交/地形会改变低压电缆拓扑、管线位置与噪声几何；必须递增 `revision` 后按新 `save_id`/`run_id`/`synthetic`/`revision` 全量重扫，旧 revision 的 audit、地图与 `spatial-registry` 空间项作废。曲线道路 `road_centerline_geometry=ENDPOINTS_ONLY` 不得用于管线长度/噪声结论，须人工截图复核并单独 `--manual-check-confirm road_centerline_geometry`。[工具: source_contract.py / carto-visual-inspector][人工接管]

- 双轨模式边界：`finite` 下水电/垃圾/邮政扩容先算 CAPEX/OPEX，不得提前建高维护费冗余或高 OPEX 设施；`unlimited` 可骨架先行，但 40 MW、变电站 85%/95%、实测冬季备用 20% 等 T1/T4 红线不豁免；模式未锁定先按 `cs2-live-probe` 暂停建设。[机制: T3 双轨纪律][工具: detect_game_mode.py]

- 给水指标边界：人均综合生活用水 150–400 L/(人·d)、供水普及率/保证率 ≥95%（重要城市 ≥97%）、管网漏损 ≤10%–12%、应急供水 ≥设计水量 30% 均为 GB 50282 现实规划背景；CS2 不模拟人均定额、漏损率、普及率/保证率与应急供水百分比，一律不作硬门槛或红绿灯。CS2 可判口径为 `cs2_city_services.water.freshCapacity/freshConsumption`（含 `freshImport`/`freshExport`）余量与负载率 ≥80%/≥85%/≥95%，容量 ≤0 判 critical；字段缺失标 `UNOBSERVABLE_MANUAL_CHECK` 并人工查水电面板。[国标: GB 50282-2016][工具: source_contract.py][人工接管]

- 排水分区边界：CS2 不模拟雨污分流/合流制，也不模拟“污水量按用水量 0.8–0.9 折算”，该系数仅现实背景、不作硬门槛；CS2 可判口径为 `water.sewageCapacity`/`sewageConsumption`（含 `sewageExport`）负载 ≥80%/≥85%/≥95%、容量 ≤0 直接 critical；污水厂/排污口须在城区与取水口下游、距敏感受体 ≥300 m 下风向（流向为 blind，人工核对地形/面板/截图）；泵站双电源/事故调蓄为现实规划参考，缺实测标 `UNOBSERVABLE_MANUAL_CHECK`。[国标: GB 50318-2017][工具: source_contract.py][人工接管]

- 环卫设施边界：垃圾收集点 70–100 m、公厕 300–500/500–800 m 等现实配建半径在 CS2 无对应设施/字段，不得作硬门槛；CS2 以 `cs2_city_services.garbage.accumulationRate`（source_direct）+ 回收中心 ≤800 m 覆盖与清运可达判断，垃圾处理能力/积压/溢流为 blind（无处理能力字段时标 `UNOBSERVABLE_MANUAL_CHECK` 并人工查垃圾面板）；回收/转运 ≥300 m、焚烧/填埋 ≥1000 m 且下风向、取水口 500 m 红线优先；清运路线避开拥堵主干路。[国标: GB/T 50337-2018][工具: source_contract.py]

- 卫星上行站/数据中心边界：上行站 +50 娱乐、+20% 网络、+10% 吸引力按机制记入吸引力测算，但高耗电与双回路电力优先于旅游加成；选址按 09 分册核对噪声/污染退界（工业噪声 100 m、货运 500 m、风电 300 m、变电站 100 m），并进 10 分册地标审批清单。[机制: cities2-kb v1.7][国标: GB/T 50293-2014]

## 9. Anti-Patterns（严禁→连锁后果→正确替代）

- 严禁把 `estimated_winter_reserve_pct ≥20%`（当前峰值×1.25 估算）当作冬季实测绿灯放行 → 未实测的取暖峰值可能击穿装机，触发 T1 停电/断供 → 只有实测 `winter_peak_demand_mw` 或人工面板读数才能解除 `UNOBSERVABLE`，否则保持人工复核并留 ≥20% 实测备用。[工具: audit_city_systems.py]

- 严禁把光伏铭牌装机当可靠容量或忽略阴天 −25% → 冬季阴天净装机不足、备用跌破 20% → 按 `非光装机 + 光伏×0.75` 重算净装机，补非光电源/储能/跨区购电通道。[机制: cities2-kb v1.7]

- 严禁总峰值 >40 MW 仍只靠道路内置低压电缆或单座变电站 → 触发 `LOW_VOLTAGE_40MW_BOTTLENECK_RISK`/`SUBSTATION_PRESSURE`，单站过载连锁停电 → 先建高压环网 + ≥2 座变电站分片降压，并把峰值控制在变电站总容量 90% 以下。[工具: audit_city_systems.py]

- 严禁先划高密住宅/工业/数据中心再补水电与变电站 → 入住即缺服务、被迫在建成区追加重度施工并触发搬家潮 → 先核电力/给排水/垃圾/邮政余量，按 ≥80% 规划、≥85% 施工、≥95% 立即投运，达标后再派发分区工单。[工具: audit_city_systems.py][机制: cities2-kb]

- 严禁垃圾积压/未清运时启用“高级工业污染治理”政策 → 该政策抬高垃圾处理需求，余量被挤占触发二次污染红灯 → 先由本册扩容垃圾处理与清运、解除 `GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 并留余量，再由 10 分册评估政策。[机制: cities2-kb v1.7][INDEX 联审]

- 严禁取水口与污水厂同岸同向、或在取水口 500 m 内布工业/污水/垃圾/电厂 → `WATER_INTAKE_CONTAMINATION_RISK` 饮用水污染 → 查地形与流向，取水口置上游、污水厂置下游并满足 ≥300 m 居住缓冲与下风向。[工具: audit_city_systems.py][国标: GB 50282-2016][国标: GB 50318-2017]

- 严禁用警察局替代邮政、或用无数据字段宣称邮政/电信已绿色 → 邮件因子为负推高福祉缺口，犯罪率上升且高密办公升级受限 → 按信箱→邮局→分拣中心补三级邮政，按高密办公/商业 ≥95%、住宅/工业 ≥85% 补电信覆盖。[机制: cities2-kb v1.7][工具: audit_city_systems.py]

- 严禁数据中心/服务器农场接入 40 MW 低压瓶颈区或单回路 → 高耗电叠加过载，拉垮片区供电 → 必须靠近高压环网与变电站、双回路供电，并在接入前核对变电站负载 <85%。[机制: cities2-kb][国标: GB/T 50293-2014]

- 严禁把健康负分（污染/给排水）用加公园、商业或娱乐设施掩盖 → `HEALTH_DEFICIT` 仍在，健康与供水问题持续 → 先治污染源与给排水，再按需补医疗/休闲。[工具: audit_city_systems.py]

- 严禁人工修改管线/道路/地形后沿用旧 revision 的 audit/地图/spatial 结论 → 旧结论与实际设施错位，误放行新分区 → 递增 revision 全量重扫，旧产物全部作废，不用增量拼接。[工具: run_audit.py / source_contract.py][人工接管]

- 严禁把污水厂/排污口放在取水口上游或把污染源放进取水口 500 m 内 → `WATER_INTAKE_CONTAMINATION_RISK` 饮用水源/渔场污染与溢流风险 → 取水口置上游、污水厂置下游并配双电源规划，取水口 500 m 内禁污染源；核 sewageCapacity/sewageConsumption 余量；CS2 不模拟雨污分流/合流制，不以合流与否作硬判据（流向为 blind，人工核对地形/面板/截图）。[国标: GB 50318-2017][国标: GB 50282-2016][工具: audit_city_systems.py]

- 严禁水厂/污水厂/主变电站/电信站只靠单条道路或单回路接入 → 灾害或事故时生命线成孤岛，触发图论割边/割点风险 → 每片区至少 2 条独立道路通道 + 重要用户双回路，先跑 `audit_road_hierarchy.py` 核割边/割点清零。[国标: GB/T 50293-2014][论文: Resilient by design]

- 严禁把服务覆盖表 `garbage` 1200 m 兜底半径当作焚烧/填埋设计缓冲，或忽略垃圾清运干线拥堵 → 垃圾积压/二次污染红灯 → 设计取回收中心 800 m 服务半径与回收/转运 ≥300 m 污染缓冲、焚烧/填埋 1000 m，清运绕开拥堵主干路并查 `audit_road_hierarchy.py`。[工具: audit_city_systems.py][国标: GB/T 50337-2018]

- 严禁快照缺字段时按 0 或空白当正常放行 → 掩盖供水/污水/垃圾/邮政/电信缺口 → 输出 `UNOBSERVABLE_MANUAL_CHECK` + 人工面板提示，补录实测后重跑审计。[工具: source_contract.py]

## 10. 跨局联动触发条件

| 联动对象 | 触发阈值/条件 | 先查工具 | 放行否决条件 |
|---|---|---|---|
| 06 经济财政 | 新增水电/垃圾/变电站投资、负税补贴、电价/贷款政策；月支出/收入 >85% 或现金 <0 | `run_audit.py --profile economy`、`forecast_trends.py`（`cash`/`opex_ratio_pct` 阈值） | 现金流 <0 或 OPEX 比率 >85% 仍上高维护费设施；未给分期/融资方案否决扩容。[工具: audit_city_systems.py][工具: forecast_trends.py] |
| 08 公共服务 | 学校/医院/15 分钟设施选址；福祉负分 >0 或 `crime_rate ≥40%`；学位 >85% 黄/>100% 红 | `audit_city_systems.py`、`check_service_coverage.py` | 供水/垃圾/邮政未覆盖、生命线无 2 条独立通道或双回路时否决学校/医院落地；不得只靠警察压犯罪。[工具: audit_city_systems.py][工具: check_service_coverage.py] |
| 09 生态韧性 | 污染源、取水口 500 m、垃圾溢流、变电站 100 m、风电 300 m；启用高级工业污染治理政策前 | `audit_city_systems.py`、`find_buildable_zone.py`、`cs2_gridmap` | `WATER_INTAKE_CONTAMINATION_RISK`、`GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 或污染缓冲越线未清零即否决；政策先经本册垃圾余量核对。[工具: audit_city_systems.py][国标: GB 50282-2016] |
| 01 路网交通 | 总峰值 >40 MW、新主干路/跨河桥/立交、管线随路敷设、生命线通道调整 | `audit_city_systems.py`、`audit_road_hierarchy.py` | 峰值 >40 MW 而变电站 <2 或无高压环网否决；水厂/污水厂/主变电站/电信站无 2 条独立道路通道否决；路未验收不挂建筑。[工具: audit_road_hierarchy.py][国标: GB/T 50293-2014] |
| 05 用地住房 | 新片区总规/提高密度/TIA 准入（≤2 完整街坊、人口 ≤10%–15%、v/c ≤0.85）、0 人口 bootstrap ≤1200 | `find_buildable_zone.py`、`audit_city_systems.py`（`tia_admission`）、`check_service_coverage.py` | 实测冬季备用 <20%、变电站负载 >85%、水/污水/垃圾负载 ≥85% 未扩容或 v/c 未人工确认即否决分区；先水电后划区。[工具: audit_city_systems.py][工具: find_buildable_zone.py] |

- 联动执行序：先由 05 定用地/密度与人口增量 → 07 核水电垃圾余量与扩容 → 09 核污染/噪声/五维红线 → 01 验道路/管位/生命线双通道 → 06 核现金流与 OPEX → 主控汇总提交 T0 审批；任一否决项未清零不得派 `builder-ops`。[工具: run_audit.py --profile full]

- 政策/冷却联动：09 启用高级工业污染治理、10 调整税价/禁行政策前，07 必须先给垃圾处理余量与清运能力，06 必须先给财政/OPEX 评估；调税/票价冷却 2 月、新轨交/立交 3 月、小学/大学 6 月，冷却期内 `forecast_trends.py` 标 `IN_COOLDOWN`/`rollback_blocked=true`，仅 T1 红线（含停电/缺水/垃圾溢流）可 `T1_REDLINE_OVERRIDE` 立即处置。[工具: forecast_trends.py][INDEX 联审]

- 跨册证据一致性：07 输出的实测/估算/盲区字段（`winter_peak_status`、`estimated_*`、`UNOBSERVABLE_MANUAL_CHECK`）必须原样带入 09/10 提案卡，不得在跨册引用时改写成绿灯；`save_id`/`run_id`/`synthetic`/`revision` 必须与 current audit 同 revision。[工具: run_audit.py / source_contract.py]

## 11. 0–5000 人冷启动开荒与人机手操接力（本专业）

- 冷启动前置：先读 `logs/lessons-learned.md`、`logs/save-profile.json` 锁定 finite/unlimited，确认 `revision` 与既有 `audit_summary.json`；模式画像按 `save_id`+`synthetic` 持久、跨 revision 可复用，但 current audit/地图/timeseries 必须同 revision，旧 revision 产物一律作废。[工具: detect_game_mode.py / run_audit.py]

- 电力先行：首期优先非光可靠电源，光伏按 ×0.75 净装机核对，装机留 ≥20% 备用；在总峰值接近 40 MW 前先落高压环网与第 2 座变电站，预留 110 kV 走廊与扩容站址；冬季无实测峰值时在提案卡保留 `UNOBSERVABLE_MANUAL_CHECK` 与人工面板复核项，不因人口少跳过。[工具: audit_city_systems.py][国标: GB/T 50293-2014]

- 给排水先行：按 `freshCapacity`/`freshConsumption`、`sewageCapacity`/`sewageConsumption`（含 `freshImport`/`freshExport`/`sewageExport`）核实余量；抽水站置城区/污水厂上游，污水厂置下游并距居住 ≥300 m 下风向（取水/排污流向为 blind，靠地形/面板/截图人工核对）；至少 2 处独立取水点或等效外部购水作冗余规划；CS2 不模拟雨污分流/应急供水百分比，不作硬门槛；选址前查 `cs2_gridmap`/`cs2_terrain` 与取水口 500 m 污染红线。[国标: GB 50282-2016][国标: GB 50318-2017][工具: cs2_gridmap/cs2_terrain][工具: source_contract.py]

- 环卫/邮政/电信同步：垃圾回收/转运 ≥300 m、焚烧/填埋 ≥1000 m 且下风向；监控 `garbage.accumulationRate`，处理能力/积压/溢流为 blind、需人工查垃圾面板；首期布信箱+邮局，再按覆盖补分拣中心；高密办公/商业电信覆盖 ≥95%、住宅/工业 ≥85%（面板人工核验）；卫星上行站/数据中心只在电力双回路与环网到位后接入。[机制: cities2-kb v1.7][国标: GB/T 50337-2018][工具: source_contract.py]

- 共享走廊与预埋：电力、给排水、通信管线沿道路同沟预埋一次到位，预留变电站扩容、高压走廊、污水厂/垃圾设施分期用地；水厂/污水厂/主变电站/电信站各保 2 条独立道路通道并预埋跨河/跨铁路第二通道；走廊/锚点登记 `spatial_registry.json` 须显式传 `--z-layer`（漏传默认写入的 `0m` 视为无效登记，不得默认按 0m 放行）；管线冲突与复杂节点标 `[人工接管]`，AI 只出方案与坐标。[工具: cs2_terrain/cs2_road_graph][工具: scripts/spatial_registry.py][人工接管]

- 规模节奏：0–5000 人首轮开发优先 ≤6% 坡度核心平地（`terrain_grades.core_flat`），按 ≥80% 规划、≥85% 施工、≥95% 立即投运滚动扩容；首次 TIA 扩区按 bootstrap 固定上限 ≤1200 人核对，扩区前先复测本专业余量，不一次铺满全部管网/站址。[工具: find_buildable_zone.py][工具: audit_city_systems.py]

- 人机接力：人类市长/操作者只需用自然语言提出目标或手改设施，禁止要求人类在提示词里手写 `.py` 脚本名或技术参数；主控映射本册工具与子 Agent。人类手改道路、管线、变电站、地形或政策后，必须递增 `revision`，按新 `save_id`/`run_id`/`synthetic`/`revision` 全量重扫；旧 revision 的 audit、地图与 `spatial-registry` 空间项一律失效作废，禁止增量拼接或复用旧结论。[工具: run_audit.py / source_contract.py][人工接管]

- 提案卡最小字段：电力（实测峰值/实测冬季峰值或 UNOBSERVABLE、估算 estimated_* 诊断、光伏阴天净装机、备用 %、变电站负载 %、高压环网/40 MW 缺口）、给排水（freshCapacity/freshConsumption、sewageCapacity/sewageConsumption 与负载 %、水源/流向 blind 状态）、垃圾/邮政/电信（garbage.accumulationRate、处理能力 blind、服务半径缺口、污染越线）、扩容地点与容量、跨册联动与审批项。[工具: audit_city_systems.py][工具: source_contract.py]

- 门禁 A（开荒 0–5000 人）：先落电源、抽水站、污水出口、垃圾去向、邮政信箱/邮局与随路管线，逐项标实测或 `UNOBSERVABLE_MANUAL_CHECK`；未完成前只做低密小片区，不划高耗能工业/高密住宅。[工具: audit_city_systems.py][工具: find_buildable_zone.py]

- 门禁 B（接近 40 MW 或负载 ≥80%）：电力总峰值接近 40 MW 前先落高压环网 + 第 2 座变电站与预留站址；水/污水/垃圾/邮政负载 ≥80% 启动扩容规划并冻结新增高耗能/高密分区，≥85% 先施工扩容，≥95% 立即投运/限载；实测冬季备用跌破 20% 时暂停高耗能新分区并补非光电源/跨区购电/储能。[工具: audit_city_systems.py][国标: GB/T 50293-2014]

- 门禁 C（人机交接）：人类手动拆除/迁移市政设施、改电网或改政策前先存基准槽；手改后先同步 `save-profile` 的 revision 与身份字段并全量重扫，对比前后 KPI 与实测面板，恶化则按滚动基准槽回滚，不沿用旧图旧审计。[工具: run_audit.py / source_contract.py][人工接管]

## 12. 补充验收清单（边界/联动/冷启动）

- [ ] 核 `winter_peak_status`：无实测时实测字段为 `null`、状态 `UNOBSERVABLE`，估算字段只作诊断，未按估算报红/绿。[工具: audit_city_systems.py]

- [ ] 核 `LOW_VOLTAGE_40MW_BOTTLENECK_RISK`/`SUBSTATION_CAPACITY_SHORTAGE`/`SUBSTATION_PRESSURE` 清零或已列扩容工单；单站负载 <85%。[工具: audit_city_systems.py]

- [ ] 核 `WATER_INTAKE_CONTAMINATION_RISK` 清零；取水口 500 m 无污染源/排污口，污水厂下游 ≥300 m 居住缓冲。[工具: audit_city_systems.py][国标: GB 50282-2016]

- [ ] 核 `GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 清零；溢流未解除前不启用高级工业污染治理政策。[工具: audit_city_systems.py][机制: cities2-kb v1.7]

- [ ] 核邮政/电信盲区已标 `UNOBSERVABLE_MANUAL_CHECK` 并附人工面板/覆盖截图，不用警察替代邮政。[工具: source_contract.py]

- [ ] 核 `WELLBEING_DEFICIT`/`HEALTH_DEFICIT`/`LOW_WELLBEING_CRIME_LINK` 已按归口分派，不用公园/商业掩盖健康问题。[工具: audit_city_systems.py]

- [ ] 核关键生命线均布 2 条独立道路通道并已做 `ENDPOINTS_ONLY` 人工截图复核（单独 `--manual-check-confirm road_centerline_geometry`）。[工具: source_contract.py / carto-visual-inspector][人工接管]

- [ ] 核冷启动首期：水电/环卫/邮政与共享走廊先于分区落地；坡度 >12% 未纳入建设，6%–12% 仅低密台地。[工具: find_buildable_zone.py]

- [ ] 核人类手改后已递增 `revision` 并全量重扫，旧 revision 的 audit/地图/spatial 项已作废。[工具: run_audit.py / source_contract.py]

- [ ] 核水/污水容量（freshCapacity/freshConsumption、sewageCapacity/sewageConsumption）余量、取水/排污流向与取水口 500 m 红线；水厂/污水厂/主变电站/电信站双回路与 2 条独立道路通道；垃圾 accumulationRate/blind 与清运路线避开拥堵主干路；不以雨污分流作 CS2 判据。[国标: GB 50318-2017][工具: audit_road_hierarchy.py][工具: source_contract.py]

- [ ] 核模式与冷却：finite 未提前建高维护费冗余；政策冷却期内未误回滚，仅 T1 红线走 `T1_REDLINE_OVERRIDE`。[工具: forecast_trends.py]

## 13. 来源缺口与人工复核

- CS2MCP/source-aligned 无实测冬季取暖峰值与逐周期冬季实测，估算不能替代实测 → 人工查看游戏内电力面板并记录后复核。[工具: source_contract.py][人工接管]

- 水/污水容量与用量为 source_direct（freshCapacity/freshConsumption/sewageCapacity/sewageConsumption），但取水口/排污口实体与管网流向、垃圾处理能力/积压量/溢流、邮政/电信覆盖率为 blind；缺实测时输出 `UNOBSERVABLE_MANUAL_CHECK` 并附游戏面板/覆盖图层截图，不得按 0 处理。[工具: source_contract.py]

- 风向与污染源可见性、曲线道路几何、复杂管线交叉非快照可判定项 → 保持盲区标记并转人工复核，不用估算或弦线代替。[工具: source_contract.py][人工接管]

- 卫星上行站/电信塔覆盖与吸引力加成、垃圾清运实时车流无对应快照直读字段 → 以游戏面板/覆盖图层与人工截图留证，提案卡只写人工复核结论并附时间与 revision。[机制: cities2-kb v1.7][人工接管]


- [ ] 覆盖/健康门禁：仅 `--profile full` 且 19 个 `FULL_REQUIRED_BLOCKS` 齐全且列表计数一致可输出施工放行 `build_allowed`；缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行；`city_systems`/`service_coverage` 等任一专项 `health_ok=false`（含人口缺失或 >5000 无需求点 `DATA_MISSING`）阻断 build；`economy_mode` 画像跨 revision 持久、`profile.revision` 仅最近确认不因与 summary revision 不同而阻断，current 审计/地图/时序/决策必须同 revision，显式 `--run-id` 严格单 run、缺省多 run 历史参与斜率。 [工具: run_audit.py][工具: validate_snapshot_schema.py]
