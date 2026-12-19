# 05 用地、住房与增长时序（landuse-housing-agent）
> 目标：职住平衡、可负担小地块、住房阶梯防无家可归、TIA 准入、分期平滑人口。
  - 1 格 = 8 m；
  - 最大可生长地块 6×6 格。
> 前置：先锁定 finite/unlimited 经济模式并绑定 save_id/run_id/synthetic/revision；模式画像按 save_id+synthetic 跨 revision 复用，current 审计/地图/时序必须同 revision，旧 revision 产物失效。 [工具: detect_game_mode.py][工具: run_audit.py]

## 1. 用地结构与职住平衡
- 建成区用地参考：居住 25%–40%、公共管理 5%–8%、工业 15%–30%、道路与交通 10%–25%、绿地与广场 10%–15%。
  - [国标: GB 50137-2011 表 4.4.1]
- 人均指标：城市建设用地 85.1–105.0 m²/人（新建）；
  - 居住 23–38 m²/人；
  - 道路与交通 ≥12 m²/人；
  - 绿地与广场 ≥10 m²/人（公园 ≥8 m²/人）。
  - [国标: GB 50137-2011][国标: GB/T 51328-2018 3.0.4]
- 职住平衡：每个片区就业岗位/住宅人口比例控制 0.6–1.5；
  - 外围新区同步配置商业/办公/工业就业，禁止单一卧城。
  - [论文: 北京职住平衡 2009][论文: 湾区职住 vs 零售 2006]
- 就业优先于零售：职住平衡对减少通勤的效果显著大于零售—住宅混合；
  - 先落就业用地，再补社区商业。
  - [论文: 湾区职住 vs 零售 2006]
- LUTI 闭环：新增住宅/就业前用 `audit_city_systems.py` + `audit_road_hierarchy.py` 评估交通与市政余量；
  - 就业与住房同步分期。
  - [论文: LUTI review 2015]

## 2. Economy 2.0 租金与小地块控贫
- 租金公式：租金随地块价值/建筑等级与住房档次上升；
  - 低收入家庭收入增长慢于高等级地块租金 → 可负担性危机与“低密度贫困”。
  - [机制: cities2-kb Economy 2.0]
- 小地块防高租金：控制单户占地 ≤2×2 格（16×16 m）或 2×3 格（16×24 m）的小型低/中密度住宅占新增住宅 ≥30%；
  - 避免大片 6×6 格大豪宅/大地块推高土地价值并排挤低收入家庭。
  - [机制: cities2-kb Economy 2.0][论文: Gentrification/TOD without displacement]
- 混合与控租：在轨道/公交站 800 m 内混合中高密度与 ≤30% 可负担小地块；
  - 通过地价税/负税补贴与保障房/福利院兜底，防止绅士化把原住民与蓝领挤出。
  - [论文: TOD without displacement 2021][论文: Gentrification]
- 税率调控：住宅税不得为短期收入拉满；
  - 当高租金投诉 >5 或租金负担 >35% 时，增加住宅供给（尤其小地块/中密度），不得继续压缩供给。

## 3. 住房阶梯与无家可归（Homelessness）
- 住房阶梯：庇护/福利院兜底 → 低收入小户型 → 中密度公寓 → 改善型住宅；
  - 每 2–3 万人口预留 1 处福利院/收容所用地，与公共服务绑定。
  - [机制: cities2-kb v1.7]
- 无家可归成因：失业+高租金+低福祉+灾害/破产连锁；
  - 流浪者会占领公园/公共空间，降低吸引力与地价。
  - [机制: cities2-kb]
- 处置顺序：① 增加可负担小地块与就业；
  - ② 启用福利院精准兜底；
  - ③ 清理被占公园并恢复设施；
  - ④ 禁止用拆除公园来“解决”无家可归。
  - [机制: cities2-kb][人工接管: 具体市政救济非游戏全部可模拟]

## 4. 15 分钟生活圈与设施配建（规划局接口）
- 分级规模：15 分钟 800–1000 m（100–125 格）/5–10 万人/1.7–3.2 万套；
  - 10 分钟 500 m（63 格）/1.5–2.5 万人；
  - 5 分钟 300 m（38 格）/0.5–1.2 万人；
  - 居住街坊 0.1–0.3 万人，支路围合 150–250 m（19–31 格）。
  - [国标: GB 50180-2018]
- 公共绿地：15 分钟人均 2.0 m²/公园 ≥5.0 hm²（约 78×78 格）/最小宽度 80 m；
  - 10 分钟 1.0 m²/1.0 hm²/50 m；
  - 5 分钟 1.0 m²/0.4 hm²（约 25×25 格）/30 m。
  - [国标: GB 50180-2018 表 4.0.4]
- 设施半径（工具常量）：幼儿园 300 m；
  - 小学 500 m；
  - 中学 1000 m；
  - 诊所 300 m；
  - 医院 1000 m；
  - 小游园 300 m；
  - 社区公园 500 m；
  - 居住区公园 1000 m。
  - [国标: GB 50180-2018][工具: check_service_coverage.py]
- 租户/住宅分区前先预留学校/诊所/公园/公交站用地；
  - `check_service_coverage.py` 盲区清零后才可扩大住宅。
  - [工具常量]

## 5. TIA 准入与分期开发红线
- TIA 启动阈值（常用）：住宅 ≥5 万 m²、商业/办公 ≥2–5 万 m²、医院/学校 ≥2 万 m² 或枢纽/大型公建；
  - 项目周边 1–3 km 交叉口 v/c 须 ≤0.85–0.90。
  - [国标: CJJ/T 141-2010]
- CS2 单次划区限额：单次高密度住宅 ≤2 个完整街坊（每个 19–31 格见方）且新增住宅 ≤ 现有人口 10%–15%（单期上限 1200 套预警、2400 套或 35% 人口红灯）。
  - [工具: audit_city_systems.py 默认：max(1200, 20% pop) 预警 / max(2400, 35% pop) 红灯]
