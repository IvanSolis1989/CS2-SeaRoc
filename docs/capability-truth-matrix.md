# CS2MCP 静态能力真值表（源码直读 · 离线生成）

> 单一证据源：`vendor/cities-skylines-2-mcp/mcp-server/src/index.ts`（MCP 工具注册与桥接路径）、`vendor/cities-skylines-2-mcp/CS2MCP.Bridge/HttpBridgeServer.cs`（`IsMutatingPath`）与 `RequestHandlers*.cs`（返回 JSON 契约）。
> 代码镜像：`scripts/source_contract.py`（`READ_ONLY_TOOLS` / `WRITE_TOOLS` / `METRICS`）；本文件由该真值表生成，不依赖游戏启动与联网。

## 0. 总览

- MCP 工具总数 **83**：只读工具 **45**，写/改/控速/存档/相机写工具 **38**（其中 `cs2_set_camera` 仅相机视角，`carto-visual-inspector` 经白名单只读使用）。
- 规划院监控指标 **81** 项：`[源码直读]` **36** / `[间接推算]` **21** / `[当前盲区/人工盯面板]` **24**。
- 盲区统一契约：`status: "UNOBSERVABLE_MANUAL_CHECK"`（附 `manual_check_hint` 提示人工查看游戏内对应信息面板），严禁静默按 `0` 返回正常/绿灯。

### 关键源码结论（易误判点）

- `/state` **没有** `money`、`unlimited_money`、`economy_mode`、`unlock_all` 字段：只有 `gameMode/isLoading/cityLoaded/cityName/simulation{...}`；经济模式/全解锁必须人工确认并写入画像。
- `/city/traffic` 给出的是 **flowPercent（100%=畅通，低值用于定位拥堵）**、volume、bottlenecks；**没有 v/c、排队米数、车道数、限速**。`cs2_vehicles` 只有停驶计数/queueHeads/deadlocks。
- `/city/zoning` 只返回 `byZone{cells,occupied,empty}` 格子统计，**没有分区多边形/地块几何**；`/city/mapdata`、`/city/zoning/cells`、`/infoviews` 等桥接端点未注册为 MCP 工具。
- `/city/terrain` 返回 `heights[]`/`waterDepths[]` 行主序栅格；坡度、水域掩膜均为**间接推算**。`/city/gridmap` 只返回污染/地价/地下水数值栅格，不含污染源类型/位置/缓冲区或风向。
- `/city/buildings` 列表只给 `entity/prefab/isSubBuilding/position`，无入住率、入住容量、学位容量/在校生、企业租金/利润；逐实体 `cs2_inspect` 可给 `renterCount/renters[{prefab,citizens,employees}]/employees`（最多前 20 个租户摘要），但入住容量/入住率仍盲。受体与设施类型只能按 prefab 关键词**间接推算**。
- `/transit/lines` 的 `usage` 是瞬时在车人数/容量；注释明确**不保存逐线日客流历史**，`daily_riders/daily_capacity/trips_per_day` 均为盲区。
- `/city/services` 电力只有当前 `production/consumption/fulfilledConsumption/batteryCharge/batteryCapacity/import/export`；无冬季峰值、光伏拆分、变电站负载/高压环网；水务无取水口/排污口流向；垃圾只有 `accumulationRate`。

## 1. 当前版本暴露的只读 MCP 工具（45 个）

