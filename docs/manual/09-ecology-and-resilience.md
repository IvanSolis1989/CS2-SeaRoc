# 09 生态、气候与防灾韧性（eco-resilience-agent）
> 目标：五维污染不越线、声环境达标、蓝绿与通风廊道连续、防灾与图论单点故障清零。

## 1. 声环境退界（GB 3096-2008）
| 声环境功能区 | 昼/夜 dB(A) | 适用 |
|---|---|---|
| 0 类 | 50 / 40 | 康复疗养 |
| 1 类 | 55 / 45 | 居住、医疗、文教、科研、行政 |
| 2 类 | 60 / 50 | 商住混杂、商业金融 |
| 3 类 | 65 / 55 | 工业、仓储物流 |
| 4a 类 | 70 / 55 | 高速、快速路、主干路、次干路、轨交地面段、内河航道两侧 |
| 4b 类 | 70 / 60 | 铁路干线两侧 |

- CS2 落地区间（工具常量 `NOISE_BUFFER`）：
  - 快速路/高速/主干路/铁路 50 m（7 格）；
  - 次干路 30 m（4 格）；支路 20 m（3 格）；
  - 风电 300 m（38 格）；高密商业 30 m；工业 100 m；港口/货运 150 m。
- 敏感建筑：学校/医院执行 1 类保护，退界取上限并加声屏障；
  - 主干路/高架/铁路不得仅靠行道树降噪（树带仅为辅助），必须 ≥50 m 退界或声屏障/隔音建筑布局。
  - [国标: GB 3096-2008][机制: 噪声为对数衰减]
- 工具：`audit_city_systems.py` `NOISE_BUFFER_VIOLATION` 清零；
  - 噪声源坐标/线段与住宅/学校/医院距离逐项核验。
- 几何保真：道路中心线只有端点时标记 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`（仅缺 b/c 曲线控制点，start/end 含 x,y,z，不是缺 y）；
  - 弦线估算的噪声距离不得直接判合规，必须由 `carto-visual-inspector` 人工截图复核并单独传 `--manual-check-confirm road_centerline_geometry`（不能由其它指标清单替代），不得弦线绿灯；
  - 人工改动道路/地形后递增 `revision`，按新 `save_id`/`run_id`/`synthetic`/`revision` 全量重扫，旧 revision 的审计与空间注册项失效作废。

## 2. 工业污染与下风向缓冲
- 缓冲红线：
  - 一般工业 ≥400 m（50 格）；重污染/化工/冶炼 ≥800 m（100 格）；
  - 垃圾焚烧/填埋 ≥1000 m（125 格）；电厂 ≥800 m（100 格）；
  - 回收/污水厂 ≥300 m（38 格）；变电站 100 m；货运/港口 500 m；风电 300 m。
- 下风向：污染源置于居住区主导风向的下游；下风向额外 25% 缓冲；
  - 读不到风向时，对人工提供的污染源按 `max(基础缓冲, 1000 m)` 保守缓冲；
  - 污染源本身不可见时保持 `UNOBSERVABLE_MANUAL_CHECK`，不得借保守半径宣称全城安全。
  - [工具: find_buildable_zone.py / audit_city_systems.py]
- 缓冲带仅允许 G 绿地、道路、市政走廊、停车场；禁止 R/A/B 分区及学校/医院。
- 水源：取水口 500 m 内禁止污染源/排污口；污水厂位于城区与水体下游。

## 3. 五维污染跨媒介传导红线（v1.7）
- 五维 = 空气 / 地面 / 水 / 噪声 / 土地（地下含水层、沃土、渔场）。
- 严禁工业/垃圾/污水紧邻地下含水层（≥300 m）、沃土（≥150 m）、渔场（≥300 m）；
  - 污染源覆盖/邻近 → `AQUIFER_OR_RESOURCE_POLLUTION_RISK` 红灯。[工具常量]
- 垃圾积压/未清运 → 地表与空气二次污染（`GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 红灯）；
  - 溢流解除前禁止启用“高级工业污染治理”政策。[机制: v1.7]
- 联审规则：启用高级工业污染治理 → 先由 utilities-grid-agent 核对垃圾处理余量与清运能力 → 再评估政策；
  - 污染治理不得把污染转移到垃圾/水体。[INDEX 联审]
- 饮用水/渔业：污染水体不得建抽水站或渔场；污水厂/排污口在取水口与渔场下游。

## 4. 蓝绿骨架与通风廊道
- 生态防护绿带：工业与居住 ≥50 m；快速路/铁路两侧 20–50 m（与 GB 3096 退界叠加取严）。[国标: GB/T 51346-2019]
- 通风廊道：沿夏季主导风向保留 ≥100 m（13 格）宽连续开敞绿廊，禁止高层连续板楼堵死；
  - 热岛缓解与通风廊道 CFD/GIS 规划优先结合滨水/绿带。
  - [论文: CFD-GIS ventilation corridors 2018][论文: Heat mitigation 2021]
- 蓝绿网络：滨水绿带连续贯通；独立慢行廊道 4–6 m；
  - 公园绿地 300/500/1000 m 服务半径（见 08 分册）；紧急避难场所 500 m 覆盖（见第 5 节），人均避险面积非 CS2 字段、不作硬判据。
  - [国标: GB/T 51346-2019][国标: GB/T 51327-2018]