- TIA 施工前判定（硬门禁）：须同时满足 ≤2 个完整街坊、新增人口 ≤现有人口 10%（警戒带起点）–15%（硬上限）、周边交叉口 v/c 经人工确认且 ≤0.85；任一不满足、缺失或 v/c 未人工确认（盲区 `UNOBSERVABLE_MANUAL_CHECK`）不得放行。
  - 0 人口白纸开荒走 bootstrap 固定上限（默认 ≤1200 人口，以脚本常量为准），不机械套用 10%–15%=0，也不免检街坊与 v/c。
  - 脚本 `audit_city_systems.py` 输出 `tia_admission`（`build_allowed/admission/status/violations`）；`max(1200, 20% pop)` / `max(2400, 35% pop)` 只是事后搬家潮告警，不能当作 TIA 施工前准入绿灯。
  - [国标: CJJ/T 141-2010][工具常量]
- 搬家潮/死亡潮：分期开发（Phased Zoning），每期住宅增量 ≤现有人口 10%–15%，同步扩容水/电/学校/垃圾；
  - `logs/city-log.md` 记录 `residential_added=N` 供脚本监测。
  - [论文: 年龄队列/公共服务][工具]
- 商业需求新平衡（2026 补丁）：住宅需求按收入与就业计算，商业按客流/消费平衡；
  - 商业分区不得脱离实际客流与购买力，空置率高时先查就业/收入/公交可达性，不盲目扩商业。
  - [机制: cities2-kb 2026 补丁]

## 6. 20 行提案卡字段
- 建议分区类型/数量/坐标框（来自 find_buildable_zone.py）；
  - 小地块占比；
  - 职住比变化；
  - TIA 余量（v/c、饱和度）；
  - 同步设施清单；
  - 分期批次；
  - 需人类审批项（新片区总规/滨水/绿地）。
## 7. 地价扩散、防火墙与残余现金流升级（v1.7 深水机制）
- 地价沿路网扩散：高等级/高服务片区地价沿可达道路向外渗透，推高蓝领/工业/小企业租金，形成绅士化挤出。[机制: cities2-kb Economy 2.0][论文: Gentrification/TOD without displacement]
- 地价防火墙（Land Value Firebreak）：在高端住宅/商业与工业/蓝领居住之间布置 ≥100 m（13 格）绿化带/水系/高速/铁路/商办缓冲，且不设连续支路直连；把地价上涨截断在防火墙一侧。[机制: cities2-kb][人工复核: 地形/水系]
- 工业区外缘设物流/仓储/市政缓冲，不与高端住宅共享生活性支路；防火墙内不设小学/诊所（避免吸引家庭）。
- 残余现金流升级：建筑升级依赖住户剩余现金流；高租金/高税/冰雹修房会锁死建筑在 1–2 级；控租 + 合理税率 + 灾后快速修复预算，保证升级链路。[机制: cities2-kb v1.7]
- 小地块 2×2/2×3 格低中密度住宅占新增住宅 ≥30%，作为防高租金与稳定升级的底线供给。

## 8. 边界条件与例外（地形/TIA/地价防火墙/小地块）

### 8.1 地形分级边界与 6%–12% 顺坡低密例外

- 坡度逐格判定（`find_buildable_zone.py` 默认 `core_slope_pct=6.0`、`terrace_slope_pct=12.0`）：≤6% 核心平地（`core_flat`）允许常规密度；6%–12%（>6 且 ≤12）为 `terrace_low_density` 台地，仅低密/顺坡退台，禁止大开挖与高密塔楼；>12% 为 `ecological_no_build` 生态禁建护坡，不划建设用地，保留生态与排水廊道；无高密/住宅例外。 [工具: find_buildable_zone.py][国标: GB 50137-2011]
- 不得按候选地块平均坡度放行：候选矩形内每 1 个 8 m 格均须 ≤12%（核心候选须 ≤6%），混合坡度地块不得靠取平均或削坡“做平”；脚本输出 `terrain_grades` 三类格数、`candidates`（core_flat）与 `terrace_candidates`（`density_cap=low_density_only`）。 [工具: find_buildable_zone.py]
- 6%–12% 顺坡低密例外必须同时满足：① 仅使用 `terrace_candidates`，最短边 ≥12 格（96 m，`min_side_cells=12`），`density_cap=low_density_only`；② 仅低密/顺坡退台，不切坡大开挖、不建高密；③ 核 `logs/spatial-registry.json` 的 `z_layer`（相对地形抬升米数，非绝对海拔）与 `reserved_corridors`，防切坡/滑坡/遮挡；④ 涉及山体/滨水/天际线时过 10 分册与人类市长 T0 审批。 [工具: find_buildable_zone.py][人工接管]
- 选址硬过滤：水域（水深 >0.05 m）、坡度 >12%、任一污染栅格（ground/air/noise）>0.05、`reserved_corridors`/`exclude_rects`、污染源缓冲（风向未知按 `max(基础缓冲,1000 m)`）会被剔除；输入缺 `grid.elevation` 直接报错，不得当 0 放行；默认 `top_k=5`，输出候选边界/质心供提案卡引用。 [工具: find_buildable_zone.py]
- 地形例外上限：大规模地形平整、水坝/海岸/填海、削山造地属于 `[人工接管][人工审定]` T0 事项，AI 规划只读不出手改造地形；人工改造后必须递增 `revision`、重跑 `find_buildable_zone.py` 与全量审计，旧 revision 空间项作废。 [人工接管][工具: run_audit.py]

### 8.2 TIA 边界、计算口径与 0 人口 bootstrap