| 工具名 | 桥接端点 | 真实 JSON 返回字段（源码直读） |
|---|---|---|
| `cs2_ping` | `GET /ping` | bridge 存活与版本信息（非城市数据） |
| `cs2_game_state` | `GET /state` | gameMode, isLoading, cityLoaded, cityName, simulation{paused, selectedSpeed, effectiveSpeed, frameIndex, gameDateTime, forcedPause} |
| `cs2_city_overview` | `GET /city/overview` | cityName, population, populationWithMoveIn, averageHappiness, averageHealth, money, xp, gameYear, gameDateTime, simulationPaused, simulationSpeed |
| `cs2_demand` | `GET /city/demand` | note, residential{householdDemand, buildingDemand{lowDensity,mediumDensity,highDensity}, factors{lowDensity,mediumDensity,highDensity}}, commercial{companyDemand,buildingDemand,factors}, industrial{...}, office{...}, storage{companyDemand,buildingDemand} |
| `cs2_screenshot` | `GET /screenshot?width=` | PNG 图像（MCP image content，base64；无 JSON 字段） |
| `cs2_budget` | `GET /city/budget` | note, totalIncome, totalExpenses, totalTaxIncome, balance, moneyDelta, income{<IncomeSource>:int}, expenses{<ExpenseSource>:int} |
| `cs2_city_services` | `GET /city/services` | electricity{production,consumption,fulfilledConsumption,batteryCharge,batteryCapacity,import,export}, water{freshCapacity,freshConsumption,sewageCapacity,sewageConsumption,freshImport,freshExport,sewageExport}, garbage{accumulationRate}, note |
| `cs2_labor` | `GET /city/labor` | employed, unemploymentRate, homelessCitizens, homelessnessRate, jobs{total,free,totalByEducation{...},freeByEducation{...}}, ageStructure{children,teens,adults,seniors,totalCitizens} |
| `cs2_statistics` | `GET /city/statistics?type=&parameter=&samples=` | type, parameter, current, samplesReturned, totalSamples, note, frames[], values[] |
| `cs2_get_taxes` | `GET /city/taxes` | allowedRange{min,max}, stalenessWarning, taxRates{<TaxAreaType>:{rate, effectiveRateSpan{min,max}}} |
| `cs2_policies` | `GET /city/policies` | note, stalenessWarning, policies[{name,title,active,adjustment,hasSlider,locked}] |
| `cs2_service_budgets` | `GET /city/service-budgets` | note, services[{name, budgetPercent, efficiencyPercent, estimatedUpkeep, buildings}]（严格数组；source-aligned 快照拒绝字典形态，legacy 字典仅保留展示兼容且标 UNVERIFIED，不是源码直读） |
| `cs2_find_prefabs` | `GET /prefabs?category=&query=&limit=` | category, totalMatches, returned, note, stalenessWarning, prefabs[{name,type,locked}] |
| `cs2_list_buildings` | `GET /city/buildings` | totalMatches, returned, note, buildings[{entity{index,version}, prefab, isSubBuilding, position{x,y,z}}] |
| `cs2_list_zones` | `GET /zones` | note, stalenessWarning, zones[]（可分区类型名） |
| `cs2_list_roads` | `GET /city/roads` | totalMatches, returned, note, roads[{entity{index,version}, prefab, start{x,z}, end{x,z}, length}] |
| `cs2_get_camera` | `GET /camera` | pivot{x,y,z}, position{x,y,z}, angle{x,y}, zoom, note |
| `cs2_terrain` | `GET /city/terrain?resolution=` | resolution, worldMin, worldMax, cellSize, note, heights[resolution² row-major 米], waterDepths[resolution²] |
| `cs2_gridmap` | `GET /city/gridmap?layer=` | layer, textureSize, worldMin, worldMax, cellSize, unit, note, values[textureSize² row-major] |
| `cs2_zoning` | `GET /city/zoning` | scope, zonableCells, zonedCells, note, byZone{<zone>:{cells,occupied,empty}} |
| `cs2_notifications` | `GET /city/notifications` | total, returned, countsByType{<prefab>:int}, note, notifications[] |
| `cs2_inspect` | `GET /entity/inspect?index=&version=` | entity{index,version}, prefab?, position?, flags[], renterCount/renters[{prefab,citizens,employees}]（最多 20 条）, employees?（按实体类型；入住容量/入住率仍不可直读） |
| `cs2_get_loan` | `GET /city/loan` | currentLoan{amount,dailyInterestRate,dailyPayment}, creditworthiness, note |
| `cs2_get_fees` | `GET /city/fees` | note, fees{<PlayerResource>:{fee,estimatedMonthlyIncome,sliderRange{min,max,defaultValue}}} |
| `cs2_list_objects` | `GET /city/objects` | totalMatches, returned, note, objects[{entity,prefab,position,...}] |
| `cs2_tiles_info` | `GET /city/tiles` | totalTiles, ownedTiles, availableToPurchase, upkeepEnabled, upkeepCostMultiplier, note |
| `cs2_list_districts` | `GET /districts` | count, note, districts[{entity{index,version},center{x,z},polygonNodes,activePolicies}] |
| `cs2_district_policies` | `GET /district/policies?district=` | district{index,version}, policies[{name,title,active,adjustment,locked}] |
| `cs2_list_transit_stops` | `GET /transit/stops` | totalMatches, returned, note, stops[{entity,type,passenger,cargo,outsideConnection,name,prefab,position,station,road,active,lines[]}], placeablePrefabs? |
| `cs2_production` | `GET /city/production` | note, stalenessWarning, count, topDeficits[{resource,balance}], topSurpluses[], resources[{resource,unit,tradable,production,consumption,balance,status,households,companies,breakdown{...},panelFinalConsumers,importExport,stored,maxProduction}] |
| `cs2_resources` | `GET /city/resources?resource=&resolution=` | resource, approach, resolution, worldMin, worldMax, cellSize, unit, note, totals, clusterThreshold, clusters[], values[] |
| `cs2_list_transit_lines` | `GET /transit/lines` | totalMatches, returned, note, lines[{entity,name,number,type,isCargo,prefab,color,active,visible,schedule,stops,vehicles,passengersOnBoard,usage,lengthMeters,stopList?}] |
| `cs2_list_map_tiles` | `GET /city/tiles/list` | totalTiles, ownedTiles, permitsRemaining, moreMilestonesGrantPermits, money, totalMatches, returned, note, tiles[] |
| `cs2_traffic` | `GET /city/traffic` | cityTrafficFlowPercent, cityTrafficVolume, cityRoadsAveraged, area, roadsInArea, roadsWithTraffic, congestedRoads{below50Percent,below25Percent}, bottlenecks{count,lanes,items[]}, worstRoads[{road,prefab,start,end,length,flowPercent,worstPeriodFlowPercent,flowByPeriod[4],volume}], note |
| `cs2_vehicles` | `GET /city/vehicles` | drivingVehicles, stoppedVehicles, byType{}, area, inArea{vehicles,stopped,byType,destinations,stoppedWaitingFor}, queueHeads[], deadlocks{count,items[{vehiclesInLoop,vehiclesQueued,locations}]}, note |
| `cs2_road_graph` | `GET /city/road-graph?x=&z=&radius=&limit=&query=&nets=` | area{x,z,radius}, roadsMatched, roads[{road{index,version},prefab,startNode,endNode,start{x,y,z},end{x,y,z},length,partOfBuilding,flowPercent,volume}], junctions[{node{index,version},position{x,y,z},roadsConnected,segmentsConnected,partOfBuilding,trafficLights,roundabout,outsideConnection}], note（端点 start/end 的 x/y/z 均真实暴露，y 为源码直读真实高程；曲线 b/c 控制点仍盲，渲染/噪声按端点弦线 ENDPOINTS_ONLY 标注） |
| `cs2_prefab_info` | `GET /prefabs/info` | prefab 尺寸/放置规则（dimensions/placement 字段，按 prefab 类型） |
| `cs2_buildings_near` | `GET /city/buildings/near` | 附近建筑列表（实体、prefab、位置、距离等） |
| `cs2_line_policies` | `GET /transit/lines/policies?line=` | line{index,version}, name, policies[{name,title,active,adjustment,slider,locked}] |
| `cs2_line_vehicles` | `GET /transit/lines/vehicles?line=` | line{index,version}, name, transportType, vehicles/车型清单（可选设置） |
| `cs2_popups` | `GET /ui/popups` | blockingPopupsEnabled, autoDismissDuringRuns, pendingMilestonePopup, pendingSignaturePopups, forcedPause, note |
| `cs2_wait_simulation` | `轮询 /state + /city/overview` | 等待模拟暂停后返回 game state 与 city overview（字段同两接口） |
| `cs2_grid_status` | `GET /build/grid/status` | jobs[] 或 id, state, error, summary, counts{total,done,ok,failed,skipped,pending,cancelled}, cancelRequested, zoning, note |
| `cs2_district_detail` | `GET /districts/detail?district=` | district{index,version}, name, prefab, center{x,z}, polygonArea, surfaceArea, nodeCount, nodes[], activePolicies, note |
| `cs2_tool_status` | `GET /build/tools/status` | activeTool, tools[], watchdogReactivations, lastReactivated |

未注册为 MCP 工具的桥接端点（脚本不得假设可调用）：`/city/zoning/cells`、`/city/mapdata`、`/infoviews`、`/game/maps`、`/game/saves`、`/game/themes` 等；如需这些数据只能由人看游戏内面板/截图或等待上游升级，当前一律按盲区处理。

## 2. 规划院指标真实能力矩阵

### 2.1 [源码直读]（36 项）