- 滨水留白：水域岸线外侧 50–100 m（6–13 格）为低密/公园/公共开放空间带，禁止高密住宅/工业贴岸；人类市长审批。

## 5. 防灾韧性
- 防灾分区（规划参考）：每 5–10 km²（约 8–16 个 25×25 格街区）1 个应急分区，配消防/医疗/避难绿地/物资点；CS2 硬判据为紧急避难场所 500 m 覆盖、生命线双通道与割边/割点清零；
  - 紧急避难场所 500 m（63 格）覆盖。[国标: GB/T 51327-2018]
- 生命线 N-1：电力双电源/高压环网、给水 2 个独立水源或应急水源、污水厂/水厂双电源、跨河/跨铁路 ≥2 条独立通道。[国标: GB/T 50293-2014][国标: GB 50282-2016]
- 单点故障（图论）：`audit_road_hierarchy.py` 割边/割点隔离 ≥3 节点或任一居住片区 → 红灯；加第二通道/环路解除。[论文: Resilient by design][论文: Percolation]
- 地质灾害/冰雹（v1.7）：冰雹后建筑修缮耗资预警；预留灾后维修预算/建材库存；林火高风险区设林火瞭望塔 + 直升机消防 + 广播塔预警覆盖。[机制: cities2-kb v1.7]
- 林火隔离：林火高风险区配林火瞭望塔/直升机消防/广播塔预警（游戏机制）；林地与居住/工业边界 ≥50 m 防火隔离带、消防站 5 分钟覆盖林缘社区为现实规划参考，非 CS2 硬判据。

## 6. 检查清单
- `audit_city_systems.py`：污染/噪声/水源/五维污染全部清零；
  - `AQUIFER_OR_RESOURCE_POLLUTION_RISK`、`GARBAGE_OVERFLOW_SECONDARY_POLLUTION`、`AIR/WATER/NOISE` 红线无红灯。
- `find_buildable_zone.py` 选址输出必须过污染缓冲过滤；
  - 通风廊道/滨水留白需 `carto-visual-inspector` 出图并报人类市长。

## 7. 动态水文与水坝/海岸红线（v1.7）
- 水流、洪水位与海岸线随地形/季节动态变化；抽水站/污水厂/填海/水坝须按动态水位校核。[机制: cities2-kb]
- 水坝选址、海岸改造、填海与大规模地形平整 = `[人工审定/高危]`：必须 human 审批 + 基准档 + 人工视觉复核，AI 禁止自动施工。
- 水坝下游 ≥100 m 安全缓冲、不阻断鱼类/生态通道、堤顶按历史最高水位 + 安全超高与低洼排水抽查为现实工程参考（非 CS2 可判字段），一律由人类市长按水系/地形人工审定并留证，不得作自动红绿判定。

## 逐项验收清单（Checklist，供 20 行提案卡引用）
- [ ] CS2 落地区间（工具常量 `NOISE_BUFFER`）：
- [ ] 快速路/高速/主干路/铁路 50 m（7 格）；次干路 30 m（4 格）；支路 20 m（3 格）；
- [ ] 风电 300 m（38 格）；高密商业 30 m；工业 100 m；港口/货运 150 m。
- [ ] 敏感建筑：学校/医院执行 1 类保护，退界取上限并加声屏障；
- [ ] 主干路/高架/铁路不得仅靠行道树降噪（树带仅为辅助），必须 ≥50 m 退界或声屏障/隔音建筑布局。[国标: GB 3096-2008]

- [ ] 工具：`audit_city_systems.py` `NOISE_BUFFER_VIOLATION` 清零；
- [ ] 噪声源坐标/线段与住宅/学校/医院距离逐项核验。
- [ ] 几何保真：`road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`（仅缺曲线控制点，不是缺 y）时弦线噪声距离不得绿灯，必须人工截图复核并单独 `--manual-check-confirm road_centerline_geometry`（不能由其它指标清单替代）；
- [ ] 人工改动后按新 `save_id`/`run_id`/`synthetic`/`revision` 全量重扫并作废旧 revision 空间项。

- [ ] 缓冲红线：一般工业 ≥400 m（50 格）；重污染/化工/冶炼 ≥800 m（100 格）；
- [ ] 垃圾焚烧/填埋 ≥1000 m（125 格）；电厂 ≥800 m（100 格）；
- [ ] 回收/污水厂 ≥300 m（38 格）；变电站 100 m；货运/港口 500 m；风电 300 m。
- [ ] 下风向：污染源置于居住区主导风向的下游；下风向额外 25% 缓冲；
- [ ] 读不到风向时对人工提供的污染源按 `max(基础缓冲, 1000 m)` 保守缓冲；
- [ ] 污染源不可见时保持 `UNOBSERVABLE_MANUAL_CHECK`，不得宣称全城安全。

- [ ] 缓冲带仅允许 G 绿地、道路、市政走廊、停车场；禁止 R/A/B 分区及学校/医院。
- [ ] 水源：取水口 500 m 内禁止污染源/排污口；污水厂位于城区与水体下游。
- [ ] 五维污染：空气/地面/水/噪声/土地（地下含水层、沃土、渔场）；
- [ ] 严禁工业/垃圾/污水紧邻地下含水层（≥300 m）、沃土（≥150 m）、渔场（≥300 m）；
- [ ] 污染源覆盖/邻近 → `AQUIFER_OR_RESOURCE_POLLUTION_RISK` 红灯。[工具常量]