- 国标启动阈值（常用，具体按地方规定）：住宅 ≥5 万–10 万 m²、商业/办公/酒店 ≥2 万–5 万 m²、医院/学校/体育场馆 ≥2 万 m² 或 500 床位/24 班、交通枢纽/大型停车场/物流仓储 ≥2 万–5 万 m²；主干路交叉口 200 m 内项目从严；评价范围项目周边 1–3 km 及直接影响的主次干路系统，评价年限建成后 3–5 年。 [国标: CJJ/T 141-2010]
- 余量阈值边界：国标常用交叉口饱和度/负荷度宜 ≤0.85–0.90（三级服务水平上限），排队不得超路段/进口道存储长度；本项目 CS2 施工前硬门禁取 `max_v_c=0.85`，`v_c>0.85` 一票 DENY；0.85–0.90 之间不作 CS2 放行绿灯。 [国标: CJJ/T 141-2010][工具: audit_city_systems.py TIA_DEFAULT_MAX_VC=0.85]
- `tia_admission` 必填输入：`tia.blocks`（单次完整街坊数）、`tia.population`（现有人口）、`tia.population_increment`（新增人口）、`tia.v_c`（人工确认的 v/c 数值）、`tia.v_c_confirmed`（人工确认标志，如 `true`/`confirmed`/`人工确认`）；任一缺失即 violation，`build_allowed=false`。 [工具: audit_city_systems.py]
- 硬门禁三条同时满足才 `ALLOW`：① `blocks ≤2`（完整街坊，每个 19–31 格见方）；`blocks` 缺失/负数/>2 分别 `TIA_BLOCKS_MISSING/TIA_BLOCKS_INVALID/TIA_BLOCKS_EXCEEDED`；② 新增人口 ≤现有人口 10%–15%：10% 起进入警戒带，`>10%` 且 `≤15%` 仅 warning 并要求同步扩容学校/水电/垃圾，`>15%` 判 `TIA_POPULATION_INCREMENT_EXCEEDED`，缺失/非正数分别 `TIA_POPULATION_UNKNOWN/TIA_POPULATION_INVALID/TIA_INCREMENT_MISSING/TIA_INCREMENT_NONPOSITIVE`；③ `v_c` 已人工确认且 `0≤v_c≤0.85`，未确认/缺失/负数/超限分别 `TIA_VC_UNCONFIRMED/TIA_VC_MISSING/TIA_VC_INVALID/TIA_VC_EXCEEDED`。 [工具: audit_city_systems.py][国标: CJJ/T 141-2010]
- 0 人口白纸开荒：`population=0` 走 bootstrap 固定上限 `TIA_DEFAULT_BOOTSTRAP_MAX_POP=1200`（新增人口 >1200 判 `TIA_BOOTSTRAP_INCREMENT_EXCEEDED`），不机械套 10%–15%=0；**但仍强制 ≤2 街坊、`v_c` 人工确认且 ≤0.85**，不是免检。 [工具: audit_city_systems.py][机制: cities2-kb]
- 1–5000 人阶段不套 bootstrap：bootstrap 仅用于 `population <= 0`（负数先判非法）；现有人口 1–5000 仍执行 10%–15%（现有人口 2000 → 10%=200 预警起点、15%=300 硬上限；5000 → 500–750），不得把 1200 当整段冷启动期免检额度。 [工具: audit_city_systems.py]
- 事后搬家潮告警（不是准入绿灯）：`audit_city_systems.py` 按 `residential_added`（城市日志/分区历史）判 `max(1200, 20% pop)` 预警 / `max(2400, 35% pop)` 红灯；`logs/city-log.md` 每次施工记 `residential_added=N`，仅在 TIA 已 `ALLOW` 后作为事后监测与降速信号。 [工具: audit_city_systems.py][工具: city_growth_check.py]
- v/c 盲区边界：`cs2_traffic` 只有 `flowPercent`（100%=畅通，与 v/c 反向）、volume、bottlenecks，没有 v/c/排队米数/车道数/限速；严禁把 flowPercent 直接当 v/c 或自动换算。必须由人类查看游戏内“道路信息面板”/“交通信息视图”读取 1–3 km 关键交叉口 v/c，填入 `tia.v_c` 并标 `v_c_confirmed=true`；未确认一律 `UNOBSERVABLE_MANUAL_CHECK` + DENY；端点几何 `ENDPOINTS_ONLY` 的曲线道路不得弦线绿灯，须人工截图并单独确认 `road_centerline_geometry`。 [机制: cities2-kb][工具: source_contract.py][人工接管]
- 工具输出字段：`tia_admission` 含 `applicable/build_allowed/admitted/blocked/admission/status/bootstrap/population/population_increment/blocks/max_blocks/population_limit_10pct/population_limit_15pct/max_allowed_increment/warn_pct/hard_pct/bootstrap_max_population/v_c/v_c_confirmed/max_v_c/violations/warnings`；`admission=ALLOW` 且 `status=APPROVED` 才可提交审批，其余 DENY 先缩批次/调用地/补设施重跑。 [工具: audit_city_systems.py]
- 例外与边界：TIA 硬门禁适用于高密住宅、地标/枢纽/商业加密及触发国标启动阈值的项目；0 人口 bootstrap 首块低密也须过街坊/人口/v_c 三检；低密单街坊不能以“低密”为由跳过地形、服务覆盖与污染/噪声红线；新开片区/高密/滨水/拆改仍须 T0 人类市长批准，TIA 通过不等于自动获施工权。 [国标: CJJ/T 141-2010][人工接管]

### 8.3 地价防火墙边界与例外

- 机制边界：地价随地块价值/建筑等级/住房档次与需求上升，并沿可达道路向外渗透；低密度住宅虽只 1 户也承担整栋租金，高等级/高服务片区会把蓝领/小企业/原住民挤出（绅士化）；公园与服务设施本身也会抬升地价。 [机制: cities2-kb Economy 2.0][论文: Gentrification/TOD without displacement]
- 防火墙硬构成：高端住宅/商业与工业/蓝领居住之间布置 ≥100 m（13 格）防护绿带/水系/高速/铁路/商办缓冲，**不设连续支路直连**；防火墙内不设小学/诊所/高吸引力社区公园/社区服务设施，避免反向抬价与吸引家庭；工业区外缘设物流/仓储/市政缓冲，不与高端住宅共享生活性支路。 [机制: cities2-kb][本手册 09/10 分册]
- 验证边界：由 snapshot-analyst 只读 `cs2_gridmap` 地价层比较防火墙两侧梯度（地价网格只有数值、无来源标注；无读数时人工看地价信息视图并标 `UNOBSERVABLE_MANUAL_CHECK`）；仅划了绿带但支路仍连通则不算防火墙；公交/轨道可跨防火墙但站点与出入口设在外缘干路，不把生活性支路接进蓝领居住内部。 [机制: cities2-kb gridmap][人工接管]
- 例外：自然水体/>12% 生态护坡可作为防火墙组成部分，但其上若有桥梁/支路/连续街道连通则不算阻隔；用地紧张无法放 ≥13 格绿带时，可改用高速/铁路/商办带组合并保持 ≥100 m 总宽与无连续支路直连；任何降级/替代方案须列提案卡并 T0 人类市长批准 + 持续地价复测，不得以“行道树一排”替代。 [人工接管][国标: GB 50137-2011]

### 8.4 小地块底线与例外