| 指标 ID | 领域 | 源码来源与字段 | 消费脚本 |
|---|---|---|---|
| `simulation_state` | 基础 | cs2_game_state: state.gameMode/isLoading/cityLoaded/cityName/simulation{paused,selectedSpeed,effectiveSpeed,frameIndex,gameDateTime,forcedPause} | run_audit,snapshot |
| `city_overview_core` | 基础 | cs2_city_overview: cityName/population/populationWithMoveIn/money/xp/gameYear/gameDateTime/averageHappiness/averageHealth | detect_game_mode,city_growth_check,audit_city_systems |
| `budget_totals` | 经济 | cs2_budget: totalIncome/totalExpenses/totalTaxIncome/balance/moneyDelta/income{}/expenses{} | city_growth_check,audit_city_systems |
| `city_demand_rci` | 用地 | `cs2_demand`: `residential.householdDemand`，`buildingDemand` 与 `factors` 的原生 `lowDensity`、`mediumDensity`、`highDensity`，以及 `commercial`、`industrial`、`office`、`storage` | city_growth_check,run_audit |
| `electricity_flow` | 市政 | cs2_city_services: electricity{production,consumption,fulfilledConsumption,batteryCharge,batteryCapacity,import,export} | audit_city_systems,city_growth_check |
| `water_sewage_balance` | 市政 | cs2_city_services: water{freshCapacity,freshConsumption,sewageCapacity,sewageConsumption,freshImport,freshExport,sewageExport} | audit_city_systems,city_growth_check |
| `garbage_accumulation_rate` | 市政 | cs2_city_services: garbage.accumulationRate | audit_city_systems |
| `labor_market` | 社会 | cs2_labor: employed/unemploymentRate/homelessCitizens/homelessnessRate/jobs{total,free,totalByEducation,freeByEducation}/ageStructure{children,teens,adults,seniors,totalCitizens} | city_growth_check,audit_city_systems |
| `tax_rates` | 经济 | cs2_get_taxes: allowedRange{min,max}/stalenessWarning/taxRates{<area>:{rate,effectiveRateSpan}} | run_audit |
| `policies_state` | 政策 | cs2_policies: stalenessWarning/policies[{name,title,active,adjustment,hasSlider,locked}] | run_audit |
| `service_budgets_state` | 经济 | cs2_service_budgets: services[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}] | run_audit |
| `statistics_series` | 时序 | cs2_statistics(type=...): type/parameter/current/samplesReturned/totalSamples/frames[]/values[] | forecast_trends,run_audit |
| `roads_inventory` | 路网 | cs2_list_roads: totalMatches/returned/roads[{entity,prefab,start{x,z},end{x,z},length}] | audit_road_hierarchy,render_planning_map,audit_city_systems |
| `buildings_inventory` | 用地 | cs2_list_buildings: totalMatches/returned/buildings[{entity,prefab,isSubBuilding,position{x,y,z}}] | check_service_coverage,render_planning_map |
| `terrain_and_water` | 生态 | cs2_terrain: resolution/worldMin/worldMax/cellSize/heights[number[] row-major]/waterDepths[number[] row-major] | find_buildable_zone,render_planning_map |
| `gridmap_layers` | 生态 | cs2_gridmap(layer=landValue\|groundPollution\|airPollution\|noisePollution\|groundWater\|groundWaterPollution): layer/textureSize/worldMin/worldMax/cellSize/unit/values[] | find_buildable_zone,audit_city_systems |
| `zoning_cells_snapshot` | 用地 | cs2_zoning: scope/zonableCells/zonedCells/byZone{<zone>:{cells,occupied,empty}} | run_audit,city_growth_check |
| `zone_types_catalog` | 用地 | cs2_list_zones: zones[] | run_audit |
| `notifications_icons` | 社会 | cs2_notifications: total/returned/countsByType{}/notifications[{type,priority,location,target}] | run_audit |
| `traffic_report_flow` | 交通 | cs2_traffic: cityTrafficFlowPercent/cityTrafficVolume/cityRoadsAveraged/roadsInArea/roadsWithTraffic/congestedRoads/bottlenecks{count,lanes,items}/worstRoads | audit_road_hierarchy,run_audit |
| `vehicles_census` | 交通 | cs2_vehicles: drivingVehicles/stoppedVehicles/byType/inArea{vehicles,stopped,byType,destinations,stoppedWaitingFor}/queueHeads/deadlocks{count,items} | audit_road_hierarchy,audit_multimodal_transit,run_audit |
| `road_graph_topology` | 路网 | cs2_road_graph: area/roadsMatched/roads[{road,prefab,startNode,endNode,start,end,length,partOfBuilding,flowPercent,volume}]/junctions[{node,position,roadsConnected,segmentsConnected,trafficLights,roundabout,outsideConnection}] | audit_road_hierarchy,audit_multimodal_transit,render_planning_map |
| `transit_stops` | 交通 | cs2_list_transit_stops: stops[{entity,type,passenger,cargo,outsideConnection,name,prefab,position,station,road,active,lines}] | audit_multimodal_transit,check_service_coverage,render_planning_map |
| `transit_lines` | 交通 | cs2_list_transit_lines: lines[{entity,name,number,type,isCargo,prefab,active,visible,schedule,stops,vehicles,passengersOnBoard,usage,lengthMeters,stopList}] | audit_multimodal_transit,audit_city_systems,render_planning_map |
| `districts_inventory` | 用地 | cs2_list_districts/cs2_district_detail: districts[{entity,center,polygonNodes,activePolicies}] / detail{nodes,activePolicies,polygonArea} | run_audit |
| `production_resources` | 经济 | cs2_production: count/topDeficits/topSurpluses/resources[{resource,unit,tradable,production,consumption,balance,status,households,companies,breakdown,panelFinalConsumers,importExport,stored,maxProduction}] | audit_city_systems,city_growth_check |
| `natural_resource_maps` | 生态 | cs2_resources(resource=...): resource/approach/resolution/worldMin/worldMax/cellSize/unit/totals/clusterThreshold/clusters/values[] | audit_city_systems |
| `map_tiles_and_money` | 经济 | cs2_list_map_tiles/cs2_tiles_info: tiles[]/totalTiles/ownedTiles/permitsRemaining/money/availableToPurchase/upkeepEnabled | run_audit |
| `camera_state` | 基础 | cs2_get_camera: pivot{xyz}/position{xyz}/angle{xy}/zoom | carto-visual-inspector |
| `popups_state` | 基础 | cs2_popups: blockingPopupsEnabled/autoDismissDuringRuns/pendingMilestonePopup/pendingSignaturePopups/forcedPause | run_audit |
| `objects_inventory` | 生态 | cs2_list_objects: objects[] | run_audit |
| `prefabs_catalog` | 基础 | cs2_find_prefabs/cs2_prefab_info: prefabs[{name,category,...}]/dimensions | run_audit |
| `loan_and_fees` | 经济 | cs2_get_loan/cs2_get_fees: loan{...}/fees{...} | run_audit |
| `specialized_areas` | 经济 | cs2_specialized_area: existingAreas[] | run_audit |
| `tool_status` | 基础 | cs2_grid_status/cs2_tool_status: running/stages/activeTool/watchdog | builder-ops,run_audit |
| `statistics_crime_rate` | 社会 | cs2_statistics(type=CrimeRate/...): current + values[] 时间序列 | audit_city_systems,run_audit |

### 2.2 [间接推算]（21 项）