- [ ] 垃圾积压/未清运 → 地表与空气二次污染（`GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 红灯）；
- [ ] 溢流解除前禁止启用“高级工业污染治理”政策。[机制: v1.7]
- [ ] 联审规则：启用高级工业污染治理 → 先由 utilities-grid-agent 核对垃圾处理余量与清运能力 → 再评估政策；
- [ ] 污染治理不得把污染转移到垃圾/水体。[INDEX 联审]
- [ ] 饮用水/渔业：污染水体不得建抽水站或渔场；污水厂/排污口在取水口与渔场下游。

- [ ] 生态防护绿带：工业与居住 ≥50 m；快速路/铁路两侧 20–50 m（与 GB 3096 退界叠加取严）。[国标: GB/T 51346-2019]
- [ ] 通风廊道：沿夏季主导风向保留 ≥100 m（13 格）宽连续开敞绿廊，禁止高层连续板楼堵死；
- [ ] 热岛缓解与通风廊道 CFD/GIS 规划优先结合滨水/绿带。[论文: CFD-GIS ventilation corridors 2018][论文: Heat mitigation 2021]
- [ ] 蓝绿网络：滨水绿带连续贯通；独立慢行廊道 4–6 m；
- [ ] 公园绿地 300/500/1000 m 服务半径（见 08 分册）；紧急避难场所 500 m 覆盖；人均避险面积非 CS2 字段不作硬判据。[国标: GB/T 51346-2019][国标: GB/T 51327-2018]
- [ ] 滨水留白：水域岸线外侧 50–100 m（6–13 格）为低密/公园/公共开放空间带，禁止高密住宅/工业贴岸；人类市长审批。

- [ ] 防灾分区：每 5–10 km²（约 8–16 个 25×25 格街区）1 个应急分区，配消防/医疗/避难绿地/物资点；
- [ ] 紧急避难场所 500 m（63 格）覆盖。[国标: GB/T 51327-2018]
- [ ] 生命线 N-1：电力双电源/高压环网、给水 2 个独立水源或应急水源、污水厂/水厂双电源、跨河/跨铁路 ≥2 条独立通道。[国标: GB/T 50293-2014][国标: GB 50282-2016]
- [ ] 单点故障（图论）：`audit_road_hierarchy.py` 割边/割点隔离 ≥3 节点或任一居住片区 → 红灯；加第二通道/环路解除。[论文: Resilient by design][论文: Percolation]
- [ ] 地质灾害/冰雹（v1.7）：冰雹后建筑修缮耗资预警；预留灾后维修预算/建材库存；林火高风险区设林火瞭望塔 + 直升机消防 + 广播塔预警覆盖。[机制: cities2-kb v1.7]
- [ ] 林火隔离：高风险区配瞭望塔/直升机消防/广播塔（游戏机制）；≥50 m 隔离带、消防 5 分钟覆盖为现实规划参考，非 CS2 硬判据。

- [ ] `audit_city_systems.py`：污染/噪声/水源/五维污染全部清零；
- [ ] `AQUIFER_OR_RESOURCE_POLLUTION_RISK`、`GARBAGE_OVERFLOW_SECONDARY_POLLUTION`、`AIR/WATER/NOISE` 红线无红灯。
- [ ] `find_buildable_zone.py` 选址输出必须过污染缓冲过滤；通风廊道/滨水留白需 `carto-visual-inspector` 出图并报人类市长。

- [ ] 水流、洪水位与海岸线随地形/季节动态变化；抽水站/污水厂/填海/水坝须按动态水位校核。[机制: cities2-kb]
- [ ] 水坝选址、海岸改造、填海与大规模地形平整 = `[人工审定/高危]`：必须 human 审批 + 基准档 + 人工视觉复核，AI 禁止自动施工。
- [ ] 水坝下游保留 ≥100 m 安全缓冲；不阻断鱼类/生态通道；防漫堤红线：堤顶标高按历史最高水位 + 安全超高，抽查低洼排水。

## 8. 边界与例外（工具口径/判定盲区）

- 噪声工具边界：`NOISE_BUFFER_VIOLATION` 只对 `residential/school/hospital` 三类敏感受体逐项计算；声源为点或缺 `x2/z2` 时按点距，有线段端点时按点到线段距离；学校/医院严重度为 high，住宅为 medium。`NOISE_BUFFER` 取值：快速路/高速/主干路/铁路 50 m、次干路 30 m、支路 20 m、风电 300 m、高密商业 30 m、工业 100 m、港口/货运 150 m；未列声源默认 50 m。[工具: audit_city_systems.py][国标: GB 3096-2008]

- 声环境标准边界：0 类 50/40、1 类 55/45、2 类 60/50、3 类 65/55、4a 类 70/55、4b 类 70/60 dB(A) 与“夜间突发噪声峰值 +15 dB(A)”均为 GB 3096 现实标准背景，CS2 不模拟 dB(A) 声压与突发峰值，不作红绿判定；4 类区避开 1 类敏感建筑、学校/医院执行 1 类或 0 类保护作为人工参考；CS2 工具判定只认 `NOISE_BUFFER_VIOLATION`（`NOISE_BUFFER` 退界表），树带仅辅助、不得替代 ≥50 m 退界或声屏障/隔声布局。[国标: GB 3096-2008][工具: audit_city_systems.py][人工接管]

- 几何保真边界：噪声源或顶层数据 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE`，或 source-aligned 无噪声源数据时，出 `NOISE_GEOMETRY_ENDPOINTS_ONLY`（advisory，不生成绿灯）；`ENDPOINTS_ONLY` 仅缺曲线控制点 b/c，不是缺 y；必须 `carto-visual-inspector` 人工截图复核并单独传 `--manual-check-confirm road_centerline_geometry`（不能由其它指标清单替代），禁止用端点弦线判噪声/距离合规。[工具: audit_city_systems.py][工具: source_contract.py / carto-visual-inspector]