- 小地块底线：单户占地 ≤2×2 格（16×16 m）或 2×3 格（16×24 m）的低/中密度住宅占新增住宅 ≥30%；只统计实际交付的低/中密度住宅（工业/商业/办公/公园不计入），6×6 格大豪宅/大地块不抵扣；目标从首批住宅街坊起执行，防止大片大地块推高地价与租金、锁死低收入供给。 [机制: cities2-kb Economy 2.0][论文: TOD without displacement 2021]
- 小地块与升级链：控制单户占地与合理税率/控租/灾后修复预算共同保证残余现金流，避免高租金+高税把建筑锁死在 1–2 级；新增大批住宅前先查 2×2/2×3 可划地块比例与临街可达性，不足 30% 先补小地块再扩高密。 [机制: cities2-kb v1.7][论文: Gentrification]
- 例外（不自动豁免）：6%–12% 顺坡台地、滨水限高/历史风貌或 TOD 核心确因地形/限高导致 2×2 不可行时，须在提案卡写明缺口、同一 15 分钟生活圈内的替代小地块/可负担住房补足地块与批次，经 T0 人类市长批准后才可差额；无等量补足不得扩大高密住宅；>12% 生态禁建与污染/噪声红线无小地块例外。 [人工接管][国标: GB 50180-2018]
- 验收边界：`cs2_zoning` 只有分格统计、无地块多边形，实际小地块占比由 snapshot-analyst 用分区/建筑摘要近似 + 人工截图/2D 图复核；数字不足或几何不可验时标 `UNOBSERVABLE_MANUAL_CHECK`，不得按目标值申报达标。 [机制: cities2-kb][工具: snapshot-analyst cs2_zoning][人工接管]

### 8.5 15 分钟生活圈与绿地边界例外

- 新建区按下限校核公园规模与服务半径（15 分钟 5 hm²/1000 m、10 分钟 1 hm²/500 m、5 分钟 0.4 hm²/300 m）；旧区改建确实无法满足时，不以“立体绿化/屋顶绿化”充数（CS2 无此资产与字段），只能在步行服务半径内用真实小游园/公园资产多点补足并核面积下限与不被住宅/商业/停车挤占；人均公共绿地/宽度等仅现实规划背景，拆改旧城须 T0 人类市长审批。 [国标: GB 50180-2018 4.0.5][工具: scripts/check_service_coverage.py][人工接管]
- 服务半径盲区：`check_service_coverage.py` 以 m 为半径、200 m 网格聚合盲区并按 8 m 对齐给补点；直线半径可能跨高速/铁路/水体等不可步行屏障，屏障两侧不得算同一服务覆盖；须人工截图/2D 图确认步行路径与过街设施，盲区未清不得扩大住宅。 [工具: check_service_coverage.py][人工接管]
- 学校/医院/公园最小规模与宽度不得用“重叠画圈/共享一处”重复充数；居住区公园 5 hm²（约 78×78 格）、社区公园 1 hm²、小游园 0.4 hm²（约 25×25 格）的面积下限与 1000/500/300 m 服务半径按下限校核且不得被住宅/商业/停车挤占；宽度 80/50/30 m 与“10%–15% 体育活动场地/日照阴影线”非 CS2 字段，仅作现实规划背景、不作硬判据。 [国标: GB 50180-2018 表 4.0.4][工具: scripts/check_service_coverage.py]

## 9. Anti-Patterns（严禁→连锁后果→正确替代）

| 严禁 | 连锁后果 | 正确替代 | 溯源 |
|---|---|---|
| 在 >12% 生态护坡划住宅/商业或削山整平 | 切坡/滑坡/排水破坏与生态红线，T1 安全风险 | 保留生态与排水廊道，改选 ≤6% 核心平地或经批准的 6%–12% 顺坡低密台地 | [工具: find_buildable_zone.py][人工接管] |
| 只看平均坡度或把 6%–12% 台地划高密塔楼 | 局部陡坡失稳、遮挡/排水冲突，台地承载被击穿 | 逐格坡度校验，仅 `terrace_candidates`（low_density_only、最短边 ≥12 格）+ z_layer 复核 + T0 审批 | [工具: find_buildable_zone.py][人工接管] |
| 一次高密划区 >2 个完整街坊或新增人口 >15%，或把 1200 当 1–5000 人通用免检 | 搬家潮、学位/水电/垃圾击穿、死亡潮与财政恶化 | 单次 ≤2 街坊、10%–15% 分期；仅 0 人口 bootstrap 用 ≤1200；同步扩容并按期复测 | [工具: audit_city_systems.py][国标: CJJ/T 141-2010] |
| 用缺失/未确认 v/c 或 flowPercent 冒充 v/c 放行 | TIA 假绿灯、路口过饱和溢出，后续拆改代价高 | 人工读取道路面板 v/c（1–3 km 关键交叉口）并标 `v_c_confirmed=true`；未确认 `UNOBSERVABLE_MANUAL_CHECK` + DENY；flowPercent 只作预警 | [工具: audit_city_systems.py][人工接管] |
| 把事后 `max(1200,20%)`/`max(2400,35%)` 告警当 TIA 准入绿灯 | 先放行再报警，搬家潮/学位爆满已发生 | 先过 `tia_admission` 三条件，告警仅作事后降速信号；每期记 `residential_added=N` | [工具: audit_city_systems.py] |
| 人口 0–5000 无需求点把 `check_service_coverage` 的 `NOT_APPLICABLE/BOOTSTRAP` 当作 100% 覆盖，或人口缺失/>5000（如 26000）无需求点误套 BOOTSTRAP 放行 |
先住人后补学校/诊所，或数据缺失被伪装成白纸放行，服务盲区与福祉恶化 |
仅人口 0–5000 且确无需求点才 `BOOTSTRAP/NOT_APPLICABLE`（不伪造 100% 覆盖）；人口缺失或 >5000 无需求点判 `DATA_MISSING`（ok=false、health_ok=false）阻断，先补采/查面板；按 baseline 先铺最小路网/水电气三通/首块低密 ≤1 街坊，首批居民后立即重跑覆盖 | [工具: check_service_coverage.py] |
| 大片 6×6 豪宅推高地价、或用拆除公园解决无家可归 | 绅士化挤出蓝领/原住民、低密度贫困、公共空间吸引力下降 | 小地块 2×2/2×3 占新增住宅 ≥30%，控租+地价防火墙+就业+福利院兜底，禁止拆公园 | [机制: cities2-kb Economy 2.0][论文: Gentrification] |
| 只有绿带却保留连续支路直连高端与工业/蓝领居住 | 地价沿道路渗透，防火墙失效，租金挤出 | ≥100 m 多屏障组合 + 断开连续支路 + 防火墙内不放学校/诊所/高吸引力公园；`cs2_gridmap` 地价层复测 | [机制: cities2-kb][工具: snapshot-analyst cs2_gridmap] |
| 高租金投诉 >5 或租金负担 >35% 时继续压缩住宅供给 | 无家可归与租金危机，劳动力流失 | 增加小地块/中密度供给，控租+定向补贴/地价税；商业按客流/消费平衡不盲目扩 | [机制: cities2-kb 2026 补丁][论文: TOD without displacement 2021] |
| 为凑 15 分钟指标在高速/铁路/水体阻断一侧画圈或重叠计数 | 假覆盖，实际步行不可达，学校/公园指标被架空 | 按真实步行路径与屏障截图复核；公园最小规模/宽度达标；旧城不足走 4.0.5 不低于 50% 路径并人工审批 | [国标: GB 50180-2018 4.0.5][工具: check_service_coverage.py][人工接管] |