| 指标 ID | 领域 | 源码来源与字段 | 消费脚本 |
|---|---|---|---|
| `slope_from_terrain` | 生态 | cs2_terrain heights[] + cellSize 差分 → 坡度% | find_buildable_zone |
| `water_mask_from_depth` | 生态 | cs2_terrain waterDepths[] >0.05 → 水域掩膜 | find_buildable_zone,render_planning_map |
| `road_class_inference` | 路网 | cs2_list_roads/cs2_road_graph prefab 名称 → expressway/arterial/collector/local | audit_road_hierarchy,render_planning_map |
| `road_topology_graph` | 路网 | cs2_road_graph roads.startNode/endNode + junctions → 图/割边/割点/空间句法/断头路 | audit_road_hierarchy |
| `highway_opening_spacing` | 路网 | cs2_road_graph prefab 含 ramp/匝道或快速路-地方路节点 → 开口间距 | audit_road_hierarchy,audit_multimodal_transit |
| `traffic_flow_proxy` | 交通 | cs2_traffic flowPercent/worstRoads + cs2_vehicles stopped/queueHeads/deadlocks | audit_road_hierarchy,audit_multimodal_transit |
| `power_reserve_ratio` | 市政 | cs2_city_services electricity production-consumption(+battery/import) / consumption | audit_city_systems,city_growth_check |
| `water_sewage_load` | 市政 | cs2_city_services water.freshConsumption/freshCapacity + sewageConsumption/sewageCapacity | audit_city_systems,city_growth_check |
| `bankruptcy_horizon` | 经济 | cs2_city_overview money + cs2_budget balance(月率) → 可支撑月/周 | city_growth_check,audit_city_systems |
| `resource_deficit_proxy` | 经济 | cs2_production resources.balance/consumption → 缺口代理比例 | audit_city_systems |
| `receptor_classification` | 社会 | cs2_list_buildings prefab 名称关键词 + position → 住宅/学校/医院等受体点（住宅另按游戏给的建筑种类排除仓库、消防队） | audit_city_systems,check_service_coverage |
| `facility_classification` | 社会 | cs2_list_buildings prefab + cs2_list_transit_stops type/position → 15 分钟设施点 | check_service_coverage |
| `service_distance_coverage` | 社会 | 上述设施/需求点坐标 + 规则半径 → 几何覆盖率/盲区簇 | check_service_coverage |
| `transit_feeder_gap` | 交通 | cs2_list_transit_stops position/type/station + cs2_list_transit_lines type/usage → 接驳缺口/超载 | audit_multimodal_transit |
| `line_usage_load` | 交通 | cs2_list_transit_lines usage(在车/容量) + vehicles/passengersOnBoard | audit_multimodal_transit |
| `zoning_occupancy_pct` | 用地 | cs2_zoning byZone{<zone>:{cells,occupied,empty}} → 占用率 | run_audit |
| `budget_expense_categories` | 经济 | cs2_budget expenses{} 分类汇总/归并 | audit_city_systems,city_growth_check |
| `pollution_hotspot_grid` | 生态 | cs2_gridmap groundPollution/airPollution/noisePollution values[] + cellSize → 热点栅格 | find_buildable_zone,audit_city_systems |
| `road_noise_distance` | 生态 | cs2_road_graph prefab 等级 + start/end + cs2_list_buildings 受体坐标 → 声环境退界距离 | audit_city_systems |
| `z_layer_from_road_y` | 路网 | cs2_road_graph start.y/end.y - cs2_terrain 高程插值(x,z) → 相对地形抬升米数(datum=relative_to_terrain_m)；容差内映射最近 z_layer，超差/缺数据输出 UNKNOWN | audit_road_hierarchy,spatial_registry |
| `district_policy_active` | 政策 | cs2_district_policies/cs2_district_detail activePolicies + cs2_policies | run_audit |

### 2.3 [当前盲区/人工盯面板]（24 项）

| 指标 ID | 领域 | 源码缺口/说明 | 体检脚本 | status 与人工面板提示 |
|---|---|---|---|---|
| `game_economy_mode_unlock_all` | 基础 | 当前 /state 仅返回 gameMode/isLoading/cityLoaded/cityName/simulation；无 unlimited_money/economy_mode/unlock_all 字段 | detect_game_mode | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『选项/难度』或资金栏是否显示无限金钱（∞）与全解锁状态，并以 --confirm 写入画像。 |
| `traffic_v_c_queue_lanes_speed` | 交通 | cs2_traffic/cs2_vehicles/cs2_road_graph 无 v/c、排队米数、车道数、限速字段 | audit_road_hierarchy,audit_multimodal_transit | `UNOBSERVABLE_MANUAL_CHECK` — 游戏里没有通行能力和 v/c，禁止用 flowPercent、volume 或瓶颈标记代算。路口是否通畅，用 junction_review.py 取样并生成核对单，由市长核实；排队、车道数和限速按面板或现场证据记录。 |
| `zoning_landuse_polygons` | 用地 | cs2_zoning 只返回 byZone 格数；无地块/用途多边形 Geometry | audit_road_hierarchy,audit_multimodal_transit | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『分区/区划地图』与『区域面板』确认用地多边形与建筑实际占用；MCP 只给格子统计。 |
| `pollution_source_inventory` | 生态 | 无污染源实体列表/类型/半径字段；仅 gridmap 数值栅格 | find_buildable_zone,audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内污染/空气/噪声信息视图，确认污染源类型、位置与缓冲区；MCP gridmap 只给污染数值栅格。 |
| `downwind_weather_temperature` | 生态 | /state 与各接口无风向、温度、季节字段 | find_buildable_zone,audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『天气/空气污染信息视图』的主导风向箭头与温度/季节。 |
| `winter_peak_solar_split` | 市政 | services.electricity 仅有当前 production/consumption/battery/import/export；无冬季峰值/太阳能占比 | audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『电力信息视图』与发电站面板，核对冬季峰值、光伏/非光伏构成、变电站负载与高压环网。 |
| `substation_loads_hv_ring_40mw` | 市政 | 无变电站列表、负载、高压环网、低压 40MW 瓶颈暴露字段 | audit_city_systems,city_growth_check | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『电力信息视图』与发电站面板，核对冬季峰值、光伏/非光伏构成、变电站负载与高压环网。 |
| `water_intake_sewage_flow` | 市政 | 无取水口/排污口实体及管网流向字段 | audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『水务/污水信息视图』，核对取水口与排污口上下游方向及管网流向。 |
| `garbage_processing_backlog` | 市政 | services.garbage 仅有 accumulationRate；无处理能力/积压量/溢流 | audit_city_systems,city_growth_check | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『垃圾信息视图』与垃圾处理设施面板，核对处理能力、积压量与溢流。 |
| `education_capacity_enrollment` | 社会 | 无分学段学校容量/在校生/饱和度字段（仅可查 cs2_statistics 城市级序列） | audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『教育信息视图』与学校面板，核对各学段容量、在校人数与饱和度。 |
| `births_deaths_counts` | 社会 | cs2_labor.ageStructure 只给年龄段人数；无出生/死亡人数计数 | audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『人口/人口统计』面板，核对出生/死亡人数与年龄结构；labor 只读接口仅给年龄结构。 |
| `company_rent_profit_complaints` | 经济 | 无企业级租金负担、利润率、高租金投诉字段 | audit_city_systems,city_growth_check | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『经济/企业』面板，核对租金负担、利润率、高租金投诉与进口依赖度。 |
| `import_dependence_exact_share` | 经济 | production.importExport 为仓储贸易净额；无各资源进口占比精确字段（仅能用 balance/consumption 代理） | audit_city_systems,city_growth_check | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『经济/企业』面板，核对租金负担、利润率、高租金投诉与进口依赖度。 |
| `wellbeing_factor_breakdown` | 社会 | overview 仅 averageHappiness/averageHealth；无健康/福祉分项因子 | audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『幸福度/城市服务』面板，核对健康与福祉分项因子；overview 只给平均幸福/健康总值。 |
| `nonrenewable_remaining_depletion` | 生态 | cs2_resources 给单次栅格值；无剩余百分比与枯竭速率字段 | audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『自然资源』面板，核对矿藏/石油/沃土/渔场剩余百分比与枯竭速度。 |
| `aquifer_fertile_fishing_zones` | 生态 | 无含水层/沃土/渔场法定保护区边界字段 | audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『自然资源』面板，核对矿藏/石油/沃土/渔场剩余百分比与枯竭速度。 |
| `leisure_venue_capacity_visitors` | 社会 | 锁定 MCP 响应未暴露场所容量、当前访客及占用率。1.7.0f1 免费版在休闲场所面板显示当前访客与容量 | audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 人工核对场所面板的当前访客与容量，绑定同一场所与同一时点。 |
| `transit_daily_riders_capacity` | 交通 | transit lines 注释明确不保存逐线日客流；无 trips_per_day/daily_riders/daily_capacity | audit_multimodal_transit,audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 线路面板用于核对当前在车人数和负载。逐线日客流与日运力须另有同周期证据。 |
| `freight_flow_paths` | 交通 | vehicles 只给计数/queueHeads/deadlocks；无逐车物流 OD 与货运路径折线 | audit_multimodal_transit,audit_road_hierarchy | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内货运线路/车辆信息视图，核对货运路径与穿行片区；vehicles 只给车型/停驶/死锁统计。 |
| `service_actual_coverage_capacity` | 社会 | 无游戏实际服务覆盖/接纳能力/学位或床位占用字段；只能按建筑坐标推算几何覆盖 | check_service_coverage | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『教育/医疗/消防/治安/公园』服务覆盖视图与实际接纳能力；几何覆盖只能间接推算。 |
| `maintenance_cost_exact` | 经济 | budget 只给收入/支出分类字典；无道路/公园/服务维护费单列口径保证 | audit_city_systems,city_growth_check | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内『预算/服务预算』面板的费用分项，确认维护费口径；budget 只给收入/支出分类。 |
| `infrastructure_skeleton_flags` | 路网 | 无高压环网、变电站数量、地下/高架主干、P+R 等布尔骨架字段 | city_growth_check | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内电网/道路/轨交信息视图，确认高压环网、变电站数量、地下/高架主干、P+R 与铁路骨架。 |
| `building_occupancy_households` | 用地 | buildings 列表只给 entity/prefab/isSubBuilding/position；逐实体 cs2_inspect 可给 renterCount/renters[{prefab,citizens,employees}]/employees（部分租户摘要），但入住容量、入住率、总户数/岗位总数仍盲 | check_service_coverage,audit_city_systems | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内单体建筑信息面板，确认入住率、入住容量与实际产出；buildings 只给实体、prefab 与坐标，inspect 只给部分租户/员工计数。 |
| `highway_opening_exact_attributes` | 路网 | road_graph 无 ramp/opening 布尔属性；只能从 prefab/拓扑间接推断开口 | audit_road_hierarchy,audit_multimodal_transit | `UNOBSERVABLE_MANUAL_CHECK` — 请人工查看游戏内道路交叉口面板，核对快速路/主干路开口与匝道属性；源码仅可据 prefab 与拓扑间接推断。 |