- 污染缓冲边界：`POLLUTION_BUFFER` 取值工业 400 m、重工业 800 m、垃圾填埋/焚烧 1000 m、电厂 800 m、回收/污水 300 m、变电站 100 m、港口/货运 500 m、风电 300 m；污染源 `radius_m` 可按源覆盖；仅 `AIR_KINDS` 参与空气下风向判定，缓冲带内只允许 G 绿地、道路、市政走廊、停车场，禁止 R/A/B 分区与学校/医院。[工具: audit_city_systems.py][国标: GB 50137-2011]

- 风向边界：风向未知（`wind.downwind_deg` 缺失/非数值）时，对 `AIR_KINDS` 用 `effective_buf=max(base_buf, 1000 m)` 保守退界；风向已知时，受体位于源下风向 ±35° 且距离 `<base_buf×1.25` → `DOWNWIND_POLLUTION_RISK`（high），基础缓冲内仍先报 `POLLUTION_BUFFER_VIOLATION`；污染源不可见/未采集时保持 `UNOBSERVABLE_MANUAL_CHECK`，不得借保守半径宣称全城安全。[工具: audit_city_systems.py][工具: find_buildable_zone.py]

- 取水口边界：`WATER_RISK_KINDS`（工业/重工业/填埋/焚烧/污水/电厂）距取水口 `<500 m` → `WATER_INTAKE_CONTAMINATION_RISK`（critical），优先于缓冲判定；污水厂距居住/公共建筑 ≥300 m 且位于城区与水体下游、主导风向下风向；水源保护区禁止排污口。[工具: audit_city_systems.py][国标: GB 50282-2016][国标: GB 50318-2017]

- 五维污染缓冲边界：`AQUIFER_OR_RESOURCE_POLLUTION_RISK` 逐对判定 `d < max(污染源 radius_m×0.5, 资源 minbuf)`；`minbuf` 为含水层/地下水含水层 300 m、沃土（`fertile_land/fertile`）150 m、渔场（`fishing_grounds/fishery`）300 m；含水层命中为 critical，其余 high；`pollution_zones` 默认半径 300 m，污染源默认按 `POLLUTION_BUFFER`；资源/污染源未采集时不得判全城无红。[工具: audit_city_systems.py][机制: cities2-kb v1.7]

- 垃圾溢流边界：`garbage_backlog.overflow=true` 或 `uncollected_tons > safe_storage_tons` 或 `garbage_secondary_pollution=true` 或垃圾 `consumption>capacity` → `GARBAGE_OVERFLOW_SECONDARY_POLLUTION`（显式 overflow 为 critical，其余 high）；溢流解除前禁止启用“高级工业污染治理”政策，并禁止扩大工业/商业。[工具: audit_city_systems.py][机制: cities2-kb v1.7]

- 地形坡度边界：`find_buildable_zone.py` 默认 `core_slope_pct=6`、`terrace_slope_pct=12`、`min_side_cells=12`、`top_k=5`；≤6% 核心平地可常规布局，6%–12% 仅顺坡低密台地且禁止大开挖/高密塔楼，>12% 为生态禁建护坡；输出 `terrain_grades/core_flat|terrace_low_density|ecological_no_build`，并自动剔除 `reserved_corridors`，坡度按地形高程网格重算，禁止心算栅格。[工具: find_buildable_zone.py][工具: find_buildable_zone.py]

- Z 轴例外：`z_layer` 是相对地形抬升米数（`road.y - terrain_height(x,z)`），非绝对海拔；`+20/+10 m` 跨水桥/高架，`0 m` 地面超街区/地面轻轨，`-10 m` 地下连廊/车行环道，`-20 m` 常规地铁，`-30 m` 快轨/货运隧道；跨层（`AMBIGUOUS_LAYER`）、超差（`OUT_OF_TOLERANCE`）、缺地形/y（`UNKNOWN`）不得硬贴层标签，`spatial_registry.py check --z-layer` 跨层冲突不得静默放行，未指定层位不得默认 `0m`。[工具: spatial_registry.py][工具: source_contract.py]

- 动态水文边界：水流、洪水位、海岸线随地形/季节变化，抽水站、污水厂、填海、水坝须人工按动态水位校核；水坝下游 ≥100 m 安全缓冲、堤顶按历史最高水位+安全超高、鱼类/生态通道与低洼排水为现实工程参考，非 CS2 可判字段，不得作红绿硬门槛；水坝选址、海岸改造、填海与大规模地形平整一律 `[人工审定/高危]`，须人类审批+基准档+人工视觉复核，AI 禁止自动施工。[机制: cities2-kb][人工接管]