## 10. 跨局联动触发条件（05 ↔ 01/02/07/08/09/10）

> 命中触发条件才唤醒对应局；未命中不唤醒。缺乏判定输入时先请 snapshot-analyst 补 `audit_city_systems.py`/`audit_road_hierarchy.py`/`audit_multimodal_transit.py`/`check_service_coverage.py`/`find_buildable_zone.py` 摘要或请人类查看面板，不得按 0 或默认绿灯。 [工具: run_audit.py][人工接管]

| 联动局 | 触发条件（命中即联审） | 先查哪个局/工具 | 05 输出与回执要求 | 溯源 |
|---|---|---|---|---|
| 01 路网 | 新增住宅/商业/就业划区使片区人口或岗位增量上升、周边关键交叉口 v/c 接近或超过 0.85、候选地需接主次干路/桥梁/新匝道、TIA 街坊边界与道路围合冲突 | 先查 01 分册 + `audit_road_hierarchy.py` + `audit_multimodal_transit.py`；v/c 由人工道路面板提供 | 05 输出坐标框、街区数、新增人口、v/c 证据与分期；01 复核路网容量/开口/过境剥离；v/c 未确认则 TIA DENY 不得开工 | [工具: audit_road_hierarchy.py][国标: CJJ/T 141-2010] |
| 02 轨交公交 | 地块位于轨道/BRT 站 400–800 m TOD 圈层、拟高密加密、或新增人口将造成公交覆盖不足 | 先查 02 分册 + `audit_multimodal_transit.py` + `check_service_coverage.py` 公交/地铁覆盖规则 | 05 给混合密度/小地块/可负担比例与生活圈设施预留；02 确认公交频次/站距/换乘 ≤1；无公交接驳不得单方面推高密 TOD | [理念参考: ITDP TOD Standard][国标: GB 50180-2018] |
| 07 市政生命线 | 任一住宅/工业/商业新增分区；水/电/污水/垃圾负载 ≥80% 扩容、≥85% 预警、≥95% 红灯；冬季备用 <20%、40 MW 低压瓶颈或扩容余量未满足 | 先查 07 分册 + `audit_city_systems.py` + `city_growth_check.py`（负载 ≥80% 即将扩容，≥95% P0；电力冬季 ≥20% 备用） | 05 缩小批次/推迟分区并把水电气垃圾扩容列入同步清单；07 确认容量与冗余；07 判 P0 时 05 不得新增住宅/工业分区 | [工具: city_growth_check.py][工具: audit_city_systems.py] |
| 08 公共服务 | 新增住宅批次带来学位压力（饱和度 >85% 黄灯、>100% 红灯）、15 分钟小学/诊所/公园/公交盲区、福利需求（每 2–3 万人 1 处福利院） | 先查 08 分册 + `check_service_coverage.py` + `audit_city_systems.py`（教育饱和度、服务盲区） | 05 分区前预留学校/诊所/公园/公交/福利院用地并分期同步；08 确认覆盖率盲区清零（≥90% 绿、70–90% 黄、<70% 红）；盲区未清不得扩大住宅 | [国标: GB 50180-2018][工具: check_service_coverage.py] |
| 09 生态韧性 | 候选地涉及坡度 >6%/>12%、水域/海岸、污染/噪声缓冲（400/500/800/1000 m）、取水口、含水层 300 m/沃土 150 m/渔场 300 m、通风廊道、滨水留白、风向未知 | 先查 09 分册 + `find_buildable_zone.py` + `audit_city_systems.py`；风向/污染源不可见时人工核验 | 05 仅用通过过滤的核心/台地候选，>12% 不划用地；09 判污染/噪声/水/生态红线；T1 红线未清零不得进入提案卡施工项 | [工具: find_buildable_zone.py][国标: GB 50137-2011] |
| 10 形态政策 | 滨水 50–100 m 退界/限高 24 m、视线通廊、美学红线缺失；拟调地价税/空置税/豪宅税/重卡或燃油禁行等政策；地标/大型公建选址 | 先查 10 分册 + `logs/save-profile.json` 的 `aesthetic_redlines` + 人类市长；未登记先补录 | 05 在地形/高度/留白内给分区方案与 2 个备选；10 复核天际线/风貌/政策组合；美学红线未填或 T0 未批不得施工 | [理念参考: Waterfront public space 2021][人工接管] |

## 11. 0–5000 人口冷启动开荒与人机手操接力

### 11.1 冷启动阶段判据