### 2.4 候选桥 `/city/facts` 可解除的盲区（待实机）

隔离候选桥（见 [接入备忘](mcp-setup.md)）新增只读 `GET /city/facts?sections=&lists=&limit=` 和 MCP 工具 `cs2_city_facts`，返回游戏信息面板自己的数字。锁定的生产工具注册和上面的 81 项统计不变。盲区同时满足三个条件才输出 `status: "BRIDGE_OBSERVED"`：快照含对应分区；分区已由市长按当前「游戏版本 + 桥版本」对过表；读数能回答该指标，且有体检规则判断数字好坏。映射、待答问题和判断规则以 `scripts/city_facts.py` 的 `METRIC_EVIDENCE`、`_OPEN_QUESTIONS`、`findings()` 为准，新增映射必须同时有规则，由 `scripts/tests/test_city_facts.py` 校验。

| 指标 ID | 所需分区 |
|---|---|
| `game_economy_mode_unlock_all` | settings |
| `downwind_weather_temperature` | climate |
| `winter_peak_solar_split` | electricity、climate |
| `water_intake_sewage_flow` | water |
| `garbage_processing_backlog` | garbage |
| `education_capacity_enrollment` | education |
| `births_deaths_counts` | population |
| `company_rent_profit_complaints` | companies、housing |
| `import_dependence_exact_share` | trade |
| `wellbeing_factor_breakdown` | happiness |
| `nonrenewable_remaining_depletion` | naturalResources |
| `leisure_venue_capacity_visitors` | leisure |
| `service_actual_coverage_capacity` | serviceCoverage、healthcare、education |
| `building_occupancy_households` | housing、workplaces |
| `pollution_source_inventory` | pollutionSources |
| `highway_opening_exact_attributes` | roadTypes |

- `/city/road-graph?curves=true` 另返回每条路段的两个贝塞尔控制点。全部路段有效时道路几何为 `OBSERVED`，按真实曲线计算噪声距离和开口。
- 仍需人工核对的 8 项：`aquifer_fertile_fishing_zones`（读数只有总量，没有保护区位置）、`traffic_v_c_queue_lanes_speed`、`zoning_landuse_polygons`、`substation_loads_hv_ring_40mw`、`transit_daily_riders_capacity`、`freight_flow_paths`、`maintenance_cost_exact`、`infrastructure_skeleton_flags`。其中车道数、限速、排队、变压器负载已可读取，缺的是通行能力 v/c 与高压环网，引擎没有这两个概念。`maintenance_cost_exact` 缺的是口径保证。
- 读数齐全也可能留给人工：冬季外购或储能撑不撑得住、地表取水口是否在排污口上游、有路段还没生成车道数据。
- 覆盖完整且确认没有对象可查时（零居民、零分区、没有供排水设施等），对应盲区输出 `NOT_APPLICABLE`；字段缺失、为空或只有局部覆盖时不适用。
- `import_dependence_exact_share` 的读数与外部连接面板同一算法，是需求减产量的推导值，不是逐笔进口统计，体检标 `DERIVED_BY_GAME_FORMULA`。
- 没有面板可比的输入（冬季用电倍率等）在登记文件的 `no_panel` 和体检的 `derived_inputs` 单列。

### 2.5 候选桥的规划与施工能力（待实机）

隔离候选 `0.9.0-searoc.5` 在 §2.4 之上增加下列能力，锁定的生产工具注册不变，`cs2_build_network`、`cs2_city_facts`、`cs2_outside_connections`、`cs2_list_saves`、`cs2_terraform` 不进常驻客户端名单，Claude 钩子拒绝它们是预期行为。