- 绿地服务边界：`check_service_coverage.py` 规则半径小游园 `small_park=300 m`、社区公园 `community_park=500 m`、居住区/大型公园 `district_park/large_park/park_15min=1000 m`；对应公园面积下限 5 分钟 0.4 hm²、10 分钟 1.0 hm²、15 分钟 5.0 hm²，须与半径同时满足且不被住宅/商业/停车挤占；人均公园绿地 ≥8 m²、绿地与广场 ≥10 m²、最小宽度 80/50/30 m 与人均避险面积 ≥1.0–1.5 m² 为现实规划背景，CS2 不模拟人均绿地/宽度/避险面积字段，不作硬门槛或红绿判定。[工具: check_service_coverage.py][国标: GB/T 51346-2019][国标: GB 50180-2018]

- 防灾指标边界：CS2 硬判据为紧急避难场所 500 m（63 格）覆盖、每片区 ≥2 条独立应急通道/生命线双电源与 `audit_road_hierarchy.py` 割边/割点清零（隔离 ≥3 节点或任一居住片区红灯）；固定避难场所 2–3 km、人均面积 ≥1.0–1.5/2.0–3.0 m²、消防站辖区 5–7 km²/5 分钟行车、尽端路回车场、消防车道净宽/净高 ≥4 m 均为现实工程背景/人工参考，不属 CS2 字段，不得判红绿或替代 500 m 紧急避难核查；消防服务覆盖以工具 fire 1500 m `EMERGENCY_SERVICE_COVERAGE_GAP` + 人工面板复核。[国标: GB/T 51327-2018][国标: GB 51080-2015][工具: audit_city_systems.py][人工接管]

- 林火/冰雹边界：林火高风险区须配林火瞭望塔+直升机消防+广播塔预警覆盖，林地与居住/工业边界 ≥50 m 防火隔离带、消防站 5 分钟覆盖林缘社区；冰雹后修缮耗资按 `[机制: cities2-kb v1.7]`作灾后预算/建材库存留量，不因短期修缮超支误判回滚常规规划。[机制: cities2-kb v1.7]

## 9. Anti-Patterns（严禁→连锁后果→正确替代）

- 严禁只靠行道树/树带为主干路、高架或铁路降噪 → 树带仅为辅助，对数衰减不足以抵消交通噪声，敏感建筑仍触发 `NOISE_BUFFER_VIOLATION` → 必须 ≥50 m 退界或声屏障/隔音建筑布局，学校/医院按 1 类保护并取退界上限。[国标: GB 3096-2008][论文: Traffic Noise Residential Buffer]

- 严禁用植树、加公园“抵消”污染后在污染覆盖内划住宅/学校/医院 → 污染层仍越线并触发二次污染 → 建成后以 `cs2_gridmap` 实测，越线立即外扩缓冲或迁址；缓冲带只允许 G/道路/市政走廊/停车场，禁止 R/A/B 与学校/医院。[工具: audit_city_systems.py][机制: cities2-kb]

- 严禁风向未知时仍按基础缓冲放行住宅、学校、医院 → 实际下风向污染风险被掩盖 → 对 `AIR_KINDS` 按 `max(基础缓冲,1000 m)` 保守退界，人工确认主导风向后才可按基础×1.25 下风向复核。[工具: audit_city_systems.py][工具: find_buildable_zone.py]

- 严禁污染源不可见时宣称全城安全或绿灯 → 盲区被误报为合规 → 保持 `UNOBSERVABLE_MANUAL_CHECK` 并提示人工查看游戏内污染面板/截图，不得按 0 报正常。[工具: source_contract.py]

- 严禁用端点弦线估算噪声距离直接判合规 → 弯道/曲线段真实距离可能更近，直线结论失真 → `ENDPOINTS_ONLY/UNOBSERVABLE` 必须人工截图复核并单独 `--manual-check-confirm road_centerline_geometry`，不得弦线绿灯。[工具: audit_city_systems.py][人工接管]