- 0–5000 人口且确无需求点（0 人口/0 住宅建筑）：`check_service_coverage.py` 输出 `status=BOOTSTRAP/applicable=false/reason=NOT_APPLICABLE`（不得视为 100% 覆盖），`baseline_suggestions` 顺序：① 最小路网骨架（1 条接入集散路/次干路，建议 ≥16 m + 3×3 超级街区支路 8 m 形成可划区完整街坊）；② 水电气三通（预留 ≥20% 容量与 40 MW 低压瓶颈余量，垃圾最小服务量）；③ 首块低密住宅 bootstrap（单次 ≤1 个完整街坊、低密度起步）；④ 首批入住/需求点形成后重跑覆盖，先补小学/诊所/公交站再扩住宅。无需求点但人口缺失或 >5000（例如 26000 人口）判 `status=DATA_MISSING`、`reason=DEMAND_DATA_MISSING`、`ok=false`、`health_ok=false`，阻断 `build_allowed`，不得套用 BOOTSTRAP。 [工具: check_service_coverage.py]
- 0 人口 TIA：新开区仍用 `tia_admission`，`population=0` 走 bootstrap 新增人口 ≤1200，同时 ≤2 完整街坊、v/c 人工确认 ≤0.85；首块低密 ≤1 街坊是服务覆盖 baseline 建议，不是 TIA 免检。 [工具: audit_city_systems.py][工具: check_service_coverage.py]
- 1–5000 人：回归 10%–15% 人口增量（2000 人 → 200 预警/300 硬上限；5000 人 → 500–750），每期同步水电/学校/垃圾并记 `residential_added=N`；`max(1200,20%)`/`max(2400,35%)` 只作事后搬家潮警报。 [工具: audit_city_systems.py]
- 职住与就业：目标仍为片区就业岗位/住宅人口 0.6–1.5；0–5000 人阶段先落/预留工业、办公、商业就业用地与对外货运联系（与 04/06 对接），就业优先于零售，禁止只画住宅做卧城；商业按 2026 补丁看客流/消费平衡，不盲目扩。 [论文: 北京职住平衡 2009][论文: 湾区职住 vs 零售 2006][机制: cities2-kb 2026 补丁]
- 住房底线：首批低密街坊即按小地块 2×2/2×3 ≥30% 方向排布；每 2–3 万人福利院用地早预留（可随人口分期建设）；不建大片 6×6 豪宅；地价防火墙/就业/小地块同时布局。 [机制: cities2-kb v1.7][人工接管]

### 11.2 人机手操接力细则

| 阶段 | AI 规划/只读平台侧 | 人类市长手操/确认 | 回执与判据 | 溯源 |
|---|---|---|---|---|
| 1 模式/身份/revision | 主控确认模式画像已锁定；绑定 `save_id`/`run_id`/`synthetic`/`revision`；改版后旧 revision 审计/地图/时序失效 | 模式未知时人工确认 `finite`/`unlimited`+`unlock_all`，主控写画像 | 无模式不出分区建议；`IDENTITY_*` 阻断；画像可按 save_id+synthetic 跨 revision 复用，但产物必须同 current revision | [工具: detect_game_mode.py][工具: run_audit.py] |
| 2 地形/污染筛选 | snapshot-analyst 只读采数跑 full 体检 + `find_buildable_zone.py`；05 只读摘要给候选坐标/坡度分级 | 风向、污染源可见性、地价/道路面板等盲区由人类截图/面板确认；地形平整/水坝/海岸由人类手操 | `terrain_grades/candidates/terrace_candidates` 与盲区清单齐全；缺 elevation 报错不绿灯 | [工具: find_buildable_zone.py][人工接管] |
| 3 TIA v/c 人机接力 | snapshot-analyst 按人类读数填 `tia.{blocks,population,population_increment,v_c,v_c_confirmed}`；`audit_city_systems.py` 判 ALLOW/DENY | 人类看游戏内道路信息面板/交通信息视图，读 1–3 km 关键交叉口 v/c 并确认；校验风向/道路几何截图 | `admission=ALLOW`+`status=APPROVED` 且 violations 空才可提施工；DENY 先缩批次/改用地/补设施再重跑 | [国标: CJJ/T 141-2010][工具: audit_city_systems.py][人工接管] |
| 4 T0 审批 | 05 出 ≤20 行提案卡，列出 2 个备选与 TIA/设施/分期；主控按 T0–T5 仲裁 | 人类市长批准新片区总规、任何高密住宅、滨水/绿地/拆改、6%–12% 台地改造与美学红线 | 未批只出方案图/报告；批准后才派 builder-ops | [人工接管][机制: cities2-kb] |
| 5 施工与留痕 | 主控派 builder-ops 取 `work-order.lock`（含 revision）→0 倍速→5 槽基准档→dryRun→先路后楼两阶段；Phase A 回读真实 `road_id` | 不支持的地形/海岸/拆改/大型地标由人类手操；人类在关键节点暂停验收 | builder 回执 ≤15 行；>2 次失败熔断；更新 `city-log.md`（`residential_added=N`）/`spatial-registry.json`；主控不读 raw JSON | [工具: work_order_lock.py][人工接管] |
| 6 复测与下一批 | snapshot 复跑 `check_service_coverage.py`/`audit_city_systems.py`/`audit_road_hierarchy.py`；carto 出 2D 图与驾驶舱；05 据新摘要定下一批 | 人类复核 2D 图/截图与面板；对不足/盲区签注 | 服务覆盖盲区清零、TIA 仍 ALLOW、无搬家潮红灯才进下一批；恶化回滚对应基准槽 | [工具: run_audit.py][人工接管] |

### 11.3 05 提案卡与回执必填（≤20 行）

- `[依据]` 引用条款/脚本；`[现状]` 现有人口、TIA 所需 `blocks/population/population_increment/v_c(来源+确认人)`、饱和度/服务覆盖盲区、小地块占比、职住比、地价/租金信号；`[提案]` 候选坐标框（来自 `find_buildable_zone.py`）、分区类型/数量、小地块占比目标、职住比变化、设施预留清单、分期批次、TIA 余量与 bootstrap 或 10%–15% 上限；`[冲突仲裁]` T 级；`[风险/审批]` 人类 T0 项、`[人工接管]` 项与 `UNOBSERVABLE_MANUAL_CHECK` 项。 [工具: check_service_coverage.py][工具: audit_city_systems.py][人工接管]
- builder 回执 ≤15 行须含：`wo_id`、`revision`、分区完成数量/位置、`residential_added=N`、小地块/同步设施实际完成项、失败重试与熔断状态、已更新 `city-log.md`/`spatial-registry.json`；主控据此复测，不把提案目标当实际交付。 [工具: work_order_lock.py][人工接管]

## 12. 来源缺口与人工校核