| 能力 | 入口 | 口径与限制 |
|---|---|---|
| 外部连接清单 | `GET /city/outside-connections`、`cs2_outside_connections` | 公路、铁路、航空、航运、电力、供水；`.2` 及更早版本路网图的 `outsideConnection` 恒为 false，不能证明没有外部连接 |
| 局部精细地形 | `/city/terrain` 的 `x0,z0,x1,z1` | 正方形、边长 ≥64 m、不出 ±7168 m；2048 m 窗口配 256 格即 8 m |
| 路口车流 | `/city/traffic?junctions=true` | 显示指数是游戏着色公式，不是 v/c；没有车时为 100，要同时看交通量 |
| 设施能力 | `cs2_prefab_info` 的 `service` | 面板最大值，风、光、水和燃料会使实际出力更低；带 `Raw` 的字段只能同类比较 |
| 预制立交 | `cs2_find_prefabs category=interchange`、`cs2_place_building` | `netEnds` 是未旋转的路端坐标，施工接续以回执 `newNetEnds` 为准 |
| 成片路网 | `POST /build/network`、`cs2_build_network` | 一批最多 120 段，全建或全不建；同批的共用端点、T 接和十字由桥先算好；报错、待拆建筑和没接上的端点都指到具体段 |
| 整批划区（`zoneBatch`，下一版桥） | `POST /build/zone/batch`，预演 `POST /build/preview/zone/batch` | 正文 `{"zones":[{op,zone,x0,z0,x1,z1}]}`，一批 1–2000 框，`op` 不重复，多写字段也报错；不提供 MCP 工具。格心在框内、可见、没被挡住的格子才算，已有建筑占用的跳过不改（同网格划区）；不支持退区。两框要把同一格划成不同分区时整批不做，回 409 `ZONE_BATCH_OVERLAP` 和 `ops`（盖住这种格子的框全部列出）；框里有缺资产道路的区块时也整批不做，回 409 `ZONE_BLOCK_ASSET_MISSING` 和 `ops`。`rects` 逐框给出提交、已是该分区、被占用和不可划的格数，顶层 `cellsSubmitted` 同一格只计一次。只提交一遍，游戏随后重排重叠的区块，个别格子可能露出或收起，施工后要逐框读回 `/city/zoning/cells`。最多等 30 秒，超时后还没提交的不再提交，已经提交的要先读回再决定重发。2027-01-01 首个带这项能力的桥（DLL SHA-256 `c66a8db2…`）预演和正式都必回 500、什么都不改，要换修正版才能用；两版能力名和版本号相同，按 DLL 哈希区分 |
| 整批施工（`buildBatchV1`，下一版桥） | `POST /build/batch`，预演 `POST /build/preview/batch`，进度 `GET /build/batch/status?job=&from=0&limit=200`，取消 `POST /build/batch/cancel?job=` | 正文 `{"job","expectFrame","items":[{id,route,params,body,demolish}]}`，一批 1–500 件，路由写正式路由，多写字段、`dryRun`、交通直写、网格、推进模拟和存读档都不收；不提供 MCP 工具。提交后立即返回，桥内按次序逐件做，每件仍走原路由的校验和回执；每件发出前核对暂停、帧号和工具空闲，第一件没成就停，其余为 `not_started`。单件状态 `ok`、`refused`（桥写明什么都没动）、`unknown`（要先读回），30 秒没回音记 `unknown`，迟到的回执在 `lateReply`。同号同正文再交只回现状；没登记的拒绝都带 `accepted:false` 和 `code`（`BATCH_ACTIVE`、`BATCH_JOB_REUSED`、`BATCH_CANCELLED`、`BATCH_NOT_PAUSED`、`BATCH_FRAME_CHANGED`、`BATCH_TOOLS_BUSY`、`BATCH_CITY_NOT_READY`，正文有误是 400 `BATCH_BAD_REQUEST`）。取消没见过的编号会留下记号，迟到的同号提交一律拒绝。批次在做时其他写请求回 409 `BATCH_ACTIVE`。逐件回执只留最近 20 批，编号和结局留到游戏退出：更早的批次查进度回 410 `BATCH_REPORT_DROPPED`（做过、结局在 `state`，逐件结果已清，要先读回城市），取消回 `known:true`，同号同正文再交回原结局，都不会再做；这三处的 `reportKept:false` 也表示回执已清。404 `BATCH_JOB_UNKNOWN` 且 `bootId` 没变才是没收到，`bootId` 变了说明游戏重启过 |
| 整批施工的拆除清单 | `items[].demolish`，`[{index,version}]` | 填预演回执的 `demolition.target` 加 `demolition.collateral`，或直接用 `willDemolish.items` 并上 `result.deleted`。正式施工时实际要拆的有一件不在清单里就不落，回 409 `demolish_changed`。正式批次带 `allowDemolish=true` 必须同时带清单。单件路由不受影响 |
| 地形写入开关（下一版桥） | `<用户数据目录>/ModsData/CS2MCP/settings.json` 的 `terraformEnabled`，或环境变量 `CS2MCP_TERRAFORM_ENABLED=1` 加令牌 | 默认关闭；`/ping.terraformEnabled` 是当前值，改文件不用重启。用文件打开时不要求令牌；文件读不懂时按关闭，原因在 `/ping.settingsProblem`。一次 1–64 个刷点，批次里的地形件服从同一开关，`dry_run` 由桥按批次种类填。没有游戏校验，也没有撤销 |
| 离家空房门槛（`householdMoveOut`，下一版桥） | `GET /city/households/move-out`、`POST /city/households/move-out/set?minFree=`，支持 `dryRun=true` | 市面空房总数大于门槛、市面上有标了租金的空房时，游戏才放带离家标记的在职成年人离家单过（收入还要够租金）。范围 1–1000000，游戏默认 10；值存进上面的设置文件，对这个用户的所有存档有效，每次载入都照用，没设过就不碰游戏。只在离家系统更新的那一刻换值、随即换回：找房系统也读同一个字段，没有住处、5000 帧内找过房、眼下没在寻路的家庭，在空房总数小于它时会直接迁走，一直调高会把这些家庭赶走。`waitingToMoveOut` 是带标记还没走的人数，调高期间会累积，其中没工作或收入不够最低租金的不会因调低门槛而走。每 2048 帧查一次、每次轮到十六分之一的人，只要空房多于门槛，这一组里够条件的全部放走，不按空房数限量；空房自己涨过门槛、调低门槛、停用或换成没有这项能力的桥、删掉设置文件，都会这样集中放人。楼陆续落成期间建议设 1000000（等于暂停离家），要放人时门槛不低于 3000 和 `waitingToMoveOut` 的八分之一中较大的。设置文件运行中被改坏时沿用上一次读到的门槛，启动后第一次就读不懂则门槛没生效，两种都写在 `settingsProblem`。守卫只准 `scripts/household_release.py` 写这一项：它每批只放一轮，门槛取一组人数加余量，放完调回 1000000，不用上面的八分之一。刚搬出来的家庭找房找不到仍会离开，这一条不看门槛 |
| 小品与铺面整批放置（`decorBatchV1`，下一版桥） | `POST /build/decor/batch`、`/build/decor/remove`，预演 `/build/preview/decor/batch`、`/build/preview/decor/remove`，读回 `GET /city/decor?x0=&z0=&x1=&z1=` | 放置 1–500 件静物与铺面，撤除按实体编号、资产名和位置逐件核对，只撤无归属、非地图自带的独立件；静物一律贴地。读回框每边 ≤1600 m，每类上限 5000，超出如实标 `truncated`。不提供 MCP 工具，守卫只放行 `scripts/decor.py` 按正文绑定的请求。未实机验证 |
| 桥直接驱动 Placemaker（`placemakerV1`，下一版桥） | `GET /placemaker/status`、`/placemaker/recipes`、`/placemaker/groups`；`POST /build/preview/placemaker`、`/build/placemaker/confirm`、`/build/placemaker/cancel`、`/build/placemaker/remove` | 需已装 Placemaker 且成员齐。多边形加类型、风格让它自己设计，先预览后确认，可整组撤除；分区类、道路、放建筑、停车和商业类不开放，整地、挖水和水源一律拒绝。撤除不补回清掉的树和小品，边界内地面涂料刷回默认。Python 端是 `scripts/decor.py pm-*`，守卫只放行它按正文绑定的请求，不提供 MCP 工具。未实机验证 |
| 真预演 | `/build/preview/*` 共 15 个操作，工具传 `dryRun=true` | 由游戏生成预览并校验后丢弃，须暂停；划区没有游戏校验，拆除几乎没有；缺口见回执 `coverage.notChecked`。线路预演只证明各站之间走得通；重画、改名、删除分区和分区政策没有真预演 |
| 面板读数 | `GET /city/panels`，快照可选块 `panel_readings` | 游戏信息面板自己的数字，只用来和 `/city/facts` 对账，体检和盲区解除都不读它；不提供 MCP 工具 |
| 现有轨道 | 快照可选块 `rail_graph` | 名字含 Track 的现有路网，只给总规几何检查用；改了名的模组轨道会漏掉 |
| 拒绝静默拆楼 | 建造类端点 | 会拆掉现有对象时返回 409 `would_demolish`，设施和地标须市长批准后才可带 `allowDemolish=true`；自长建筑由执行器先拆再建，不用批 |
| 自带道路标记 | 路网图 `roads[].native` | 地图自带且之后没被升级、替换或反向 |
| 存档清单 | `GET /game/saves`、`cs2_list_saves` | 本地与云端存档的名字、时间、城市血统号和城市选项；`lastModified` 是文件时间 |
| 存读档状态 | `/state.session`、`/ping.loadGeneration` | `loadGeneration` 每次加载加一；`lastSave`、`lastLoad` 是桥自己发起的那次；`editsSinceCheckpoint` 只数桥受理的写操作，看不到玩家手工改动 |
| 读档 | `POST /game/load`，仅经 `scripts/rollback_slots.py` | 只读五个基准槽和 `pre_restore_hold`，必须带期望的存档时间与血统号，城市已打开时另带帧数和写操作数，不符返回 409。不提供 MCP 工具，`/game/new` 被守卫拒绝 |