- 严禁垃圾积压/未清运期间启用“高级工业污染治理”政策 → 垃圾处理余量被挤占，触发地表/空气二次污染红灯 → 先由 07 扩容垃圾处理与清运、解除 `GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 并留余量，再评估政策。[机制: cities2-kb v1.7][INDEX 联审]

- 严禁取水口 500 m 内布置污染源，或在污染水体下游建抽水站/渔场 → 饮用水源与渔业污染（`WATER_INTAKE_CONTAMINATION_RISK` critical）→ 取水口置城区/污水厂上游，污水厂与排污口置下游并满足退界。[工具: audit_city_systems.py][国标: GB 50282-2016]

- 严禁在含水层 300 m、沃土 150 m、渔场 300 m 邻近缓冲内布工业/垃圾/污水 → `AQUIFER_OR_RESOURCE_POLLUTION_RISK` 红灯/高严重度 → 按 `max(源半径×0.5, minbuf)` 退界并查 `cs2_gridmap` 污染层/资源图层。[工具: audit_city_systems.py][机制: cities2-kb v1.7]

- 严禁人工修改道路/地形后沿用旧 revision 的审计、地图与 `spatial-registry` 项 → 旧结论与新几何错位，误放行 → 递增 `revision` 按新 `save_id`/`run_id`/`synthetic`/`revision` 全量重扫，旧 revision 产物一律作废。[工具: run_audit.py / source_contract.py][人工接管]

- 严禁 AI 自动施工水坝、海岸改造、填海或大规模地形平整 → 洪涝、海岸侵蚀与生态通道阻断 → 标 `[人工审定/高危]`，由人类市长审批并保存基准档、人工视觉复核后再派 `builder-ops`。[机制: cities2-kb][人工接管]

- 严禁在 >12% 生态护坡划建设用地，或在 6%–12% 台地建高密塔楼/大开挖 → 滑坡、排水失败与生态破坏 → 按 `find_buildable_zone.py` 地形分级选址，台地仅低密顺坡退台并核 `z_layer` 与保留走廊。[工具: find_buildable_zone.py][工具: find_buildable_zone.py]

- 严禁只数公园面积不查服务半径与通风廊道连续性 → 服务盲区与热岛滞留 → 按 300/500/1000 m 服务半径（08 分册）+ ≥100 m 连续通风绿廊 + 滨水 50–100 m 留白核对，并由 `carto-visual-inspector` 出图。[国标: GB/T 51346-2019][论文: CFD-GIS ventilation corridors 2018]

- 严禁把林火隔离带/冰雹修缮预算当作“以后再说” → 林缘社区火灾/灾后修缮挤占财政并触发回滚误判 → 高风险区先配瞭望塔+直升机消防+广播塔（游戏机制），≥50 m 防火隔离带与消防 5 分钟覆盖作人工规划参考，预留灾后维修预算/建材库存。[机制: cities2-kb v1.7][国标: GB 51080-2015]

- 严禁在消防服务覆盖不到的（工具 fire 1500 m 缺口或人工 5 分钟行车参考不达标）高层/高密 CBD、工业区不加设消防站 → 火灾救援超时 → 按片区补消防站并清 `EMERGENCY_SERVICE_COVERAGE_GAP`；高层/高密 CBD 与工业区人工复核加密，尽端路可达与消防车道净宽/净高、回车场等现实工程值仅作人工参考、不作 CS2 硬判据。[国标: GB 51080-2015][工具: audit_city_systems.py][人工接管]

## 10. 跨局联动触发条件

| 联动对象 | 触发阈值/条件 | 先查工具 | 放行否决条件 |
|---|---|---|---|
| 04 客货与港口 | 港口/货运 500 m 污染缓冲、150 m 噪声退界；货运穿居住/学校/医院；重卡禁行需替代货运走廊 | `audit_city_systems.py`、`audit_road_hierarchy.py`、`cs2_gridmap` | 敏感建筑落在港口/货运 500 m 或噪声 150 m 内否决；穿越居住片区过境捷径未消除否决；无替代走廊不得启用重卡禁行。[国标: GB 3096-2008][工具: audit_city_systems.py] |
| 05 用地住房 | 污染缓冲内拟划 R/A/B/学校/医院；坡度 >12% 拟建设用地或 6%–12% 高清；高密需 TIA | `find_buildable_zone.py`、`audit_city_systems.py`（`tia_admission`） | 缓冲带内非 G/道路/市政/停车场用途否决；>12% 划建设、6%–12% 建高密或大开挖否决；TIA >2 街坊、人口增量 >10% 警戒/>15% 硬上限、v/c 未人工确认或 >0.85 否决。[国标: GB 50137-2011][工具: find_buildable_zone.py] |
| 07 能源市政 | 取水口 500 m 污染源、污水/回收 300 m、焚烧/填埋 1000 m、变电站 100 m、风电 300 m；垃圾溢流；启用高级工业污染治理前 | `audit_city_systems.py`、`find_buildable_zone.py`、`cs2_gridmap` | `WATER_INTAKE_CONTAMINATION_RISK`、`GARBAGE_OVERFLOW_SECONDARY_POLLUTION` 或污染/噪声缓冲越线未清零否决；政策前未由 07 核垃圾余量否决。[国标: GB 50282-2016][机制: cities2-kb v1.7] |
| 08 公共服务 | 学校/医院（1 类声环境）选址、学位饱和度、应急避难与福祉缺口 | `audit_city_systems.py`、`check_service_coverage.py`、`carto-visual-inspector` | 学校/医院落在污染缓冲或噪声 50 m 内、无 2 条独立生命线通道、或缓冲区划入学校/医院否决；不得用加公园掩盖健康负分。[国标: GB 3096-2008][工具: check_service_coverage.py] |
| 10 形态政策 | 滨水 50–100 m 留白/24 m 限高、通风廊道 ≥100 m、视线通廊 ≥3 条×80 m、地标/政策/拆改 | `carto-visual-inspector`、`audit_city_systems.py`、`audit_multimodal_transit.py` | 滨水贴岸高密或 >24 m、通风廊道被高层板楼堵死、地标周边 v/c >0.85 或未人工确认否决；海岸/水坝/地形/滨水天际线未过 T0 审批否决。[国标: GB/T 51346-2019][人工接管] |

- 联动执行序：先 05 用 `find_buildable_zone.py` 过坡度/缓冲/保留走廊 → 09 用 `audit_city_systems.py` 清噪声/污染/五维/水源红线 → 07 核市政余量 → 04/08/10 复核专项 → 需 T0 审批项（水坝、海岸、填海、地形平整、滨水天际线/留白）报人类市长；任一否决未清零不派 `builder-ops`。[工具: run_audit.py --profile full]

- 跨册数据一致性：09 输出 `NOISE_BUFFER_VIOLATION`、`POLLUTION_BUFFER_VIOLATION`、`DOWNWIND_POLLUTION_RISK`、`AQUIFER_OR_RESOURCE_POLLUTION_RISK`、`GARBAGE_OVERFLOW_SECONDARY_POLLUTION`、`UNOBSERVABLE_MANUAL_CHECK` 及 `revision` 原样进入其他分册，不得二次改写成绿灯。[工具: run_audit.py / source_contract.py]

## 11. 0–5000 人冷启动开荒与人机手操接力（本专业）

- 冷启动前置：先锁定 finite/unlimited 模式并读取 `logs/save-profile.json`、既有 `audit_summary.json` 与 `revision`；未确认主导风向、水流方向、污染源与敏感受体前不批工业/污水/垃圾选址；风向缺失先按保守 `max(基础,1000 m)` 预控，水流/海岸未知标 `[人工接管]`。[工具: find_buildable_zone.py][工具: cs2_gridmap][人工接管]

- 生态骨架与市政先行：开荒第一步先保留 ≥100 m 连续通风绿廊（沿夏季主导风向）、滨水 50–100 m 公共绿地/低密开放带、工业与居住 ≥50 m 防护绿带、快速路/铁路 20–50 m 绿带与 4–6 m 独立慢行廊道；与 01/07 同步预留共同市政走廊/管沟预埋，不先建楼后补管线占绿；先入提案卡/空间注册（含 `z_layer`）再由主控安排道路与分区，禁止先建高层板楼堵死廊道。[国标: GB/T 51346-2019][论文: CFD-GIS ventilation corridors 2018][论文: Planning urban waterfront transformation 2021]

- 避让与选址：首轮优先 ≤6% 核心平地（`terrain_grades.core_flat`）；>12% 生态护坡不划建设用地，6%–12% 只做低密台地；一般工业 ≥400 m、重污染 ≥800 m、焚烧/填埋 ≥1000 m 且置主导风向下风向；风向未知时按 1000 m 保守；取水口上游 500 m 无污染源，污水厂/排污口置下游；缓冲带只做 G/道路/市政/停车场，不划 R/A/B/学校/医院。[工具: find_buildable_zone.py][工具: audit_city_systems.py][国标: GB 50137-2011]

- 噪声基线：主要道路/铁路两侧先按 50 m、次干路 30 m、支路 20 m、风电 300 m、工业 100 m、港口/货运 150 m 预留退界；学校/医院执行 1 类保护并预留声屏障/隔音布局，树带只作辅助；敏感建筑不得贴邻高噪声源。[国标: GB 3096-2008][工具: audit_city_systems.py]

- 五维与水源基线：用 `cs2_gridmap` 核地下含水层（300 m）、沃土（150 m）、渔场（300 m）与污染层，污染源/污水/垃圾不得紧邻；抽水站/渔场不得放在污染水体下游；垃圾回收/转运 ≥300 m、焚烧/填埋 ≥1000 m 下风向并与取水口保持 500 m 红线；垃圾处理余量不足时不同步启用高级工业污染治理。[机制: cities2-kb v1.7][国标: GB 50282-2016][国标: GB 50318-2017]

- 防灾基线：硬线为紧急避难场所 500 m 覆盖、每片区 ≥2 条独立应急通道/双电源与 `audit_road_hierarchy.py` 割边/割点清零（隔离 ≥3 节点或任一居住片区即红灯，先补环路/第二通道）；每 5–10 km² 应急分区、消防站 5–7 km²/5 分钟覆盖、林缘 ≥50 m 防火隔离带为现实规划参考（非 CS2 可判字段，不作红绿门槛），消防覆盖以工具 fire 1500 m + 人工面板复核，林火高风险区配瞭望塔/直升机消防/广播塔预警。[国标: GB/T 51327-2018][国标: GB 51080-2015][论文: Resilient by design][工具: audit_city_systems.py][人工接管]

- 人机接力：人类市长/操作者只需用自然语言提出目标或手改地形/道路/设施，禁止要求人类在提示词里手写 `.py` 脚本名或技术参数；主控映射本册工具与子 Agent。人类手改道路、地形、海岸/水系或设施后必须递增 `revision`，按新 `save_id`/`run_id`/`synthetic`/`revision` 全量重扫；模式画像按 `save_id`+`synthetic` 持久可跨 revision 复用，但 current audit/地图/`spatial-registry` 空间项必须同 revision，旧 revision 一律失效作废，禁止增量拼接。[工具: run_audit.py / source_contract.py][人工接管]

- 审批与禁手：水坝、海岸改造、填海、大规模地形平整、滨水天际线/留白变更一律 `[人工审定/高危]`，给 2 个备选方案并报人类市长；未批准只出方案图/审计报告，不派 `builder-ops`；曲线与影响范围由 `carto-visual-inspector` 出 2D 图与截图留证。[人工接管][理念参考: Waterfront public space 2021]

## 12. 补充验收清单（边界/联动/冷启动）

- [ ] 核 `NOISE_BUFFER_VIOLATION` 只针对住宅/学校/医院且全部清零；所有声源按 `NOISE_BUFFER` 表逐项核距，树带未被当作唯一降噪手段。[工具: audit_city_systems.py][国标: GB 3096-2008]

- [ ] 核 `road_centerline_geometry=ENDPOINTS_ONLY/UNOBSERVABLE` 时已人工截图复核并单独传 `--manual-check-confirm road_centerline_geometry`，未用弦线判绿灯。[工具: audit_city_systems.py][人工接管]

- [ ] 核 `POLLUTION_BUFFER_VIOLATION`/`DOWNWIND_POLLUTION_RISK` 清零；风向未知时已按 `max(base,1000 m)` 保守退界；污染源不可见时保留 `UNOBSERVABLE_MANUAL_CHECK`。[工具: audit_city_systems.py]

- [ ] 核 `WATER_INTAKE_CONTAMINATION_RISK`、`AQUIFER_OR_RESOURCE_POLLUTION_RISK`、`GARBAGE_OVERFLOW_SECONDARY_POLLUTION`、`AIR/WATER/NOISE` 红线无未处置红灯。[工具: audit_city_systems.py]

- [ ] 核缓冲带内只有 G/道路/市政走廊/停车场，无 R/A/B/学校/医院；垃圾溢流未解除前未启用高级工业污染治理。[工具: audit_city_systems.py][机制: cities2-kb v1.7]

- [ ] 核生态骨架：≥100 m 连续通风绿廊、≥3 条 ×80 m 视线通廊、滨水 50–100 m 留白/24 m 限高、工业-居住 ≥50 m 防护绿带与 4–6 m 慢行廊道。[国标: GB/T 51346-2019][论文: Visual pollution / view corridors]

- [ ] 核地形：≤6%/6%–12%/>12% 三级坡度正确分级，台地仅低密且核 `z_layer`；>12% 未划建设用地。[工具: find_buildable_zone.py]

- [ ] 核防灾：500 m 紧急避难覆盖、消防 fire 1500 m 服务覆盖与人工参考 5 分钟行车、`audit_road_hierarchy.py` 割边/割点已补环路或双通道；5–10 km² 应急分区、消防辖区 5–7 km²、林火隔离带 ≥50 m 及人均面积/消防车道净高为现实参考，不作 CS2 硬判据。[国标: GB/T 51327-2018][国标: GB 51080-2015][工具: audit_city_systems.py]

- [ ] 核人工手改后已递增 `revision` 并全量重扫，旧 revision 的 audit/地图/`spatial-registry` 空间项已作废。[工具: run_audit.py / source_contract.py]

- [ ] 核水坝/海岸/填海/地形平整/滨水天际线已标 `[人工审定/高危]` 并获人类市长审批，未自动施工。[人工接管]

- [ ] 核绿地服务：小游园 300 m/0.4 hm²、社区公园 500 m/1.0 hm²、居住区公园 1000 m/5.0 hm² 面积与半径同时达标且未被挤占；人均公园绿地/人均避险面积/最小宽度仅现实背景，不作 CS2 硬门槛。[工具: check_service_coverage.py][国标: GB/T 51346-2019]

- [ ] 核林火/冰雹：高风险区瞭望塔+直升机消防+广播塔、≥50 m 防火隔离带、消防站 5 分钟覆盖与灾后修缮预算；避免把短期灾损误判成规划回滚。[机制: cities2-kb v1.7]

## 13. 来源缺口与人工复核

- 主导风向 `downwind_deg` 可能缺失/未采集：缺失时执行 `max(基础,1000 m)` 保守缓冲并输出 `UNOBSERVABLE_MANUAL_CHECK`，人工查看游戏内风向/污染面板后再复核。[工具: source_contract.py][人工接管]

- 污染源/污染羽流覆盖范围、地下含水层/沃土/渔场资源图层无法从快照完整确认时，必须用 `cs2_gridmap` 实测并留截图；不得把无数据当无污染。[工具: cs2_gridmap][人工接管]

- 噪声源曲线几何（b/c 控制点）、真实水流方向、动态洪水位与海岸线变化非快照可直读字段：分别以 `ENDPOINTS_ONLY` 人工截图复核、地形/流向人工审定处理。[工具: source_contract.py][人工接管]

- 通风廊道/视线通廊/滨水天际线/绿地连续性属视觉与形态判断，需 `carto-visual-inspector` 2D 专题图 + 人工视觉复核，不能仅凭坐标距离报绿。[工具: carto-visual-inspector][论文: CFD-GIS ventilation corridors 2018]

- [ ] 覆盖/健康门禁：仅 `--profile full` 且 19 个 `FULL_REQUIRED_BLOCKS`（`state`/`city_overview`/`budget`/`demand`/`services`/`labor`/`roads`/`buildings`/`terrain`/`gridmaps`/`zoning`/`notifications`/`traffic`/`vehicles`/`road_graph`/`transit_stops`/`transit_lines`/`production`/`resources`）齐全且列表计数一致可输出施工放行语义 `build_allowed`；缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行；任一专项 `health_ok=false` 阻断 build；`service_coverage` 无需求点仅人口 0–5000 为 BOOTSTRAP、人口缺失或 >5000（含 26000）为 DATA_MISSING 且 health_ok=false；`economy_mode` 画像跨 revision 持久、`profile.revision` 仅最近确认不因与 summary revision 不同而阻断，current 审计/地图/时序/决策同 revision；显式 `--run-id` 严格单 run、缺省同 save_id+synthetic 多 run 历史参与斜率，dashboard 仅画像 profile-only 也须完整 run_id。 [工具: run_audit.py][工具: validate_snapshot_schema.py]