- v/c/排队/车道/限速：CS2MCP `/city/traffic` 无这些字段，只有 flowPercent/volume/bottlenecks；TIA 的 `v_c` 必须人工读面板并显式确认，缺失不得按 0 或 flowPercent 反推。 [机制: cities2-kb][人工接管]
- 风向/污染源：`cs2_terrain` 只给高程/水深折线栅格，`cs2_gridmap` 只给污染数值层，无风向/源类型/位置；脚本只对人工提供的源做校验，风向未知按 1000 m 保守；源不可见保持 `UNOBSERVABLE_MANUAL_CHECK`。 [工具: find_buildable_zone.py][人工接管]
- 地块几何/小地块占比：`cs2_zoning` 仅返回 byZone 格子统计，无分区多边形/单户地块几何；`list_buildings` 无入住率/容量/租金/利润逐户直读；小地块占比、入住与租金负担只能由摘要 + 人工/2D 图复核。 [机制: cities2-kb][人工接管]
- 道路几何：道路端点弦线 `ENDPOINTS_ONLY` 不得用于曲线段/立交/服务半径/噪声距离结论，须人工截图并单独确认 `road_centerline_geometry`；改线后递增 revision 全量重扫。 [工具: audit_city_systems.py][人工接管]
- 地价网格：`cs2_gridmap` 地价层只有数值无来源标注，防火墙梯度需人工标定并结合面板；`economic_mode/unlock_all` 不在 `/state`，必须画像人工确认。 [工具: detect_game_mode.py][人工接管]
- 旧城绿化替代：不设“立体绿化/垂直绿化”指标（CS2 无此资产与字段），GB 50180 4.0.5 旧区替代只能落地为 300/500/1000 m 服务半径内多点真实小游园/公园，按 0.4/1.0/5.0 hm² 面积下限与不挤占校核，且拆改旧城需人类审批。 [国标: GB 50180-2018 4.0.5][工具: scripts/check_service_coverage.py][人工接管]

## 逐项验收清单（Checklist，供 20 行提案卡引用）
- [ ] 1 格 = 8 m；
- [ ] 最大可生长地块 6×6 格。
- [ ] 建成区用地参考：居住 25%–40%、公共管理 5%–8%、工业 15%–30%、道路与交通 10%–25%、绿地与广场 10%–15%。
- [ ] [国标: GB 50137-2011 表 4.4.1]
- [ ] 人均指标：城市建设用地 85.1–105.0 m²/人（新建）；
- [ ] 居住 23–38 m²/人；
- [ ] 道路与交通 ≥12 m²/人；
- [ ] 绿地与广场 ≥10 m²/人（公园 ≥8 m²/人）。
- [ ] [国标: GB 50137-2011][国标: GB/T 51328-2018 3.0.4]
- [ ] 职住平衡：每个片区就业岗位/住宅人口比例控制 0.6–1.5；
- [ ] [论文: 北京职住平衡 2009][论文: 湾区职住 vs 零售 2006]
- [ ] [论文: 湾区职住 vs 零售 2006]
- [ ] [论文: LUTI review 2015]
- [ ] [机制: cities2-kb Economy 2.0]
- [ ] 小地块防高租金：控制单户占地 ≤2×2 格（16×16 m）或 2×3 格（16×24 m）的小型低/中密度住宅占新增住宅 ≥30%；
- [ ] 避免大片 6×6 格大豪宅/大地块推高土地价值并排挤低收入家庭。
- [ ] [机制: cities2-kb Economy 2.0][论文: Gentrification/TOD without displacement]
- [ ] 混合与控租：在轨道/公交站 800 m 内混合中高密度与 ≤30% 可负担小地块；
- [ ] [论文: TOD without displacement 2021][论文: Gentrification]
- [ ] 当高租金投诉 >5 或租金负担 >35% 时，增加住宅供给（尤其小地块/中密度），不得继续压缩供给。
- [ ] 每 2–3 万人口预留 1 处福利院/收容所用地，与公共服务绑定。
- [ ] [机制: cities2-kb v1.7]
- [ ] [机制: cities2-kb]
- [ ] [机制: cities2-kb][人工接管: 具体市政救济非游戏全部可模拟]
- [ ] 分级规模：15 分钟 800–1000 m（100–125 格）/5–10 万人/1.7–3.2 万套；
- [ ] 10 分钟 500 m（63 格）/1.5–2.5 万人；
- [ ] 5 分钟 300 m（38 格）/0.5–1.2 万人；
- [ ] 居住街坊 0.1–0.3 万人，支路围合 150–250 m（19–31 格）。
- [ ] [国标: GB 50180-2018]
- [ ] 公共绿地：15 分钟人均 2.0 m²/公园 ≥5.0 hm²（约 78×78 格）/最小宽度 80 m；
- [ ] 10 分钟 1.0 m²/1.0 hm²/50 m；
- [ ] 5 分钟 1.0 m²/0.4 hm²（约 25×25 格）/30 m。
- [ ] [国标: GB 50180-2018 表 4.0.4]
- [ ] 设施半径（工具常量）：幼儿园 300 m；
- [ ] 小学 500 m；
- [ ] 中学 1000 m；
- [ ] 诊所 300 m；
- [ ] 医院 1000 m；
- [ ] 小游园 300 m；
- [ ] 社区公园 500 m；
- [ ] 居住区公园 1000 m。
- [ ] [国标: GB 50180-2018][工具: check_service_coverage.py]
- [ ] TIA 启动阈值（常用）：住宅 ≥5 万 m²、商业/办公 ≥2–5 万 m²、医院/学校 ≥2 万 m² 或枢纽/大型公建；
- [ ] 项目周边 1–3 km 交叉口 v/c 须 ≤0.85–0.90。
- [ ] [国标: CJJ/T 141-2010]
- [ ] CS2 单次划区限额：单次高密度住宅 ≤2 个完整街坊（每个 19–31 格见方）且新增住宅 ≤ 现有人口 10%–15%（单期上限 1200 套预警、2400 套或 35% 人口红灯）。
- [ ] [工具: audit_city_systems.py 默认：max(1200, 20% pop) 预警 / max(2400, 35% pop) 红灯]
- [ ] TIA 施工前判定（硬门禁）：须同时满足 ≤2 个完整街坊、新增人口 ≤现有人口 10%（警戒带起点）–15%（硬上限）、周边交叉口 v/c 经人工确认且 ≤0.85；任一不满足、缺失或 v/c 未人工确认（`UNOBSERVABLE_MANUAL_CHECK`）不得放行。
- [ ] 0 人口白纸开荒走 bootstrap 固定上限（默认 ≤1200 人口，以脚本常量为准），不机械套用 10%–15%=0；脚本 `tia_admission` 输出 `build_allowed/admission/status/violations`。
- [ ] 脚本 `max(1200, 20% pop)` / `max(2400, 35% pop)` 只是事后搬家潮告警，不能当作 TIA 施工前准入绿灯。
- [ ] 搬家潮/死亡潮：分期开发（Phased Zoning），每期住宅增量 ≤现有人口 10%–15%，同步扩容水/电/学校/垃圾；
- [ ] 商业需求新平衡（2026 补丁）：住宅需求按收入与就业计算，商业按客流/消费平衡；
- [ ] [机制: cities2-kb 2026 补丁]
- [ ] 地价沿路网扩散：高等级/高服务片区地价沿可达道路向外渗透，推高蓝领/工业/小企业租金，形成绅士化挤出。[机制: cities2-kb Economy 2.0][论文: Gentrification/TOD without displacement]
- [ ] 地价防火墙（Land Value Firebreak）：在高端住宅/商业与工业/蓝领居住之间布置 ≥100 m（13 格）绿化带/水系/高速/铁路/商办缓冲，且不设连续支路直连；把地价上涨截断在防火墙一侧。[机制: cities2-kb][人工复核: 地形/水系]
- [ ] 残余现金流升级：建筑升级依赖住户剩余现金流；高租金/高税/冰雹修房会锁死建筑在 1–2 级；控租 + 合理税率 + 灾后快速修复预算，保证升级链路。[机制: cities2-kb v1.7]
- [ ] 小地块 2×2/2×3 格低中密度住宅占新增住宅 ≥30%，作为防高租金与稳定升级的底线供给。