`0.9.0-searoc.6`（未装机，未实机）再加下列字段，旧字段含义不变：

| 能力 | 入口 | 口径与限制 |
|---|---|---|
| 缺资产提示与容错 | `/state` 与 `/city/facts` 的 `missingAssets`；各清单和分区的 `unknownPrefabCount` | 认不出的对象标“未知预制件”，其余照常返回；分区计数是尽力统计，0 不代表没有漏计，总量以 `missingAssets` 为准 |
| 拆除清单分类 | 预演的 `demolition` | `target` 是要拆的目标，`collateral` 是连带拆除，`rebuiltRoads` 是切开后重建的道路；`truncated` 为真时清单不全。下一版桥把与拆除有关的清单（`willDemolish.items`、`collateral`、`rebuiltRoads`、`result.deleted`、成片预演各段的 `willDemolish`）上限从 20 放宽到 200，错误、警告、`created` 仍为 20 |
| 队首行驶方向（下一版桥） | `cs2_vehicles` 的 `queueHeads[].fromNode/toNode/heading` | 队首在路段上时按其车道行进方向给出起止节点和车头朝向（度，北 0 顺时针）；读不到、不在路段上，或同一路段的队首方向相反时为 null |
| 接路替换 | `/build/road/connect` 的 `existingBetweenEnds`（预演）、`replaced`（回执） | 两个路口间已有路时会被新路换掉，这里列出旧段；网格施工在 `cs2_grid_status` 给计数 |
| 忽略错误标记 | 施工回执的 `errorsIgnored`、`ignoredErrors`，预演的 `ignoreErrorsEnabled` | 只标明游戏开着“忽略错误”，不改变放行结果 |
| 立交端头与站牌 | `cs2_prefab_info` 的 `netEnds`（道路、朝向、相对高程）、`transitStop` | 端头坐标仍是未旋转的 |

`0.9.0-searoc.7` 和 `0.9.0-searoc.8`（未装机，未实机；换装步骤见 [接入备忘 §10](mcp-setup.md)）。`/ping.capabilities` 从 `.7` 起才有。下列新工具不进常驻客户端名单，也不进角色名单；脚本经守卫直接读写。`.7` 仍是 88 个工具，`.8` 是 113 个。

| 能力（能力名） | 入口 | 口径与限制 |
|---|---|---|
| 路口禁转、斑马线及预演、读回（`junction*`，`.7`） | `/build/junction` 的 `bans`、`crosswalks`、`dryRun`；`/city/road-graph` 路口的 `control`、`approaches` | 总规的 `junctions[].approaches` 用它 |
| 开采区和仓储场地预演（`specializedAreaPreview`、`workAreas`） | `/build/preview/specialized-area`、`/buildings/work-areas` | 填埋区等可编辑场地可重画 |
| 扩建件、重建（`buildingUpgrades`、`buildingRebuild`） | `/buildings/upgrades`、`/build/building-upgrade(/remove)`、`/build/rebuild` | 总规的 `building_upgrades[]` 用它加装（未实机）；拆加建件和重建没有总规字段 |
| 停用、停车费、历史锁定、服务分区（`buildingPolicies`、`buildingHistorical`、`serviceDistricts`） | `/buildings/policies`、`/buildings/service-districts` 及各自 `/set`、`/buildings/historical/set` | 总规没有对应字段 |
| 收费、分项税率、发展树（`feeSliderLimits`、`taxDetail`、`devTree`） | `/city/fees`、`/city/taxes/detail`、`/city/dev-tree` | `sliderRange` 改为滑块上下限，可能为 `null`；发展树节点买了不能退。`/city/taxes/set` 仍是越界静默夹取 |
| 客运船线和渡轮、工作路线（`transitShipFerry`、`workRoutes`） | `/transit/lines/create` 认 `ship`、`ferry`；`/transit/work-routes` | 总规的客运 ship、ferry 线用它；工作路线没有总规字段 |
| 道路升级增量写与读回（`roadUpgradeEdit`） | `/build/upgrade`、`/city/road-upgrades` | 多了 `busLane`、`bikeLane`、`forbidBicycles`、`zonesOff`；路型掩码外的升级回执带 `effective=false`，执行器停在 `UPGRADE_NOT_EFFECTIVE`，不记为建成 |
| 读数（`companies`、`roadCondition`、`serviceVehicles`、`taxDetail`） | 快照可选块 `bridge_readings` | 只汇总不落明细；体检只出提醒级，不改开工门禁；读不到写没查。门槛为初值，待市长确认 |
| 按需读数（`trafficRoutes`、`telecom`、`waterSamples`、`buildingNetPorts`） | `/city/traffic-routes`、`/city/telecom`、`/city/water-samples`、`/buildings/net-ports` | 按对象或坐标查询，快照不采 |

缺原料图标（`noInputs`）看的是公司累计运输单价大于 5，不是库存为空；要分开看 `lacking` 和 `tooExpensive`。加工类公司的近期实际产量游戏不保存，`potentialPerDay` 只是公式值。

### 2.6 后版道路取证历史

.9/.10 的逐段三网和换型影响回执为历史候选；当前 .8 取证按[点名治堵](local-traffic-fix.md)。原字段说明见 Git 的 `ab740e5:docs/capability-truth-matrix.md`。

## 3. 盲区输出契约与字段对齐规则