## 地形分级与顺坡低密开发红线
- [ ] `≤6%`：核心平地，允许核心/常规密度布局与 6×6 格街坊细化；
- [ ] `6%–12%`：等高线顺坡低密台地，仅低密/顺坡退台布局，禁止大开挖与高密塔楼；
- [ ] `>12%`：生态禁建护坡，不划建设用地，保留生态与排水廊道。
- [ ] [工具: find_buildable_zone.py 输出 terrain_grades/candidates/terrace_candidates；常量以脚本为准]
- [ ] 台地项目须同步核 `logs/spatial-registry.json` 的 `z_layer`（相对地形抬升米数，非绝对海拔）与保留走廊，防切坡/滑坡与遮挡。

## 扩充验收清单（边界/反模式/联动/冷启动）

- [ ] 坡度逐格判定：≤6% 核心平地常规；6%–12% 仅 `terrace_candidates` 低密顺坡退台、最短边 ≥12 格、z_layer 复核、T0 人工审批；>12% 生态禁建无例外。 [工具: find_buildable_zone.py][人工接管]

- [ ] 选址过滤水域 >0.05 m、污染栅格 >0.05、保留走廊/排除矩形、污染缓冲（未知风 1000 m）；缺 elevation 不按 0 放行；`terrain_grades/candidates/terrace_candidates` 输出齐全。 [工具: find_buildable_zone.py]

- [ ] TIA 必填 `blocks/population/population_increment/v_c/v_c_confirmed`；三条硬门禁 ≤2 街坊、≤10%–15% 人口增量、人工确认 v/c ≤0.85；0 人口 bootstrap ≤1200 且仍检街坊/v_c；1–5000 人仍用 10%–15%。 [国标: CJJ/T 141-2010][工具: audit_city_systems.py]

- [ ] 事后告警 `max(1200,20% pop)`/`max(2400,35% pop)` 不作准入绿灯；`residential_added=N` 入 city-log；v/c 未确认 `UNOBSERVABLE_MANUAL_CHECK`+DENY，flowPercent 不冒充 v/c。 [工具: audit_city_systems.py][人工接管]

- [ ] 地价防火墙 ≥100 m（13 格）组合屏障 + 不设连续支路直连 + 内不设学校/诊所/高吸引力公园；自然水体/>12% 坡无桥/路连通才计入；例外须 T0 审批 + 持续地价复测。 [机制: cities2-kb][人工接管]

- [ ] 小地块 2×2/2×3 格低/中密度占新增住宅 ≥30%；仅统计实际交付住宅、6×6 大地块不抵扣；6%–12% 台地/TOD 例外须同生活圈等量补足 + T0 审批；不足 30% 不扩高密。 [机制: cities2-kb Economy 2.0][人工接管]

- [ ] 15 分钟公园按 5/1/0.4 hm² 面积下限与 1000/500/300 m 服务半径校核且不被挤占；旧城 4.0.5 仅用服务半径内真实公园资产多点补足（不设立体绿化/人均宽度硬判据）；屏障/曲线几何人工复核，不重复画圈充数。 [国标: GB 50180-2018 4.0.5][工具: scripts/check_service_coverage.py][人工接管]

- [ ] 服务覆盖无需求点口径：人口 0–5000 且确无需求点才 `BOOTSTRAP`（NOT_APPLICABLE，不伪造 100% 覆盖）；人口缺失或 >5000（如 26000）无需求点判 `DATA_MISSING`（ok=false、health_ok=false）阻断 `build_allowed`。 [工具: check_service_coverage.py]
- [ ] 0–5000 人口冷启动按 baseline：最小路网/水电气三通 ≥20% 余量与 40 MW 余量/首块低密 ≤1 街坊/首批入住重跑覆盖；BOOTSTRAP 不算 100% 覆盖。 [工具: check_service_coverage.py]
- [ ] 覆盖/健康门禁：仅 `--profile full` 且 19 个 `FULL_REQUIRED_BLOCKS` 齐全、列表计数一致可输出施工放行语义 `build_allowed`；缺块/自报 full 判 `MISSING_REQUIRED_BLOCK`/`COVERAGE_INCOMPLETE` 不放行；任一专项 `health_ok=false` 判 `STEP_HEALTH_FAIL`/`CITY_HEALTH_NOT_OK` 阻断 build；`economy_mode` 画像跨 revision 持久、`profile.revision` 仅最近确认不因与 summary revision 不同而阻断，current 审计/地图/时序/决策必须同 revision，跨 revision 改动新 run 全量重扫。 [工具: run_audit.py][工具: validate_snapshot_schema.py]

- [ ] 跨局 6 条触发（01/02/07/08/09/10）命中即联审；缺输入先补审计摘要或人工面板；05 提案卡 ≤20 行、builder 回执 ≤15 行、T0 未批不施工。 [工具: run_audit.py][人工接管]