1. 所有 `[当前盲区/人工盯面板]` 项必须在体检输出的 `observability[]` 中给出：`{"metric":..., "classification":"blind", "status":"UNOBSERVABLE_MANUAL_CHECK", "manual_check_hint":"..."}`；`run_audit.py` 将其聚合进 `audit_summary.json.observability`。
2. 汇总 JSON 中对应盲区的统计字段在源码对齐输入下输出 `null` 或 `UNOBSERVABLE_MANUAL_CHECK`，不得以 `0`/`none` 伪装为正常绿灯；`detect_game_mode.py` 在 `/state` 缺模式字段时返回 `needs_user_confirmation=true` + `UNOBSERVABLE_MANUAL_CHECK`。
3. 源码对齐快照顶层键与工具对应：`state`=cs2_game_state、`city_overview`=cs2_city_overview、`services`=cs2_city_services、`roads`=cs2_list_roads、`buildings`=cs2_list_buildings、`terrain`=cs2_terrain、`gridmaps`=多次 cs2_gridmap 按 layer 聚合、`road_graph`=cs2_road_graph、`transit_stops`=cs2_list_transit_stops、`transit_lines`=cs2_list_transit_lines、`production`=cs2_production、`resources`=cs2_resources 等；离线夹具见 `scripts/tests/fixtures/source_aligned_sample.json`。
4. 旧版精简夹具（`schema_version: 1`）保留兼容校验与执行，但**不得获得 source-aligned 全城覆盖背书**：`validate_snapshot_schema.py` 对 legacy 返回 `coverage_complete=false`、`coverage_status="LEGACY_UNVERIFIED"`、`coverage_scope="legacy"`（`ok` 仅表示 legacy schema 可执行），供 `run_audit`/驾驶舱标识无全城覆盖；legacy 人工补充字段（如 `education`、`demographics`、`pollution`、`service_budgets` 字典等）在 validate/normalize 中统一标注 `manual_supplied_unverified` 与 `provenance=manual_supplied/status=UNVERIFIED`，不删除旧夹具能力，但不得与源码对齐盲区同时呈现确定 0% 绿灯。`service_budgets.services` 在 source-aligned 下必须严格为 vendor 数组（元素含 `name/budgetPercent/efficiencyPercent/estimatedUpkeep/buildings`），字典形态直接报错拒绝；legacy 字典仅作为展示兼容并标 UNVERIFIED，不得当作源码直读。`validate_snapshot_schema.py` 对 `schema_version >= 2`/源码对齐快照按真实字段与数组长度（terrain `resolution²`、gridmap `textureSize²`）严格校验；源码对齐顶层只允许 `SOURCE_TOP_KEYS` + 元数据白名单（`schema_version/source/captured_at/save_id/run_id/synthetic/bridge_status/coverage*/revision` 等）；未知补充字段（如 `education`）以 `UNKNOWN_TOP_LEVEL_FIELD` 拒绝且不进入 normalize 视图。
5. 覆盖完整性契约（source-aligned）：**`full` 必需业务块集合**固定为 `source_contract.FULL_REQUIRED_BLOCKS`（19 块）：`state, city_overview, budget, demand, services, labor, roads, buildings, terrain, gridmaps, zoning, notifications, traffic, vehicles, road_graph, transit_stops, transit_lines, production, resources`。任何声明 `coverage.scope=full`（或调用方 `validate(..., scope="full")`）的快照必须同时包含全部必需块，不再只校验“存在的块”；**缺失任一块硬阻断**，输出 `COVERAGE_INCOMPLETE`（附 `MISSING_REQUIRED_BLOCK`、`missing_blocks`、`required_blocks`、`coverage.missing_blocks`，`schema_ok=false`、`ok=false`、`coverage_complete=false`），`coverage.complete=true` 自报元数据不能放行。每个存在的限流列表块必须同时暴露计数元数据（`totalMatches`/`returned`，`notifications` 使用 vendor 字段 `total`/`returned`）且与数组长度一致，`road_graph` 必须暴露 `roadsMatched` 且等于 `len(roads)`，并在同一采集窗口用无范围筛选的 `traffic.area:null`、`traffic.roadsInArea` 核对公路段总数，图内公路实体不得重复；`production.count` 必须为整数且等于 `len(production.resources)`；缺任一字段/计数字段、非整数、截断或不一致一律输出 `COVERAGE_INCOMPLETE` 错误并阻断 `ok`（不再因缺字段跳过）。即使计数自洽（例如 `totalMatches=returned=1`）也不能自动证明全城完整：快照必须附带显式覆盖元数据 `coverage={scope:"full"|"area"|"sample", complete:true|false}`（或兼容顶层 `coverage_scope`/`coverage_complete`；冲突/缺失/非法值拒绝），但**coverage 元数据只是范围声明，不是完整性证明**（`metadata_is_scope_declaration_only=true`、`metadata_proves_completeness=false`）。只有 `scope="full"` 且 `complete=true` 且全部必需业务块存在并通过各自字段/计数契约，才给出 `coverage_complete=true`、`status="OK"`、`coverage_status="OK"`；`area`/`sample` 仅用于诊断，返回 `coverage_scope=area|sample`、`coverage_complete=false`、`coverage_status="COVERAGE_INCOMPLETE"`、`diagnostic_only=true`，`ok=false`，`run_audit.build_allowed` 不得继承全城 ok。`validate` 同时返回 `status/coverage_scope/coverage_complete/coverage_status/coverage/full_city_coverage/diagnostic_only/required_blocks/missing_blocks`，并支持可选 `scope=`/`coverage_scope=` 参数声明调用方所需覆盖范围（如 `run_audit` 传 `scope="full"`；不会替代数据内显式 coverage 元数据）。
6. 地图回执与 revision：正式地图要求输入快照本身具有完整 `save_id/run_id/synthetic/revision`，顶层与嵌套身份及 CLI 一旦冲突即阻断。输入来源缺证但其余出图条件满足时可生成 `UNVERIFIED_REFERENCE_ONLY` 参考图，回执不得作为当前图进入驾驶舱。驾驶舱只接受身份一致的快照图，旧 Carto 外部来源须从当前快照重出。
7. 源码对齐快照中的派生字段（flowPercent→拥堵代理、production/consumption→备用率、buildings prefab→受体/设施、gridmap→污染热点、road_graph→拓扑/割边割点/开口）在输出中均不冒充源码直读；其余盲区见上表。源码对齐道路端点 start/end 的 `x/y/z` 是真实暴露字段（`start.y/end.y` 可用于相对地形抬升推算，`z_layer_from_road_y` 为间接推算并标 datum/UNKNOWN），但接口仅给端点（Bezier a/d）而无曲线控制点；没有控制点时，所有道路/噪声源/开口等派生物统一标 `geometry_fidelity=ENDPOINTS_ONLY`（支持控制点的版本应核实际返回），不得把端点弦线冒充真实曲线或据此给曲线几何绿灯；拓扑与路段长度仍可用。

## 4. 生成校验

- 工具数量校验：READ_ONLY_TOOLS=45，WRITE_TOOLS=38，与 vendor 源码注册表一致（可由单元测试复核）。
- 指标数量校验：total=81，source_direct=36，derived=21，blind=24（不因覆盖契约/revision 说明扩编）。
- 覆盖与地图回执契约校验：source-aligned 必须 `coverage.scope=full + complete=true` **且 19 个 `FULL_REQUIRED_BLOCKS` 全部存在**才可得 `coverage_status=OK`（coverage 元数据仅为范围声明，缺块硬阻断 `COVERAGE_INCOMPLETE`/`MISSING_REQUIRED_BLOCK`）；缺计数元数据/截断/缺必需块/area 样本/字典 service_budgets 均 fail-closed；legacy 返回 `LEGACY_UNVERIFIED`；地图回执顶层与嵌套 `identity` 均含 `revision` 并检查冲突，demo 必须 `save_id+run_id+synthetic=true`。
