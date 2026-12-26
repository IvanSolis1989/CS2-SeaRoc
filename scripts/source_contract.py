#!/usr/bin/env python3
"""source_contract.py — vendor/cities-skylines-2-mcp 本地源码契约（离线真值表/只读工具集/盲区口径）。

本模块是 `docs/capability-truth-matrix.md` 与全体体检脚本、sync_agents.py 的单一代码真源：
- READ_ONLY_TOOLS / WRITE_TOOLS 来自 vendor 源码 `mcp-server/src/index.ts` 与 C# `IsMutatingPath`；
- METRICS 为每个规划院监控指标标注 `source_direct` / `derived` / `blind`；
- 所有 `blind` 项统一输出 `status: UNOBSERVABLE_MANUAL_CHECK`，并附游戏内面板提示；
- `normalize_snapshot()` 将源码对齐快照转换为体检脚本兼容视图（不伪造盲区数据）。
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

import city_facts

UNOBSERVABLE = "UNOBSERVABLE_MANUAL_CHECK"

READ_ONLY_TOOLS = [
    "cs2_ping", "cs2_game_state", "cs2_city_overview", "cs2_demand", "cs2_screenshot",
    "cs2_budget", "cs2_city_services", "cs2_labor", "cs2_statistics", "cs2_get_taxes",
    "cs2_policies", "cs2_service_budgets", "cs2_find_prefabs", "cs2_list_buildings",
    "cs2_list_zones", "cs2_list_roads", "cs2_get_camera", "cs2_terrain", "cs2_gridmap",
    "cs2_zoning", "cs2_notifications", "cs2_inspect", "cs2_get_loan", "cs2_get_fees",
    "cs2_list_objects", "cs2_tiles_info", "cs2_list_districts", "cs2_district_policies",
    "cs2_list_transit_stops", "cs2_production", "cs2_resources", "cs2_list_transit_lines",
    "cs2_list_map_tiles", "cs2_traffic", "cs2_vehicles", "cs2_road_graph", "cs2_prefab_info",
    "cs2_buildings_near", "cs2_line_policies", "cs2_line_vehicles", "cs2_popups",
    "cs2_wait_simulation", "cs2_grid_status", "cs2_district_detail", "cs2_tool_status",
]

WRITE_TOOLS = [
    "cs2_set_simulation", "cs2_set_tax", "cs2_resource_tax", "cs2_set_policy",
    "cs2_set_service_budget", "cs2_place_building", "cs2_build_road", "cs2_zone_area",
    "cs2_upgrade_road", "cs2_demolish", "cs2_set_camera", "cs2_save_game",
    "cs2_set_loan", "cs2_set_fee",
    "cs2_create_district", "cs2_set_district_policy", "cs2_place_transit_stop",
    "cs2_create_transit_line", "cs2_create_route", "cs2_specialized_area",
    "cs2_delete_transit_line", "cs2_buy_map_tiles", "cs2_connect_road",
    "cs2_place_roadside", "cs2_place_shoreline", "cs2_replace_road", "cs2_replace_net",
    "cs2_set_line_policy", "cs2_set_junction_control", "cs2_set_line_vehicles",
    "cs2_dismiss_popups", "cs2_set_popups", "cs2_run_simulation", "cs2_build_grid",
    "cs2_cancel_grid", "cs2_reshape_district", "cs2_rename_district", "cs2_delete_district",
]

CAMERA_VIEW_TOOLS = {"cs2_get_camera", "cs2_set_camera", "cs2_screenshot"}

# panel hints (中文，直接给市长/主控的人工查看提示)
_H_MODE = "请人工查看游戏内『选项/难度』或资金栏是否显示无限金钱（∞）与全解锁状态，并以 --confirm 写入画像。"
_H_TRAFFIC = (
    "游戏里没有通行能力和 v/c，禁止用 flowPercent、volume 或瓶颈标记代算。"
    "路口是否通畅，用 junction_review.py 取样并生成核对单，由市长对照游戏内交通信息视图逐项核实。"
    "排队长度、车道数与限速用游戏内道路信息面板现场确认。"
)
_H_ZONE = "请人工查看游戏内『分区/区划地图』与『区域面板』确认用地多边形与建筑实际占用；MCP 只给格子统计。"
_H_POLLUTION = "请人工查看游戏内污染/空气/噪声信息视图，确认污染源类型、位置与缓冲区；MCP gridmap 只给污染数值栅格。"
_H_WIND = "请人工查看游戏内『天气/空气污染信息视图』的主导风向箭头与温度/季节。"
_H_POWER = "请人工查看游戏内『电力信息视图』与发电站面板，核对冬季峰值、光伏/非光伏构成、变电站负载与高压环网。"
_H_WATER = "请人工查看游戏内『水务/污水信息视图』，核对取水口与排污口上下游方向及管网流向。"
_H_GARBAGE = "请人工查看游戏内『垃圾信息视图』与垃圾处理设施面板，核对处理能力、积压量与溢流。"
_H_EDU = "请人工查看游戏内『教育信息视图』与学校面板，核对各学段容量、在校人数与饱和度。"
_H_DEMO = "请人工查看游戏内『人口/人口统计』面板，核对出生/死亡人数与年龄结构；labor 只读接口仅给年龄结构。"
_H_ECON = "请人工查看游戏内『经济/企业』面板，核对租金负担、利润率、高租金投诉与进口依赖度。"
_H_WELFARE = "请人工查看游戏内『幸福度/城市服务』面板，核对健康与福祉分项因子；overview 只给平均幸福/健康总值。"
_H_RESOURCE = "请人工查看游戏内『自然资源』面板，核对矿藏/石油/沃土/渔场剩余百分比与枯竭速度。"
_H_LEISURE = "请人工查看游戏内『公园/休闲/旅游』面板，核对场所容量与游客/使用率。"
_H_TRANSIT = "请在游戏内『交通概览/线路』面板复核当下在车人数与载荷率；逐线日客流和日运力须有独立的同周期记录，缺证保持盲区。"
_H_SERVICE = "请人工查看游戏内『教育/医疗/消防/治安/公园』服务覆盖视图与实际接纳能力；几何覆盖只能间接推算。"
_H_MAINT = "请人工查看游戏内『预算/服务预算』面板的费用分项，确认维护费口径；budget 只给收入/支出分类。"
_H_INFRA = "请人工查看游戏内电网/道路/轨交信息视图，确认高压环网、变电站数量、地下/高架主干、P+R 与铁路骨架。"
_H_BUILDING = "请人工查看游戏内单体建筑信息面板，确认入住率、家庭/岗位数与实际产出；buildings 只给实体、prefab 与坐标。"
_H_FREIGHT = "请人工查看游戏内货运线路/车辆信息视图，核对货运路径与穿行片区；vehicles 只给车型/停驶/死锁统计。"
_H_OPENING = "请人工查看游戏内道路交叉口面板，核对快速路/主干路开口与匝道属性；源码仅可据 prefab 与拓扑间接推断。"

# 每个指标: id, domain, classification, source, scripts, panel_hint
# classification: source_direct | derived | blind
METRICS: list[dict[str, Any]] = [
    # ---------------- source_direct ----------------
    {"id": "simulation_state", "domain": "基础", "classification": "source_direct",
     "source": "cs2_game_state: state.gameMode/isLoading/cityLoaded/cityName/simulation{paused,selectedSpeed,effectiveSpeed,frameIndex,gameDateTime,forcedPause}", "scripts": "run_audit,snapshot"},
    {"id": "city_overview_core", "domain": "基础", "classification": "source_direct",
     "source": "cs2_city_overview: cityName/population/populationWithMoveIn/money/xp/gameYear/gameDateTime/averageHappiness/averageHealth", "scripts": "detect_game_mode,city_growth_check,audit_city_systems"},
    {"id": "budget_totals", "domain": "经济", "classification": "source_direct",
     "source": "cs2_budget: totalIncome/totalExpenses/totalTaxIncome/balance/moneyDelta/income{}/expenses{}", "scripts": "city_growth_check,audit_city_systems"},
    {"id": "city_demand_rci", "domain": "用地", "classification": "source_direct",
     "source": "cs2_demand: residential{householdDemand,buildingDemand{lowDensity,mediumDensity,highDensity},factors{lowDensity,mediumDensity,highDensity}}/commercial/industrial/office/storage", "scripts": "city_growth_check,run_audit"},
    {"id": "electricity_flow", "domain": "市政", "classification": "source_direct",
     "source": "cs2_city_services: electricity{production,consumption,fulfilledConsumption,batteryCharge,batteryCapacity,import,export}", "scripts": "audit_city_systems,city_growth_check"},
    {"id": "water_sewage_balance", "domain": "市政", "classification": "source_direct",
     "source": "cs2_city_services: water{freshCapacity,freshConsumption,sewageCapacity,sewageConsumption,freshImport,freshExport,sewageExport}", "scripts": "audit_city_systems,city_growth_check"},
    {"id": "garbage_accumulation_rate", "domain": "市政", "classification": "source_direct",
     "source": "cs2_city_services: garbage.accumulationRate", "scripts": "audit_city_systems"},
    {"id": "labor_market", "domain": "社会", "classification": "source_direct",
     "source": "cs2_labor: employed/unemploymentRate/homelessCitizens/homelessnessRate/jobs{total,free,totalByEducation,freeByEducation}/ageStructure{children,teens,adults,seniors,totalCitizens}", "scripts": "city_growth_check,audit_city_systems"},
    {"id": "tax_rates", "domain": "经济", "classification": "source_direct",
     "source": "cs2_get_taxes: allowedRange{min,max}/stalenessWarning/taxRates{<area>:{rate,effectiveRateSpan}}", "scripts": "run_audit"},
    {"id": "policies_state", "domain": "政策", "classification": "source_direct",
     "source": "cs2_policies: stalenessWarning/policies[{name,title,active,adjustment,hasSlider,locked}]", "scripts": "run_audit"},
    {"id": "service_budgets_state", "domain": "经济", "classification": "source_direct",
     "source": "cs2_service_budgets: services[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}] (vendor array; source-aligned rejects dict form, legacy dict is display-only UNVERIFIED)", "scripts": "run_audit"},
    {"id": "statistics_series", "domain": "时序", "classification": "source_direct",
     "source": "cs2_statistics(type=...): type/parameter/current/samplesReturned/totalSamples/frames[]/values[]", "scripts": "forecast_trends,run_audit"},
    {"id": "roads_inventory", "domain": "路网", "classification": "source_direct",
     "source": "cs2_list_roads: totalMatches/returned/roads[{entity,prefab,start{x,z},end{x,z},length}]", "scripts": "audit_road_hierarchy,render_planning_map,audit_city_systems"},
    {"id": "buildings_inventory", "domain": "用地", "classification": "source_direct",
     "source": "cs2_list_buildings: totalMatches/returned/buildings[{entity,prefab,isSubBuilding,position{x,y,z}}]", "scripts": "check_service_coverage,render_planning_map"},
    {"id": "terrain_and_water", "domain": "生态", "classification": "source_direct",
     "source": "cs2_terrain: resolution/worldMin/worldMax/cellSize/heights[]/waterDepths[] (row-major numeric arrays)", "scripts": "find_buildable_zone,render_planning_map"},
    {"id": "gridmap_layers", "domain": "生态", "classification": "source_direct",
     "source": "cs2_gridmap(layer=landValue|groundPollution|airPollution|noisePollution|groundWater|groundWaterPollution): layer/textureSize/worldMin/worldMax/cellSize/unit/values[]", "scripts": "find_buildable_zone,audit_city_systems"},
    {"id": "zoning_cells_snapshot", "domain": "用地", "classification": "source_direct",
     "source": "cs2_zoning: scope/zonableCells/zonedCells/byZone{<zone>:{cells,occupied,empty}}", "scripts": "run_audit,city_growth_check"},
    {"id": "zone_types_catalog", "domain": "用地", "classification": "source_direct",
     "source": "cs2_list_zones: zones[]", "scripts": "run_audit"},
    {"id": "notifications_icons", "domain": "社会", "classification": "source_direct",
     "source": "cs2_notifications: total/returned/countsByType{}/notifications[{type,priority,location,target}]", "scripts": "run_audit"},
    {"id": "traffic_report_flow", "domain": "交通", "classification": "source_direct",
     "source": "cs2_traffic: cityTrafficFlowPercent/cityTrafficVolume/cityRoadsAveraged/roadsInArea/roadsWithTraffic/congestedRoads/bottlenecks{count,lanes,items}/worstRoads", "scripts": "audit_road_hierarchy,run_audit"},
    {"id": "vehicles_census", "domain": "交通", "classification": "source_direct",
     "source": "cs2_vehicles: drivingVehicles/stoppedVehicles/byType/inArea{vehicles,stopped,byType,destinations,stoppedWaitingFor}/queueHeads/deadlocks{count,items}", "scripts": "audit_road_hierarchy,audit_multimodal_transit,run_audit"},
    {"id": "road_graph_topology", "domain": "路网", "classification": "source_direct",
     "source": "cs2_road_graph: area/roadsMatched/roads[{road,prefab,startNode,endNode,start{x,y,z},end{x,y,z},length,partOfBuilding,flowPercent,volume}]/junctions[{node,position,roadsConnected,segmentsConnected,trafficLights,roundabout,outsideConnection}]; endpoints expose real y (curve b/c still blind)", "scripts": "audit_road_hierarchy,audit_multimodal_transit,render_planning_map"},
    {"id": "transit_stops", "domain": "交通", "classification": "source_direct",
     "source": "cs2_list_transit_stops: stops[{entity,type,passenger,cargo,outsideConnection,name,prefab,position,station,road,active,lines}]", "scripts": "audit_multimodal_transit,check_service_coverage,render_planning_map"},
    {"id": "transit_lines", "domain": "交通", "classification": "source_direct",
     "source": "cs2_list_transit_lines: lines[{entity,name,number,type,isCargo,prefab,active,visible,schedule,stops,vehicles,passengersOnBoard,usage,lengthMeters,stopList}]", "scripts": "audit_multimodal_transit,audit_city_systems,render_planning_map"},
    {"id": "districts_inventory", "domain": "用地", "classification": "source_direct",
     "source": "cs2_list_districts/cs2_district_detail: districts[{entity,center,polygonNodes,activePolicies}] / detail{nodes,activePolicies,polygonArea}", "scripts": "run_audit"},
    {"id": "production_resources", "domain": "经济", "classification": "source_direct",
     "source": "cs2_production: count/topDeficits/topSurpluses/resources[{resource,unit,tradable,production,consumption,balance,status,households,companies,breakdown,panelFinalConsumers,importExport,stored,maxProduction}]", "scripts": "audit_city_systems,city_growth_check"},
    {"id": "natural_resource_maps", "domain": "生态", "classification": "source_direct",
     "source": "cs2_resources(resource=...): resource/approach/resolution/worldMin/worldMax/cellSize/unit/totals/clusterThreshold/clusters/values[]", "scripts": "audit_city_systems"},
    {"id": "map_tiles_and_money", "domain": "经济", "classification": "source_direct",
     "source": "cs2_list_map_tiles/cs2_tiles_info: tiles[]/totalTiles/ownedTiles/permitsRemaining/money/availableToPurchase/upkeepEnabled", "scripts": "run_audit"},
    {"id": "camera_state", "domain": "基础", "classification": "source_direct",
     "source": "cs2_get_camera: pivot{xyz}/position{xyz}/angle{xy}/zoom", "scripts": "carto-visual-inspector"},
    {"id": "popups_state", "domain": "基础", "classification": "source_direct",
     "source": "cs2_popups: blockingPopupsEnabled/autoDismissDuringRuns/pendingMilestonePopup/pendingSignaturePopups/forcedPause", "scripts": "run_audit"},
    {"id": "objects_inventory", "domain": "生态", "classification": "source_direct",
     "source": "cs2_list_objects: objects[]", "scripts": "run_audit"},
    {"id": "prefabs_catalog", "domain": "基础", "classification": "source_direct",
     "source": "cs2_find_prefabs/cs2_prefab_info: prefabs[{name,category,...}]/dimensions", "scripts": "run_audit"},
    {"id": "loan_and_fees", "domain": "经济", "classification": "source_direct",
     "source": "cs2_get_loan/cs2_get_fees: loan{...}/fees{...}", "scripts": "run_audit"},
    {"id": "specialized_areas", "domain": "经济", "classification": "source_direct",
     "source": "cs2_specialized_area: existingAreas[]", "scripts": "run_audit"},
    {"id": "tool_status", "domain": "基础", "classification": "source_direct",
     "source": "cs2_grid_status/cs2_tool_status: running/stages/activeTool/watchdog", "scripts": "builder-ops,run_audit"},
    {"id": "statistics_crime_rate", "domain": "社会", "classification": "source_direct",
     "source": "cs2_statistics(type=CrimeRate/...): current + values[] 时间序列", "scripts": "audit_city_systems,run_audit"},
    # ---------------- derived ----------------
    {"id": "slope_from_terrain", "domain": "生态", "classification": "derived",
     "source": "cs2_terrain heights[] + cellSize 差分 → 坡度%", "scripts": "find_buildable_zone"},
    {"id": "water_mask_from_depth", "domain": "生态", "classification": "derived",
     "source": "cs2_terrain waterDepths[] >0.05 → 水域掩膜", "scripts": "find_buildable_zone,render_planning_map"},
    {"id": "road_class_inference", "domain": "路网", "classification": "derived",
     "source": "cs2_list_roads/cs2_road_graph prefab 名称 → expressway/arterial/collector/local", "scripts": "audit_road_hierarchy,render_planning_map"},
    {"id": "road_topology_graph", "domain": "路网", "classification": "derived",
     "source": "cs2_road_graph roads.startNode/endNode + junctions → 图/割边/割点/空间句法/断头路", "scripts": "audit_road_hierarchy"},
    {"id": "highway_opening_spacing", "domain": "路网", "classification": "derived",
     "source": "cs2_road_graph prefab 含 ramp/匝道或快速路-地方路节点 → 开口间距", "scripts": "audit_road_hierarchy,audit_multimodal_transit"},
    {"id": "traffic_flow_proxy", "domain": "交通", "classification": "derived",
     "source": "cs2_traffic flowPercent/worstRoads + cs2_vehicles stopped/queueHeads/deadlocks", "scripts": "audit_road_hierarchy,audit_multimodal_transit"},
    {"id": "power_reserve_ratio", "domain": "市政", "classification": "derived",
     "source": "cs2_city_services electricity production-consumption(+battery/import) / consumption", "scripts": "audit_city_systems,city_growth_check"},
    {"id": "water_sewage_load", "domain": "市政", "classification": "derived",
     "source": "cs2_city_services water.freshConsumption/freshCapacity + sewageConsumption/sewageCapacity", "scripts": "audit_city_systems,city_growth_check"},
    {"id": "bankruptcy_horizon", "domain": "经济", "classification": "derived",
     "source": "cs2_city_overview money + cs2_budget balance(月率) → 可支撑月/周", "scripts": "city_growth_check,audit_city_systems"},
    {"id": "resource_deficit_proxy", "domain": "经济", "classification": "derived",
     "source": "cs2_production resources 中可交易资源的负余额绝对值 / 正消费量 → 缺口代理比例（上限 100%）", "scripts": "audit_city_systems"},
    {"id": "receptor_classification", "domain": "社会", "classification": "derived",
     "source": "cs2_list_buildings prefab 名称关键词 + position → 住宅/学校/医院等受体点", "scripts": "audit_city_systems,check_service_coverage"},
    {"id": "facility_classification", "domain": "社会", "classification": "derived",
     "source": "cs2_list_buildings prefab + cs2_list_transit_stops type/position → 15 分钟设施点", "scripts": "check_service_coverage"},
    {"id": "service_distance_coverage", "domain": "社会", "classification": "derived",
     "source": "上述设施/需求点坐标 + 规则半径 → 几何覆盖率/盲区簇", "scripts": "check_service_coverage"},
    {"id": "transit_feeder_gap", "domain": "交通", "classification": "derived",
     "source": "cs2_list_transit_stops position/type/station + cs2_list_transit_lines type/usage → 接驳缺口/超载", "scripts": "audit_multimodal_transit"},
    {"id": "line_usage_load", "domain": "交通", "classification": "derived",
     "source": "cs2_list_transit_lines usage(在车/容量) + vehicles/passengersOnBoard", "scripts": "audit_multimodal_transit"},
    {"id": "zoning_occupancy_pct", "domain": "用地", "classification": "derived",
     "source": "cs2_zoning byZone{<zone>:{cells,occupied,empty}} → 占用率", "scripts": "run_audit"},
    {"id": "budget_expense_categories", "domain": "经济", "classification": "derived",
     "source": "cs2_budget expenses{} 分类汇总/归并", "scripts": "audit_city_systems,city_growth_check"},
    {"id": "pollution_hotspot_grid", "domain": "生态", "classification": "derived",
     "source": "cs2_gridmap groundPollution/airPollution/noisePollution values[] + cellSize → 热点栅格", "scripts": "find_buildable_zone,audit_city_systems"},
    {"id": "road_noise_distance", "domain": "生态", "classification": "derived",
     "source": "cs2_road_graph prefab 等级 + start/end + cs2_list_buildings 受体坐标 → 声环境退界距离", "scripts": "audit_city_systems"},
    {"id": "z_layer_from_road_y", "domain": "路网", "classification": "derived",
     "source": "cs2_road_graph start.y/end.y - cs2_terrain 高程插值(x,z) → 相对地形抬升米数(datum=relative_to_terrain_m)；仅容差内映射最近 z_layer，超差/缺数据输出 UNKNOWN", "scripts": "audit_road_hierarchy,spatial_registry"},
    {"id": "district_policy_active", "domain": "政策", "classification": "derived",
     "source": "cs2_district_policies/cs2_district_detail activePolicies + cs2_policies", "scripts": "run_audit"},
    # ---------------- blind ----------------
    {"id": "game_economy_mode_unlock_all", "domain": "基础", "classification": "blind",
     "source": "当前 /state 仅返回 gameMode/isLoading/cityLoaded/cityName/simulation；无 unlimited_money/economy_mode/unlock_all 字段", "scripts": "detect_game_mode", "panel_hint": _H_MODE},
    {"id": "traffic_v_c_queue_lanes_speed", "domain": "交通", "classification": "blind",
     "source": "cs2_traffic/cs2_vehicles/cs2_road_graph 无 v/c、排队米数、车道数、限速字段", "scripts": "audit_road_hierarchy,audit_multimodal_transit", "panel_hint": _H_TRAFFIC},
    {"id": "zoning_landuse_polygons", "domain": "用地", "classification": "blind",
     "source": "cs2_zoning 只返回 byZone 格数；无地块/用途多边形 Geometry", "scripts": "audit_road_hierarchy,audit_multimodal_transit", "panel_hint": _H_ZONE},
    {"id": "pollution_source_inventory", "domain": "生态", "classification": "blind",
     "source": "无污染源实体列表/类型/半径字段；仅 gridmap 数值栅格", "scripts": "find_buildable_zone,audit_city_systems", "panel_hint": _H_POLLUTION},
    {"id": "downwind_weather_temperature", "domain": "生态", "classification": "blind",
     "source": "/state 与各接口无风向、温度、季节字段", "scripts": "find_buildable_zone,audit_city_systems", "panel_hint": _H_WIND},
    {"id": "winter_peak_solar_split", "domain": "市政", "classification": "blind",
     "source": "services.electricity 仅有当前 production/consumption/battery/import/export；无冬季峰值/太阳能占比", "scripts": "audit_city_systems", "panel_hint": _H_POWER},
    {"id": "substation_loads_hv_ring_40mw", "domain": "市政", "classification": "blind",
     "source": "无变电站列表、负载、高压环网、低压 40MW 瓶颈暴露字段", "scripts": "audit_city_systems,city_growth_check", "panel_hint": _H_POWER},
    {"id": "water_intake_sewage_flow", "domain": "市政", "classification": "blind",
     "source": "无取水口/排污口实体及管网流向字段", "scripts": "audit_city_systems", "panel_hint": _H_WATER},
    {"id": "garbage_processing_backlog", "domain": "市政", "classification": "blind",
     "source": "services.garbage 仅有 accumulationRate；无处理能力/积压量/溢流", "scripts": "audit_city_systems,city_growth_check", "panel_hint": _H_GARBAGE},
    {"id": "education_capacity_enrollment", "domain": "社会", "classification": "blind",
     "source": "无分学段学校容量/在校生/饱和度字段（仅可查 cs2_statistics 城市级序列）", "scripts": "audit_city_systems", "panel_hint": _H_EDU},
    {"id": "births_deaths_counts", "domain": "社会", "classification": "blind",
     "source": "cs2_labor.ageStructure 只给年龄段人数；无出生/死亡人数计数", "scripts": "audit_city_systems", "panel_hint": _H_DEMO},
    {"id": "company_rent_profit_complaints", "domain": "经济", "classification": "blind",
     "source": "无企业级租金负担、利润率、高租金投诉字段", "scripts": "audit_city_systems,city_growth_check", "panel_hint": _H_ECON},
    {"id": "import_dependence_exact_share", "domain": "经济", "classification": "blind",
     "source": "production.importExport 为仓储贸易净额；无各资源进口占比精确字段（仅能用 balance/consumption 代理）", "scripts": "audit_city_systems,city_growth_check", "panel_hint": _H_ECON},
    {"id": "wellbeing_factor_breakdown", "domain": "社会", "classification": "blind",
     "source": "overview 仅 averageHappiness/averageHealth；无健康/福祉分项因子", "scripts": "audit_city_systems", "panel_hint": _H_WELFARE},
    {"id": "nonrenewable_remaining_depletion", "domain": "生态", "classification": "blind",
     "source": "cs2_resources 给单次栅格值；无剩余百分比与枯竭速率字段", "scripts": "audit_city_systems", "panel_hint": _H_RESOURCE},
    {"id": "aquifer_fertile_fishing_zones", "domain": "生态", "classification": "blind",
     "source": "无含水层/沃土/渔场法定保护区边界字段", "scripts": "audit_city_systems", "panel_hint": _H_RESOURCE},
    {"id": "leisure_venue_capacity_visitors", "domain": "社会", "classification": "blind",
     "source": "无休闲场所容量/游客数/使用率字段", "scripts": "audit_city_systems", "panel_hint": _H_LEISURE},
    {"id": "transit_daily_riders_capacity", "domain": "交通", "classification": "blind",
     "source": "transit lines 注释明确不保存 per-line 日客流；无 trips_per_day/daily_riders/daily_capacity", "scripts": "audit_multimodal_transit,audit_city_systems", "panel_hint": _H_TRANSIT},
    {"id": "freight_flow_paths", "domain": "交通", "classification": "blind",
     "source": "vehicles 只给计数/queueHeads/deadlocks；无逐车物流 OD 与货运路径折线", "scripts": "audit_multimodal_transit,audit_road_hierarchy", "panel_hint": _H_FREIGHT},
    {"id": "service_actual_coverage_capacity", "domain": "社会", "classification": "blind",
     "source": "无游戏实际服务覆盖/接纳能力/学位或床位占用字段；只能按建筑坐标推算几何覆盖", "scripts": "check_service_coverage", "panel_hint": _H_SERVICE},
    {"id": "maintenance_cost_exact", "domain": "经济", "classification": "blind",
     "source": "budget 只给收入/支出分类字典；无道路/公园/服务维护费单列口径保证", "scripts": "audit_city_systems,city_growth_check", "panel_hint": _H_MAINT},
    {"id": "infrastructure_skeleton_flags", "domain": "路网", "classification": "blind",
     "source": "无高压环网、变电站数量、地下/高架主干、P+R 等布尔骨架字段", "scripts": "city_growth_check", "panel_hint": _H_INFRA},
    {"id": "building_occupancy_households", "domain": "用地", "classification": "blind",
     "source": "buildings 列表只给 entity/prefab/isSubBuilding/position；逐实体 cs2_inspect 可给 renterCount/renters[{prefab,citizens,employees}]/employees（部分租户摘要），但入住容量、入住率、总户数/岗位总数仍盲", "scripts": "check_service_coverage,audit_city_systems", "panel_hint": _H_BUILDING},
    {"id": "highway_opening_exact_attributes", "domain": "路网", "classification": "blind",
     "source": "road_graph 无 ramp/opening 布尔属性；只能从 prefab/拓扑间接推断开口", "scripts": "audit_road_hierarchy,audit_multimodal_transit", "panel_hint": _H_OPENING},
]


def metrics_by_id() -> dict[str, dict[str, Any]]:
    return {m["id"]: m for m in METRICS}


def matrix_summary() -> dict[str, int]:
    out = {"total": len(METRICS), "source_direct": 0, "derived": 0, "blind": 0}
    for m in METRICS:
        out[m["classification"]] += 1
    return out


def matrix_rows(classification: str | None = None) -> list[dict[str, Any]]:
    return [dict(m) for m in METRICS if not classification or m["classification"] == classification]


def observability_for(ids: list[str] | None = None) -> list[dict[str, Any]]:
    """Return standardized UNOBSERVABLE_MANUAL_CHECK entries for blind metrics."""
    idx = metrics_by_id()
    chosen = ids if ids is not None else [m["id"] for m in METRICS if m["classification"] == "blind"]
    out = []
    for mid in chosen:
        m = idx.get(mid)
        if not m or m["classification"] != "blind":
            continue
        out.append({
            "metric": mid,
            "domain": m["domain"],
            "classification": "blind",
            "status": UNOBSERVABLE,
            "manual_check_hint": m.get("panel_hint", "请人工查看游戏内对应信息面板。"),
        })
    return out


def observability_for_script(script_name: str) -> list[dict[str, Any]]:
    """All blind metrics referenced by a script, standardized as UNOBSERVABLE_MANUAL_CHECK."""
    ids = [m["id"] for m in METRICS if m["classification"] == "blind" and script_name in m.get("scripts", "")]
    return observability_for(ids)


def all_blind_ids(domain: str | None = None) -> list[str]:
    return [m["id"] for m in METRICS if m["classification"] == "blind" and (domain is None or m["domain"] == domain)]


# ------------------------- applicability -------------------------

def _zero(data: Any, *paths: str) -> bool:
    """每个路径都读到了数值且恰好为 0。没读到不算 0。"""
    for path in paths:
        value = data
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        if not _finite_num(value) or value != 0:
            return False
    return True


def has_no_residents(data: Any) -> bool:
    return _zero(data, "city_overview.population", "city_overview.populationWithMoveIn")


def is_undeveloped(data: Any) -> bool:
    """零居民且没有划分区：用水用电只来自市政设施自身，没有人受影响。"""
    return has_no_residents(data) and _zero(data, "zoning.zonedCells")


def not_applicable_metrics(data: Any) -> dict[str, str]:
    """已核验全城覆盖的快照里，对象根本不存在的盲区：指标 -> 理由。

    只认读到的 0。调用方必须先确认全城覆盖，局部样本里的 0 不能说明城市没有该对象。
    """
    empty = has_no_residents(data)
    no_buildings = _zero(data, "buildings.totalMatches")
    no_zoning = _zero(data, "zoning.zonedCells")
    # 真实空图也列着有库存的资源（count 不为 0）：看各资源的产量和消费；清单缺失或不全仍按盲区。
    production = data.get("production") if isinstance(data, dict) else None
    rows = production.get("resources") if isinstance(production, dict) else None
    no_economy = (empty and isinstance(rows, list) and production.get("count") == len(rows)
                  and all(_zero(row, "production", "consumption") for row in rows))
    out: dict[str, str] = {}

    def skip(condition: bool, reason: str, *metrics: str) -> None:
        if condition:
            out.update(dict.fromkeys(metrics, reason))

    skip(empty, "城市没有居民", "births_deaths_counts", "building_occupancy_households",
         "education_capacity_enrollment", "wellbeing_factor_breakdown", "service_actual_coverage_capacity",
         "leisure_venue_capacity_visitors")
    skip(no_economy, "城市没有居民，也没有任何产销", "company_rent_profit_complaints",
         "import_dependence_exact_share", "freight_flow_paths")
    skip(empty and no_buildings, "城市没有居民和建筑", "infrastructure_skeleton_flags")
    skip(empty and no_zoning, "城市没有居民和分区，现有车流都是过境交通", "traffic_v_c_queue_lanes_speed")
    skip(no_buildings, "城市没有建筑", "pollution_source_inventory")
    skip(no_zoning, "城市没有已划分区", "zoning_landuse_polygons")
    skip(_zero(data, "budget.totalExpenses"), "预算没有任何支出", "maintenance_cost_exact")
    skip(_zero(data, "services.garbage.accumulationRate"), "城市不产生垃圾", "garbage_processing_backlog")
    skip(_zero(data, "services.electricity.consumption"), "城市没有用电", "winter_peak_solar_split",
         "substation_loads_hv_ring_40mw")
    # 泵站或排污口建好、还没人用水时，上下游关系已经定了，仍要核。
    skip(_zero(data, "services.water.freshConsumption", "services.water.sewageConsumption",
               "services.water.freshCapacity", "services.water.sewageCapacity"),
         "城市没有供水、排污设施和用水", "water_intake_sewage_flow")
    skip(_zero(data, "transit_lines.totalMatches"), "城市没有公交线路", "transit_daily_riders_capacity")
    return out


# ------------------------- source-aligned snapshot detection & normalization -------------------------

# /city/facts 分区读数。只有带该端点的候选桥会返回，缺少时盲区仍按人工核对处理。
CITY_FACTS_BLOCK = city_facts.BLOCK
# 界面绑定的原始读数，只用来和 city_facts 对账；现有轨道，只给总规几何检查用。
PANEL_READINGS_BLOCK = city_facts.PANEL_BLOCK
# 0.9.0-searoc.8 起的补充读数汇总（公司、路面磨损、服务车辆、分项税率），只给体检提醒和规划局看。
BRIDGE_READINGS_BLOCK = city_facts.READINGS_BLOCK
RAIL_GRAPH_BLOCK = "rail_graph"
# 逐格区划，capture_snapshot.py --zoning-cells 才采，只给 compare_map.py 画划区对比用。
ZONING_CELLS_BLOCK = "zoning_cells"
# 已知原版高压预制件的物理边，只供按范围查证；不进入体检或电力网络判断。
HIGH_VOLTAGE_EDGES_BLOCK = "high_voltage_edges"
NOT_AUDITED_BLOCKS = (PANEL_READINGS_BLOCK, RAIL_GRAPH_BLOCK, ZONING_CELLS_BLOCK, HIGH_VOLTAGE_EDGES_BLOCK)
CAPTURE_SESSION_FIELDS = ("sessionGuid", "loadGeneration", "instigatorGuid", "loadedFrameIndex", "editsSinceCheckpoint")
SWEEP_HALF_M = 8192.0  # 地图半边长 7168 m；外扩以收进贴边路段。
MIN_TILE_HALF_M = 1.0
ROAD_GRAPH_PATH = "/city/road-graph"
ROAD_GRAPH_LIMIT = 3000
ROAD_GRAPH_RADIUS_M = 2000.0
HIGH_VOLTAGE_QUERY = "High-voltage"
HIGH_VOLTAGE_PREFABS = ("High-voltage Line", "High-voltage Ground Cable")
_HIGH_VOLTAGE_PREFABS_CASEFOLD = frozenset(name.casefold() for name in HIGH_VOLTAGE_PREFABS)


def compare_capture_sessions(start: Any, end: Any) -> tuple[bool, list[str]]:
    """返回读档实例是否核实、哪些可比字段变化。桥施工计数不含市长手动更改。"""
    if not isinstance(start, dict) or not isinstance(end, dict):
        return False, []

    def known(key: str, value: Any) -> bool:
        if key in ("sessionGuid", "instigatorGuid"):
            return isinstance(value, str) and bool(value.strip("0- \t\n\r"))
        return type(value) is int and value >= 0

    comparable = [key for key in CAPTURE_SESSION_FIELDS if known(key, start.get(key)) and known(key, end.get(key))]
    different = [key for key in comparable if start[key] != end[key]]
    verified = not different and all(key in comparable for key in ("sessionGuid", "loadGeneration"))
    return verified, different


def sweep_tiles(half_extent: float, max_radius: float | None) -> list[tuple[float, float, float]]:
    """返回基础方格 (中心 x, 中心 z, 半边长)。"""
    side = 2 * half_extent
    per_axis = 1 if max_radius is None else math.ceil(side / ((max_radius - 1.0) * math.sqrt(2)))
    half = side / per_axis / 2
    return [(-half_extent + half * (2 * i + 1), -half_extent + half * (2 * j + 1), half)
            for i in range(per_axis) for j in range(per_axis)]


def sweep_circle(tile: tuple[float, float, float]) -> dict[str, float]:
    x, z, half = tile
    # 圆外接方块。留余量覆盖请求四舍五入和桥的浮点解析误差。
    return {"x": round(x, 3), "z": round(z, 3), "radius": round(half * math.sqrt(2) + 0.01, 3)}


def sweep_children(tile: tuple[float, float, float]) -> list[tuple[float, float, float]]:
    x, z, half = tile
    return [(x + dx * half / 2, z + dz * half / 2, half / 2) for dx in (-1, 1) for dz in (-1, 1)]


def sweep_area_matches(area: Any, request: dict[str, Any]) -> bool:
    return isinstance(area, dict) and all(type(area.get(key)) in (int, float)
                                         and request[key] - 0.002 <= area[key] <= request[key] + 0.002
                                         for key in ("x", "z", "radius"))


def high_voltage_scan_scope() -> dict[str, Any]:
    box = {f"{bound}_{axis}": sign * SWEEP_HALF_M for axis in ("x", "z")
           for bound, sign in (("min", -1), ("max", 1))}
    return {"covered_box": box, "selection": "curve_midpoint_in_scan_circles", "coordinate_unit": "m"}


def voltage_graph_declaration(note: Any) -> bool:
    return isinstance(note, str) and "every network with nets=all" in note and "whose midpoint is in the area" in note


def voltage_edge_key(entity: Any) -> tuple[int, int] | None:
    if not isinstance(entity, dict) or any(type(entity.get(k)) is not int or entity[k] <= 0 for k in ("index", "version")):
        return None
    return entity["index"], entity["version"]


def high_voltage_prefab(name: Any) -> bool:
    return isinstance(name, str) and name.casefold() in _HIGH_VOLTAGE_PREFABS_CASEFOLD


def voltage_edge_endpoints_valid(edge: dict[str, Any]) -> bool:
    for node, position in (("startNode", "start"), ("endNode", "end")):
        point = edge.get(position)
        if type(edge.get(node)) is not int or edge[node] <= 0 or not isinstance(point, dict):
            return False
        coordinates = (point.get(axis) for axis in ("x", "y", "z"))
        if not all(type(value) is int or (type(value) is float and math.isfinite(value)) for value in coordinates):
            return False
    return True


def high_voltage_scan_error(block: Any) -> str | None:
    """重演方格和子格查询，核对完整叶圆与已知预制件实体并集。"""
    if not isinstance(block, dict) or block.get("endpoint") != ROAD_GRAPH_PATH or block.get("scope") != high_voltage_scan_scope():
        return "高压证据缺端点或扫描范围"
    if block.get("prefab_names") != list(HIGH_VOLTAGE_PREFABS) or block.get("prefab_match") != "case_insensitive_exact":
        return "高压证据缺原版预制件匹配声明"
    queries, edges = block.get("queries"), block.get("edges")
    if not isinstance(queries, list) or len(queries) != 1 or not isinstance(queries[0], dict) or not isinstance(edges, list):
        return "高压证据缺查询或边清单"
    query = queries[0]
    limit, pages = query.get("limit"), query.get("pages")
    if (query.get("nets") != "all" or query.get("query") != HIGH_VOLTAGE_QUERY or not voltage_graph_declaration(query.get("note"))
            or type(limit) is not int or not 0 < limit <= ROAD_GRAPH_LIMIT or not isinstance(pages, list)):
        return "高压证据缺有效的桥声明或原始查询"
    by_circle, seen = {}, set()
    for page in pages:
        request = page.get("request") if isinstance(page, dict) else None
        if not isinstance(request, dict) or any(type(request.get(key)) not in (int, float) for key in ("x", "z", "radius")):
            return "高压证据缺查询圆"
        circle = tuple(request[key] for key in ("x", "z", "radius"))
        if circle in by_circle:
            return "高压证据有重复扫描圆"
        by_circle[circle] = page
    stack = sweep_tiles(SWEEP_HALF_M, ROAD_GRAPH_RADIUS_M)
    while stack:
        tile = stack.pop()
        circle = sweep_circle(tile)
        page = by_circle.pop(tuple(circle.values()), None)
        request = {**circle, "limit": limit, "nets": "all", "query": HIGH_VOLTAGE_QUERY}
        if page is None or page["request"] != request or not sweep_area_matches(page.get("area"), request):
            return "高压证据缺基础格或子格扫描圆"
        matched, returned, keys = page.get("roadsMatched"), page.get("returned"), page.get("edge_keys")
        if type(matched) is not int or matched < 0 or type(returned) is not int or returned != min(matched, limit):
            return "高压证据扫描圆计数不一致"
        if matched > returned:
            if page.get("used") is not False or keys != [] or tile[2] / 2 < MIN_TILE_HALF_M:
                return "高压证据含未解决的截断"
            stack.extend(sweep_children(tile))
            continue
        if page.get("used") is not True or not isinstance(keys, list) or len(keys) > returned:
            return "高压证据缺完整叶圆或实体计数不一致"
        page_keys = {voltage_edge_key(entity) for entity in keys}
        if None in page_keys or len(page_keys) != len(keys):
            return "高压证据含无效或重复的叶圆实体"
        seen.update(page_keys)
    if by_circle:
        return "高压证据含未预期的扫描圆"
    supplied = set()
    for edge in edges:
        if not isinstance(edge, dict) or not high_voltage_prefab(edge.get("prefab")) or not voltage_edge_endpoints_valid(edge):
            return "高压证据含未知预制件或无效实体端点"
        key = voltage_edge_key(edge.get("road"))
        if key is None:
            return "高压证据含无效输出实体"
        supplied.add(key)
    if len({key[0] for key in supplied}) != len(edges) or supplied != seen:
        return "高压证据的叶圆实体并集与边清单不一致"
    return None

SOURCE_TOP_KEYS = (
    "state", "city_overview", "demand", "budget", "services", "labor", "taxes", "policies",
    "service_budgets", "statistics", "roads", "buildings", "terrain", "gridmaps", "zoning",
    "notifications", "traffic", "vehicles", "road_graph", "transit_stops", "transit_lines",
    "districts", "production", "resources", "map_tiles", "tiles_info", "objects", "popups",
    "camera", "loan", "fees", "specialized_areas", "tool_status", "zones", "prefabs", "zone_types",
    "resource_maps",
    # 只有候选桥的 cs2_outside_connections 端点会返回；候选工具不进读写工具名单。
    "outside_connections",
    CITY_FACTS_BLOCK, BRIDGE_READINGS_BLOCK, *NOT_AUDITED_BLOCKS,
)

# Only these non-source metadata keys are accepted on source-aligned snapshots.
# Any other top-level key (e.g. a supplemental "education" block) is rejected by validation
# and never copied into the normalized view.
SNAPSHOT_METADATA_KEYS = (
    "schema_version", "source", "captured_at", "save_id", "run_id", "synthetic", "bridge_status",
    "snapshot_id", "session_id", "collector", "collector_version", "game_version",
    # Explicit coverage metadata (full|area|sample + complete bool) and map/audit revision.
    "coverage", "coverage_scope", "coverage_complete", "revision",
)

# Coverage status vocabulary shared by validate_snapshot_schema / run_audit / dashboard.
COVERAGE_SCOPES = ("full", "area", "sample")
COVERAGE_OK = "OK"
COVERAGE_INCOMPLETE = "COVERAGE_INCOMPLETE"
LEGACY_UNVERIFIED = "LEGACY_UNVERIFIED"
MANUAL_PROVENANCE = "manual_supplied"
UNVERIFIED_STATUS = "UNVERIFIED"

# Business blocks that MUST all be present for any source-aligned snapshot claiming
# full-city coverage. coverage={scope:"full", complete:true} is only a range declaration,
# never proof of completeness: validate_snapshot_schema checks this set explicitly and
# any missing block is a blocking COVERAGE_INCOMPLETE (MISSING_REQUIRED_BLOCK) error.
FULL_REQUIRED_BLOCKS = (
    "state", "city_overview", "budget", "demand", "services", "labor",
    "roads", "buildings", "terrain", "gridmaps", "zoning", "notifications",
    "traffic", "vehicles", "road_graph", "transit_stops", "transit_lines",
    "production", "resources",
)


def missing_full_blocks(data: Any) -> list[str]:
    """Return FULL_REQUIRED_BLOCKS absent from data (or present as null)."""
    if not isinstance(data, dict):
        return list(FULL_REQUIRED_BLOCKS)
    return [b for b in FULL_REQUIRED_BLOCKS if b not in data or data.get(b) is None]

# Legacy snapshots are manually supplied/offline, never vendor source-direct. Fields that are
# provenance metadata or basic identity are excluded from the per-field manual annotation map.
_LEGACY_PROVENANCE_SKIP = {
    "city", "city_name", "save_id", "run_id", "synthetic", "schema_version", "source",
    "captured_at", "revision", "coverage", "coverage_scope", "coverage_complete",
    "manual_supplied_unverified", "_provenance", "provenance", "schema_kind", "identity",
}


def legacy_manual_fields(data: Any) -> dict[str, dict[str, Any]]:
    """Return provenance entries for all manually supplied top-level legacy fields present."""
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key in sorted(data.keys()):
        if key in _LEGACY_PROVENANCE_SKIP or str(key).startswith("_"):
            continue
        if key in ("city", "identity"):
            continue
        entry: dict[str, Any] = {
            "provenance": MANUAL_PROVENANCE,
            "status": UNVERIFIED_STATUS,
            "manual_supplied_unverified": True,
        }
        if key == "service_budgets" and isinstance(data.get(key), dict):
            svc = data[key].get("services")
            entry["source_direct"] = False
            if isinstance(svc, dict):
                entry["legacy_display_only"] = True
                entry["note"] = (
                    "legacy service_budgets.services dict is display/summary compatibility only; "
                    "vendor cs2_service_budgets returns an array, so this is NOT source-direct"
                )
        out[key] = entry
    return out


def annotate_legacy_provenance(data: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a legacy snapshot with explicit manual_supplied/UNVERIFIED provenance.

    Legacy capabilities (e.g. education block) are preserved untouched in shape; only marker
    fields are added so downstream consumers cannot mistake legacy manual data for source-direct
    evidence or a confirmed green light.
    """
    if not isinstance(data, dict):
        return data
    fields = legacy_manual_fields(data)
    out = dict(data)
    for key, entry in fields.items():
        val = out.get(key)
        if isinstance(val, dict):
            nv = dict(val)
            nv["manual_supplied_unverified"] = True
            nv["_provenance"] = dict(entry)
            out[key] = nv
        elif isinstance(val, list):
            out[key] = list(val)
    out["manual_supplied_unverified"] = fields
    out["_provenance"] = {
        "schema_kind": "legacy",
        "status": LEGACY_UNVERIFIED,
        "manual_supplied_unverified": fields,
    }
    return out

GEOMETRY_FIDELITY_ENDPOINTS_ONLY = "ENDPOINTS_ONLY"
GEOMETRY_FIDELITY_OBSERVED = "OBSERVED"
Z_LAYER_DEFAULT_TOLERANCE_M = 2.0
Z_LAYER_OFFSETS_M = {
    "+20m": 20.0, "+10m": 10.0, "0m": 0.0, "-10m": -10.0, "-20m": -20.0, "-30m": -30.0,
}


def is_source_aligned(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    sv = data.get("schema_version")
    try:
        if sv is not None and int(sv) >= 2:
            return True
    except (TypeError, ValueError):
        pass
    state = data.get("state")
    if isinstance(state, dict) and "gameMode" in state:
        return True
    ov = data.get("city_overview")
    if isinstance(ov, dict) and "cityName" in ov:
        return True
    svc = data.get("services")
    if isinstance(svc, dict) and isinstance(svc.get("electricity"), dict) and "production" in svc["electricity"]:
        return True
    rg = data.get("road_graph")
    if isinstance(rg, dict) and isinstance(rg.get("roads"), list) and "junctions" in rg:
        return True
    return False


def road_curve_points(road: Any) -> list[list[float]] | None:
    """由端点和两个贝塞尔控制点还原路段中心线 [[x, z], ...]；缺控制点返回 None。"""
    if not isinstance(road, dict):
        return None
    start, end, controls = road.get("start"), road.get("end"), road.get("controls")
    if not (isinstance(start, dict) and isinstance(end, dict) and isinstance(controls, list) and len(controls) == 6):
        return None
    raw = [start.get("x"), start.get("z"), controls[0], controls[2], controls[3], controls[5], end.get("x"), end.get("z")]
    if not all(_finite_num(v) for v in raw):
        return None
    ax, az, bx, bz, cx, cz, dx, dz = (float(v) for v in raw)
    chord = math.hypot(dx - ax, dz - az)
    bend = max(abs((px - ax) * (dz - az) - (pz - az) * (dx - ax)) for px, pz in ((bx, bz), (cx, cz)))
    if chord > 0 and bend / chord < 0.25:
        return [[ax, az], [dx, dz]]
    span = math.hypot(bx - ax, bz - az) + math.hypot(cx - bx, cz - bz) + math.hypot(dx - cx, dz - cz)
    steps = min(32, max(4, math.ceil(span / 16.0)))
    points = []
    for i in range(steps + 1):
        t = i / steps
        u = 1.0 - t
        k = (u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t)
        points.append([round(k[0] * ax + k[1] * bx + k[2] * cx + k[3] * dx, 2),
                       round(k[0] * az + k[1] * bz + k[2] * cz + k[3] * dz, 2)])
    return points


def road_geometry_observed(data: Any) -> bool:
    """路网图里每条路段都带有效控制点时，道路中心线才算实测。"""
    graph = data.get("road_graph") if isinstance(data, dict) else None
    roads = graph.get("roads") if isinstance(graph, dict) else None
    return bool(isinstance(roads, list) and roads and all(road_curve_points(r) for r in roads))


def _queue_meters(snapshot: dict[str, Any]) -> dict[str, float]:
    """候选桥读到的路段排队米数。是单帧快照，等一次红灯也会排满，只能作提示；清单截断时不用。"""
    rows = (city_facts.sections(snapshot).get("traffic") or {}).get("queues")
    if not isinstance(rows, dict) or rows.get("truncated") is not False:
        return {}
    return {f"road:{row['road']['index']}:{row['road']['version']}": row["queueMeters"] for row in rows["items"]}


def _grid_nested(flat: list[float], size: int, fill: float | None = 0.0) -> list[list[float | None]]:
    """一维数组转成 size×size 栅格；数组偏短的格子填 fill。"""
    if not isinstance(flat, list) or size <= 0:
        return []
    out = []
    for r in range(size):
        row = flat[r * size:(r + 1) * size]
        if len(row) < size:
            row = row + [fill] * (size - len(row))
        out.append([None if x is None else float(x) for x in row])
    return out


def _resample_grid(layer: dict[str, Any], terrain: dict[str, Any]) -> list[list[float]] | None:
    """Resample flat gridmap layer onto terrain grid using world coordinates (nearest cell)."""
    if not isinstance(layer, dict):
        return None
    vals = layer.get("values")
    size = int(layer.get("textureSize") or 0)
    t_res = int(terrain.get("resolution") or 0)
    if not isinstance(vals, list) or size <= 0 or t_res <= 0:
        return None
    gmin = float(layer.get("worldMin", terrain.get("worldMin", 0.0)))
    gmax = float(layer.get("worldMax", terrain.get("worldMax", 0.0)))
    tmin = float(terrain.get("worldMin", 0.0))
    tmax = float(terrain.get("worldMax", 0.0))
    cell = float(terrain.get("cellSize") or (tmax - tmin) / t_res)
    out = []
    for r in range(t_res):
        row = []
        wz = tmin + (r + 0.5) * cell
        for c in range(t_res):
            wx = tmin + (c + 0.5) * cell
            gc = int((wx - gmin) / max(1e-9, gmax - gmin) * size)
            gr = int((wz - gmin) / max(1e-9, gmax - gmin) * size)
            gc = min(size - 1, max(0, gc))
            gr = min(size - 1, max(0, gr))
            row.append(float(vals[gr * size + gc]))
        out.append(row)
    return out


def _finite_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


# 面板合计仍按毁前能力计入已毁设施。键 -> (事实分区, 已毁读数位置, 承担该项的预制体名)
DESTROYED_FACILITIES = {
    "water": ("water", ("pumps", "destroyed"), r"PumpingStation|WaterTower|WastewaterTreatment"),
    "sewage": ("water", ("outlets", "destroyed"), r"SewageOutlet|WastewaterTreatment"),
    "electricity": ("electricity", ("destroyedPlants",), r"PowerPlant|PowerStation|WindTurbine|IncinerationPlant"),
}


def _notification_rows(snapshot: Any) -> list[dict[str, Any]]:
    block = snapshot.get("notifications") if isinstance(snapshot, dict) else None
    rows = block.get("notifications") if isinstance(block, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _destroyed_capacity(snapshot: Any) -> dict[str, float | None]:
    """各项合计里已毁设施占的能力（原始刻度）；None 表示看到已毁图标但读不到能力。没有毁损的项不出现。

    只会扣减能力，所以分区没对过表也采用。
    """
    facts = city_facts.sections(snapshot)
    wrecked = [str((r.get("target") or {}).get("prefab") or "") for r in _notification_rows(snapshot)
               if "Destroyed" in str(r.get("type"))]
    out: dict[str, float | None] = {}
    for key, (section, path, pattern) in DESTROYED_FACILITIES.items():
        reading: Any = facts.get(section)
        for part in (*path, "capacity"):
            reading = reading.get(part) if isinstance(reading, dict) else None
        if _finite_num(reading):
            if reading > 0:
                out[key] = reading
        elif any(re.search(pattern, prefab) for prefab in wrecked):
            out[key] = None
    return out


def _withhold_capacity(view: dict[str, Any], key: str) -> None:
    """扣不出已毁能力时，面板合计只是上限：上限偏紧就留给体检判缺口，否则撤下能力值；两种情况都不给余量。"""
    utility = view["utilities"].get(key)
    if not utility:
        return
    electric = key == "electricity"
    capacity = utility.get("capacity_mw" if electric else "capacity")
    use = utility.get("consumption_mw" if electric else "consumption")
    met = utility.get("fulfilled_consumption")
    short = (_finite_num(capacity) and _finite_num(use)
             and (capacity <= 0 or (use > 0 and (capacity < use * 1.2 or (_finite_num(met) and met < use)))))
    view.setdefault("capacity_untrusted", {})[key] = "有已毁设施而读不到它占的能力，余量不可信"
    if not short:
        del view["utilities"][key]
        if electric:
            view["electricity"].update(capacity_mw=None, generation_mw=None)


def _flag_water_outages(view: dict[str, Any], snapshot: Any) -> None:
    """有居民时只要有楼缺水或污水倒灌就是红灯。零居民时只是水电污还没配齐，仍按首期生命线处理。"""
    if has_no_residents(snapshot):
        return
    water = city_facts.sections(snapshot).get("water") or {}
    for code, field, icon, what, fix in (
            ("WATER_SERVICE_GAP", "buildingsWithoutWater", "Water Notification", "缺水", "核对供水能力和管网接通"),
            ("SEWAGE_BACKUP", "buildingsWithSewageBackup", "Sewage Notification", "污水排不出去", "核对排污能力和管网接通")):
        count = water.get(field)
        if not _finite_num(count):  # 旧桥没有城市事实分区，按游戏的告警图标数楼
            count = len({str(r.get("target")) for r in _notification_rows(snapshot) if r.get("type") == icon})
        if count <= 0:
            continue
        findings = view.setdefault("bridge_findings", [])
        found = next((f for f in findings if f["code"] == code), None)
        if found:
            found["severity"] = "critical"
        else:
            findings.append({"code": code, "severity": "critical", "detail": f"{count} 栋建筑{what}",
                             "entities": {"buildings": count}, "fix": fix})


def _terrain_height_at(terrain: dict[str, Any] | None, x: Any, z: Any) -> tuple[float | None, str | None]:
    """Sample terrain elevation (meters) at world (x,z) via bilinear cell interpolation."""
    if not isinstance(terrain, dict) or not (_finite_num(x) and _finite_num(z)):
        return None, None
    xf, zf = float(x), float(z)
    elev = terrain.get("elevation")
    if isinstance(elev, list) and elev and isinstance(elev[0], list) and elev[0]:
        rows, cols = len(elev), len(elev[0])
        if any(not isinstance(r, list) or len(r) != cols for r in elev):
            return None, None
        x0 = float(terrain.get("x0", 0.0) or 0.0)
        z0 = float(terrain.get("z0", 0.0) or 0.0)
        cell = terrain.get("cell_m", terrain.get("cellSize"))
        if not _finite_num(cell) or float(cell) <= 0:
            return None, None
        cell = float(cell)
        if xf < x0 or xf > x0 + cols * cell or zf < z0 or zf > z0 + rows * cell:
            return None, None
        u = min(cols - 1.0, max(0.0, (xf - x0) / cell - 0.5))
        v = min(rows - 1.0, max(0.0, (zf - z0) / cell - 0.5))
        c0, r0 = int(math.floor(u)), int(math.floor(v))
        c1, r1 = min(cols - 1, c0 + 1), min(rows - 1, r0 + 1)
        fc, fr = u - c0, v - r0
        try:
            h00, h01 = float(elev[r0][c0]), float(elev[r0][c1])
            h10, h11 = float(elev[r1][c0]), float(elev[r1][c1])
        except (TypeError, ValueError, IndexError):
            return None, None
        h0 = h00 * (1 - fc) + h01 * fc
        h1 = h10 * (1 - fc) + h11 * fc
        return round(h0 * (1 - fr) + h1 * fr, 4), "bilinear_normalized_elevation"
    heights = terrain.get("heights")
    if isinstance(heights, list) and heights:
        res = terrain.get("resolution")
        if not isinstance(res, int) or isinstance(res, bool) or res <= 0:
            res = int(round(math.sqrt(len(heights))))
        if res <= 0 or len(heights) != res * res:
            return None, None
        wmin = float(terrain.get("worldMin", 0.0) or 0.0)
        cell = terrain.get("cellSize")
        if _finite_num(cell) and float(cell) > 0:
            cellf = float(cell)
        else:
            wmax = terrain.get("worldMax")
            if not _finite_num(wmax):
                return None, None
            cellf = (float(wmax) - wmin) / res
        if cellf <= 0:
            return None, None
        if xf < wmin or xf > wmin + res * cellf or zf < wmin or zf > wmin + res * cellf:
            return None, None
        u = min(res - 1.0, max(0.0, (xf - wmin) / cellf - 0.5))
        v = min(res - 1.0, max(0.0, (zf - wmin) / cellf - 0.5))
        c0, r0 = int(math.floor(u)), int(math.floor(v))
        c1, r1 = min(res - 1, c0 + 1), min(res - 1, r0 + 1)
        fc, fr = u - c0, v - r0
        try:
            h00, h01 = float(heights[r0 * res + c0]), float(heights[r0 * res + c1])
            h10, h11 = float(heights[r1 * res + c0]), float(heights[r1 * res + c1])
        except (TypeError, ValueError, IndexError):
            return None, None
        h0 = h00 * (1 - fc) + h01 * fc
        h1 = h10 * (1 - fc) + h11 * fc
        return round(h0 * (1 - fr) + h1 * fr, 4), "bilinear_raw_terrain_grid"
    return None, None


def _z_layer_point(x: Any, y: Any, z: Any, terrain: dict[str, Any] | None,
                   tolerance_m: float) -> dict[str, Any]:
    out: dict[str, Any] = {
        "x": x, "y": y, "z": z, "z_offset_m": None, "nearest_z_layer": None, "z_layer": None,
        "within_tolerance": None, "terrain_reference_m": None, "status": "UNKNOWN",
        "reason": None, "sample_method": None,
    }
    if not _finite_num(y):
        out["reason"] = "missing_road_y"
        return out
    if not (_finite_num(x) and _finite_num(z)):
        out["reason"] = "missing_xz"
        return out
    ref, method = _terrain_height_at(terrain, x, z)
    if ref is None:
        out["reason"] = "terrain_reference_unavailable"
        return out
    offset = float(y) - float(ref)
    nearest = min(Z_LAYER_OFFSETS_M, key=lambda lab: abs(offset - Z_LAYER_OFFSETS_M[lab]))
    within = abs(offset - Z_LAYER_OFFSETS_M[nearest]) <= float(tolerance_m) + 1e-9
    out.update({
        "z_offset_m": round(offset, 3),
        "nearest_z_layer": nearest,
        "z_layer": nearest if within else None,
        "within_tolerance": within,
        "terrain_reference_m": round(ref, 4),
        "status": "OK" if within else "OUT_OF_TOLERANCE",
        "sample_method": method,
    })
    return out


def _endpoint_xyz(v: Any) -> tuple[Any, Any, Any]:
    if isinstance(v, dict):
        return v.get("x"), v.get("y"), v.get("z")
    if isinstance(v, (list, tuple)) and len(v) >= 3:
        return v[0], v[1], v[2]
    return None, None, None


def z_layer_from_road_y(road_or_start_y: Any = None, terrain: dict[str, Any] | None = None, *,
                        start_y: Any = None, end_y: Any = None, x: Any = None, z: Any = None,
                        start: Any = None, end: Any = None, start_xz: Any = None, end_xz: Any = None,
                        tolerance_m: float = Z_LAYER_DEFAULT_TOLERANCE_M) -> dict[str, Any]:
    """Classify road elevation by terrain-relative lift (datum: relative_to_terrain_m).

    z_offset_m = road.y - terrain height at the same (x,z). A z_layer label is only assigned
    when the offset is within tolerance_m of that redline; otherwise nearest_z_layer is reported
    with z_layer=None and status=OUT_OF_TOLERANCE. Missing y/terrain/xz yields status=UNKNOWN.
    Accepts either a road dict with start/end{x,y,z}, or a single y with terrain + x,z.
    """
    raw: list[tuple[str, Any, Any, Any]] = []
    src = road_or_start_y
    if isinstance(src, dict):
        if isinstance(src.get("start"), dict) or (isinstance(src.get("start"), (list, tuple)) and len(src["start"]) >= 3):
            raw.append(("start",) + _endpoint_xyz(src["start"]))
        elif start is not None:
            raw.append(("start",) + _endpoint_xyz(start))
        elif ("y" in src) or (start_y is not None):
            raw.append(("start", src.get("x", x), src.get("y", start_y), src.get("z", z)))
        elif any(k in src for k in ("start_x", "start_y", "start_z")):
            raw.append(("start", src.get("start_x", x), src.get("start_y"), src.get("start_z", z)))
        if isinstance(src.get("end"), dict) or (isinstance(src.get("end"), (list, tuple)) and len(src["end"]) >= 3):
            raw.append(("end",) + _endpoint_xyz(src["end"]))
        elif end is not None:
            raw.append(("end",) + _endpoint_xyz(end))
        elif ("end_y" in src) or (end_y is not None):
            raw.append(("end", src.get("end_x", x), src.get("end_y", end_y), src.get("end_z", z)))
    if not raw:
        sy = src if _finite_num(src) else start_y
        if isinstance(start, dict) or (isinstance(start, (list, tuple)) and len(start) >= 3):
            raw.append(("start",) + _endpoint_xyz(start))
        elif sy is not None:
            sx, sz = x, z
            if isinstance(start_xz, dict):
                sx, sz = start_xz.get("x", sx), start_xz.get("z", sz)
            elif isinstance(start_xz, (list, tuple)) and len(start_xz) >= 2:
                sx, sz = start_xz[0], start_xz[1]
            raw.append(("start", sx, sy, sz))
        if end_y is not None or end is not None:
            ex, ey, ez = _endpoint_xyz(end) if end is not None else (None, end_y, None)
            if ey is None:
                ey = end_y
            ex2, ez2 = ex, ez
            if isinstance(end_xz, dict):
                ex2, ez2 = end_xz.get("x", ex2), end_xz.get("z", ez2)
            elif isinstance(end_xz, (list, tuple)) and len(end_xz) >= 2:
                ex2, ez2 = end_xz[0], end_xz[1]
            if ex2 is None:
                ex2 = raw[0][1] if raw else x
            if ez2 is None:
                ez2 = raw[0][3] if raw else z
            raw.append(("end", ex2, ey, ez2))

    evaluated: dict[str, dict[str, Any]] = {}
    for label, px, py, pz in raw:
        if label not in evaluated:
            evaluated[label] = _z_layer_point(px, py, pz, terrain, tolerance_m)
    start_info = evaluated.get("start")
    end_info = evaluated.get("end")
    infos = [i for i in (start_info, end_info) if i is not None]
    result: dict[str, Any] = {
        "metric": "z_layer_from_road_y",
        "datum": "relative_to_terrain_m",
        "datum_note": "z_offset_m = road.y - terrain_height(x,z); positive = above terrain",
        "tolerance_m": float(tolerance_m),
        "z_offset_m": None,
        "start_z_offset_m": None if start_info is None else start_info.get("z_offset_m"),
        "end_z_offset_m": None if end_info is None else end_info.get("z_offset_m"),
        "nearest_z_layer": None,
        "start_nearest_z_layer": None if start_info is None else start_info.get("nearest_z_layer"),
        "end_nearest_z_layer": None if end_info is None else end_info.get("nearest_z_layer"),
        "z_layer": None,
        "within_tolerance": None,
        "status": "UNKNOWN",
        "unknown": True,
        "reason": None,
        "terrain_reference_start_m": None if start_info is None else start_info.get("terrain_reference_m"),
        "terrain_reference_end_m": None if end_info is None else end_info.get("terrain_reference_m"),
        "sample_method": None if start_info is None else start_info.get("sample_method"),
        "start": start_info,
        "end": end_info,
    }
    computed = [i for i in infos if i.get("status") in ("OK", "OUT_OF_TOLERANCE")]
    if not infos or len(computed) != len(infos):
        reasons = [i.get("reason") for i in infos if i.get("reason")]
        result["reason"] = reasons[0] if reasons else "missing_road_or_terrain"
        return result
    offsets = [i["z_offset_m"] for i in computed if i.get("z_offset_m") is not None]
    mean_offset = round(sum(offsets) / len(offsets), 3)
    nearest_mean = min(Z_LAYER_OFFSETS_M, key=lambda lab: abs(mean_offset - Z_LAYER_OFFSETS_M[lab]))
    all_within = all(i.get("within_tolerance") is True for i in computed)
    labels = {i.get("nearest_z_layer") for i in computed if i.get("within_tolerance")}
    result["z_offset_m"] = mean_offset
    result["nearest_z_layer"] = nearest_mean
    result["sample_method"] = computed[0].get("sample_method")
    if all_within and len(labels) == 1:
        matched = next(iter(labels))
        result.update({"z_layer": matched, "within_tolerance": True, "status": "OK", "unknown": False})
    elif all_within and len(labels) > 1:
        result.update({"z_layer": None, "within_tolerance": False, "status": "AMBIGUOUS_LAYER", "unknown": False,
                       "reason": "start/end fall in different z_layers"})
    else:
        result.update({"z_layer": None, "within_tolerance": False, "status": "OUT_OF_TOLERANCE", "unknown": False,
                       "reason": "offset outside z_layer tolerance"})
    return result


def _hint_prefab(prefab: str) -> str:
    return str(prefab or "").lower().replace("-", " ").replace("_", " ")


def _classify_receptor(prefab: str) -> str:
    p = _hint_prefab(prefab)
    if any(k in p for k in ("school", "college", "university", "education", "学校", "大学", "学院")):
        return "school"
    if any(k in p for k in ("hospital", "clinic", "medical", "health", "医院", "诊所", "医疗")):
        return "hospital"
    not_intake = ("wastewater", "waterfront", "watertower", "water tower", "sewage", "oil")
    if any(k in p for k in ("water", "pump", "intake", "取水", "水厂")) and not any(k in p for k in not_intake):
        return "water_intake"
    if any(k in p for k in ("residential", "apartment", "house", "housing", "住宅", "住宅楼", "公寓")):
        return "residential"
    return "other"


def _classify_facility(prefab: str) -> str | None:
    p = _hint_prefab(prefab)
    # 自定义教育 prefab 的兼容分类，原版默认覆盖检查不要求此类设施。
    if any(k in p for k in ("kindergarten", "幼儿园", "preschool")):
        return "kindergarten"
    if any(k in p for k in ("elementary", "primary", "小学")):
        return "primary_school"
    if any(k in p for k in ("high school", "highschool", "middle school", "secondary", "高中", "中学")):
        # 原版 High School。沿用已有报告中的 middle_school 键。
        return "middle_school"
    if any(k in p for k in ("college", "university", "大学", "学院")):
        return "university"
    if any(k in p for k in ("clinic", "诊所", "health center")):
        return "clinic"
    if any(k in p for k in ("hospital", "医院")):
        return "hospital"
    if any(k in p for k in ("parking", "park maintenance", "parkmaintenance", "停车", "公园维护")):
        return None
    if any(k in p for k in ("large park", "large city park", "district park", "大公园")):
        return "district_park"
    if any(k in p for k in ("community park", "community city park", "社区公园")):
        return "community_park"
    if any(k in p for k in ("small park", "pocket park", "公园", "park")):
        return "small_park"
    return None


def _gridmap_summary(data: dict[str, Any]) -> dict[str, Any]:
    gm = data.get("gridmaps") or {}
    out = {}
    if isinstance(gm, dict):
        items = gm.items()
    else:
        items = []
    for layer, obj in items:
        if not isinstance(obj, dict):
            continue
        vals = obj.get("values")
        if not isinstance(vals, list) or not vals:
            continue
        nums = [float(v) for v in vals if isinstance(v, (int, float))]
        if not nums:
            continue
        mx, avg = max(nums), sum(nums) / len(nums)
        imax = nums.index(mx)
        size = int(obj.get("textureSize") or 0) or int(math.sqrt(len(nums)))
        gmin = float(obj.get("worldMin", 0.0))
        gmax = float(obj.get("worldMax", 0.0))
        cell = (gmax - gmin) / size if size else 0.0
        col, row = (imax % size, imax // size) if size else (0, 0)
        out[str(layer)] = {
            "unit": obj.get("unit"),
            "max": round(mx, 2), "mean": round(avg, 2), "cells": len(nums),
            "peak_xz": [round(gmin + (col + 0.5) * cell, 1), round(gmin + (row + 0.5) * cell, 1)],
            "classification": "source_direct",
        }
    return out


WEEKS_PER_MONTH = 4.345


def normalize_snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """Return a legacy-compatible view when data is a source-aligned snapshot.

    Legacy fixtures (schema_version 1 / no source blocks) are returned untouched so existing
    unit tests and synthetic scenarios keep working. Blind source fields are never invented.
    """
    if isinstance(data, dict) and data.get("_source_aligned"):
        return data
    if not is_source_aligned(data):
        # Legacy snapshots remain executable but carry explicit manual_supplied/UNVERIFIED
        # provenance (never source-aligned full coverage endorsement).
        return annotate_legacy_provenance(data)
    s = data
    state = s.get("state") or {}
    ov = s.get("city_overview") or {}
    budget = s.get("budget") or {}
    svc = s.get("services") or {}
    labor = s.get("labor") or {}
    demand = s.get("demand") or {}
    terrain = s.get("terrain") or {}
    city_name = ov.get("cityName") or state.get("cityName") or "未命名城市"

    city = {
        "name": city_name,
        "population": ov.get("population", 0),
        "money": ov.get("money", 0),
        "averageHappiness": ov.get("averageHappiness"),
        "averageHealth": ov.get("averageHealth"),
        "populationWithMoveIn": ov.get("populationWithMoveIn"),
    }

    income = budget.get("totalIncome", 0)
    expenses = budget.get("totalExpenses", 0)
    balance = budget.get("balance", (income or 0) - (expenses or 0))
    money = ov.get("money", 0)
    weeks = None
    if isinstance(balance, (int, float)) and balance < 0 and isinstance(money, (int, float)) and money > 0:
        # totalIncome/totalExpenses/balance are monthly rates (budget note); convert months → weeks
        weeks = round(money / abs(balance) * WEEKS_PER_MONTH, 1)
    exp_dict = budget.get("expenses") if isinstance(budget.get("expenses"), dict) else {}
    maint_vals = [v for k, v in exp_dict.items() if isinstance(v, (int, float)) and any(t in str(k).lower() for t in ("maintenance", "upkeep"))]
    maintenance = sum(maint_vals) if maint_vals else None
    finance = {
        "income": income, "expenses": expenses, "balance": balance, "money": money,
        "maintenance": maintenance, "loan_payment": None,
        "weeks_to_bankruptcy": weeks, "months_to_zero": None if weeks is None else round(weeks / WEEKS_PER_MONTH, 1),
        "expenses_by_category": dict(exp_dict), "income_by_category": dict(budget.get("income") or {}) if isinstance(budget.get("income"), dict) else {},
    }

    # RCI demand: keep raw source fields; expose max building demand per area for legacy consumers
    def _bd(obj: Any) -> float | None:
        if isinstance(obj, dict):
            b = obj.get("buildingDemand")
            if isinstance(b, dict):
                vals = [v for v in b.values() if isinstance(v, (int, float))]
                return max(vals) if vals else None
            if isinstance(b, (int, float)):
                return float(b)
        return None

    res_bd = demand.get("residential") if isinstance(demand.get("residential"), dict) else {}
    legacy_demand = {
        "residential": _bd(res_bd),
        "commercial": _bd(demand.get("commercial")),
        "industrial": _bd(demand.get("industrial")),
        "office": _bd(demand.get("office")),
        "storage": _bd(demand.get("storage")),
        "scale_note": "buildingDemand 为游戏内部 0-255 原始刻度；阈值判断需谨慎",
    }

    # Utilities: only deterministic direct flow mappings; garbage capacity intentionally omitted (blind)
    elec = svc.get("electricity") if isinstance(svc.get("electricity"), dict) else {}
    water = svc.get("water") if isinstance(svc.get("water"), dict) else {}
    garbage = svc.get("garbage") if isinstance(svc.get("garbage"), dict) else {}
    # 桥返回游戏原始功率刻度，换算成 MW 后才能和 40 MW 等阈值比较。
    mw = {k: v / city_facts.POWER_UNITS_PER_MW if _finite_num(v) else v for k, v in elec.items()}
    electricity = {
        "capacity_mw": mw.get("production"),
        "generation_mw": mw.get("production"),
        "peak_demand_mw": mw.get("consumption"),
        "consumption_mw": mw.get("consumption"),
        "fulfilled_consumption_mw": mw.get("fulfilledConsumption"),
        "battery_charge_mwh": mw.get("batteryCharge"),
        "battery_capacity_mwh": mw.get("batteryCapacity"),
        "import_mw": mw.get("import"),
        "export_mw": mw.get("export"),
        "source_fields": "cs2_city_services.electricity",
    }
    utilities = {"electricity": {"capacity_mw": mw.get("production"), "consumption_mw": mw.get("consumption"),
                                 "production_mw": mw.get("production"), "fulfilled_consumption": mw.get("fulfilledConsumption"),
                                 "battery_charge": mw.get("batteryCharge"), "battery_capacity": mw.get("batteryCapacity"),
                                 "import": mw.get("import"), "export": mw.get("export")}}
    if water:
        utilities["water"] = {"capacity": water.get("freshCapacity"), "consumption": water.get("freshConsumption"),
                              "fresh_import": water.get("freshImport"), "fresh_export": water.get("freshExport")}
        utilities["sewage"] = {"capacity": water.get("sewageCapacity"), "consumption": water.get("sewageConsumption"),
                               "sewage_export": water.get("sewageExport")}
    # garbage only has accumulationRate → no utilities.garbage entry (avoid 0-capacity false red / false green)
    destroyed = _destroyed_capacity(s)
    for key, lost in destroyed.items():
        if lost is None:
            continue
        if key == "electricity":
            targets = [(electricity, "capacity_mw"), (electricity, "generation_mw"),
                       (utilities[key], "capacity_mw"), (utilities[key], "production_mw")]
            lost /= city_facts.POWER_UNITS_PER_MW
        else:
            targets = [(utilities[key], "capacity")] if key in utilities else []
        for target, field in targets:
            if _finite_num(target.get(field)):
                target[field] = max(0, target[field] - lost)

    # age structure → demographics cohorts (source direct); births/deaths remain absent
    age = labor.get("ageStructure") if isinstance(labor.get("ageStructure"), dict) else {}
    cohorts = {k: age.get(k) for k in ("children", "teens", "adults", "seniors") if isinstance(age.get(k), (int, float))}
    demographics = {"age_cohorts": cohorts, "source_fields": "cs2_labor.ageStructure"}

    # production → supply chain proxy (derived) and resource summary
    prod = s.get("production") or {}
    resources = prod.get("resources") if isinstance(prod.get("resources"), list) else []
    imports = []
    for r in resources:
        if not isinstance(r, dict) or r.get("tradable") is not True:
            continue
        cons = r.get("consumption")
        bal = r.get("balance")
        if _finite_num(cons) and cons > 0 and _finite_num(bal) and bal < 0:
            proxy = min(-bal, cons) / cons
            imports.append({"resource": r.get("resource"), "import_share": round(proxy, 3),
                            "local_share": round(1.0 - proxy, 3), "basis": "deficit_proxy_from_balance_over_consumption"})
    supply_chain = {"imports": imports, "companies": []}

    # buildings → derived receptors / facilities
    bld_block = s.get("buildings") or {}
    buildings_raw = bld_block.get("buildings") if isinstance(bld_block, dict) else []
    receptors = []
    facilities = []
    buildings_legacy = []
    for i, b in enumerate(buildings_raw or []):
        if not isinstance(b, dict):
            continue
        pos = b.get("position") or {}
        if not isinstance(pos, dict) or "x" not in pos or "z" not in pos:
            continue
        prefab = str(b.get("prefab", ""))
        rid = f"bld{i}"
        kind = _classify_receptor(prefab)
        if kind == "residential" and b.get("kind") not in (None, "residential"):
            kind = "other"  # Warehouse、FireHouse 名字里带 house，按游戏给的种类排除
        if kind != "other":
            receptors.append({"id": rid, "kind": kind, "x": pos.get("x"), "z": pos.get("z"), "prefab": prefab})
        fac = _classify_facility(prefab)
        if fac:
            facilities.append({"id": rid, "type": fac, "x": pos.get("x"), "z": pos.get("z"), "prefab": prefab})
        buildings_legacy.append({"id": rid, "prefab": prefab, "type": kind, "x": pos.get("x"), "z": pos.get("z"),
                                 "y": pos.get("y"), "demand": kind == "residential"})

    stops_block = s.get("transit_stops") or {}
    stops_raw = stops_block.get("stops") if isinstance(stops_block, dict) else []
    stops = []
    for i, st in enumerate(stops_raw or []):
        if not isinstance(st, dict):
            continue
        pos = st.get("position") or {}
        x, z = pos.get("x"), pos.get("z")
        if x is None or z is None:
            continue
        ent = st.get("entity") or {}
        sid = f"stop:{ent.get('index')}:{ent.get('version')}" if ent else f"stop{i}"
        typ = str(st.get("type", "bus")).lower()
        station = st.get("station")
        hub = None
        if isinstance(station, dict) and "index" in station:
            hub = f"station:{station.get('index')}:{station.get('version')}"
        stops.append({"id": sid, "x": x, "z": z, "type": typ, "name": st.get("name"),
                      "hub_id": hub, "station": station, "lines": st.get("lines") or [],
                      **{key: st[key] for key in ("passenger", "cargo", "active") if isinstance(st.get(key), bool)}})
        if st.get("passenger") is False or (st.get("cargo") is True and st.get("passenger") is not True):
            continue
        if any(k in typ for k in ("bus", "tram")):
            facilities.append({"id": sid, "type": "bus_stop", "x": x, "z": z, "prefab": st.get("prefab", typ)})
        elif typ in {"metro", "subway"}:
            facilities.append({"id": sid, "type": "metro", "x": x, "z": z, "prefab": st.get("prefab", typ)})

    lines_block = s.get("transit_lines") or {}
    lines_raw = lines_block.get("lines") if isinstance(lines_block, dict) else []
    lines = []
    for i, ln in enumerate(lines_raw or []):
        if not isinstance(ln, dict):
            continue
        ent = ln.get("entity") or {}
        lid = f"line:{ent.get('index')}:{ent.get('version')}" if ent else str(ln.get("name") or f"line{i}")
        usage = ln.get("usage")
        if isinstance(usage, (int, float)) and usage > 1.0:
            usage = usage / 100.0
        lines.append({
            "id": lid, "name": ln.get("name"), "type": ln.get("type"),
            "vehicles": ln.get("vehicles"), "utilization": usage,
            "on_board": ln.get("passengersOnBoard"),
            "lengthMeters": ln.get("lengthMeters"),
            **{key: ln[key] for key in ("active", "isCargo") if isinstance(ln.get(key), bool)},
            "source_fields": "cs2_list_transit_lines",
        })

    # terrain → buildable grid (nested) + render terrain
    terrain_view: dict[str, Any] = {}
    grid_view: dict[str, Any] = {}
    if isinstance(terrain, dict) and terrain.get("heights"):
        res = int(terrain.get("resolution") or int(math.sqrt(len(terrain["heights"]))))
        elev = _grid_nested(terrain.get("heights") or [], res, fill=None)  # 缺测不能当作 0 m
        wd = _grid_nested(terrain.get("waterDepths") or [], res, fill=None)  # 缺测不能当作没有水
        cell = float(terrain.get("cellSize") or 8.0)
        wmin = float(terrain.get("worldMin") or 0.0)
        wmax = float(terrain.get("worldMax") or (wmin + res * cell))
        water_mask = [[None if depth is None else int(depth > 0.05) for depth in row] for row in wd]
        terrain_view = {"x0": wmin, "z0": wmin, "cell_m": cell, "elevation": elev, "water": water_mask}
        grid_view = {"cell_m": cell, "x0": wmin, "z0": wmin, "elevation": elev, "water_depth": wd}
        gm = s.get("gridmaps") or {}
        if isinstance(gm, dict):
            for src_key, dst_key in (("groundPollution", "ground_pollution"), ("airPollution", "air_pollution"),
                                     ("noisePollution", "noise"), ("groundWater", "ground_water"),
                                     ("groundWaterPollution", "ground_water_pollution")):
                nested = _resample_grid(gm.get(src_key), terrain)
                if nested:
                    grid_view[dst_key] = nested

    # roads → legacy list/render points (prefer road_graph edges; fall back to list_roads)
    terrain_for_z = terrain if isinstance(terrain, dict) else None

    def _z_fields(road_obj: dict[str, Any]) -> dict[str, Any]:
        zi = z_layer_from_road_y(road_obj, terrain_for_z)
        return {
            "z_offset_m": zi.get("z_offset_m"),
            "start_z_offset_m": zi.get("start_z_offset_m"),
            "end_z_offset_m": zi.get("end_z_offset_m"),
            "nearest_z_layer": zi.get("nearest_z_layer"),
            "z_layer": zi.get("z_layer"),
            "z_within_tolerance": zi.get("within_tolerance"),
            "z_status": zi.get("status"),
            "z_layer_info": zi,
        }

    rg = s.get("road_graph") if isinstance(s.get("road_graph"), dict) else {}
    top_fidelity = GEOMETRY_FIDELITY_OBSERVED if road_geometry_observed(s) else GEOMETRY_FIDELITY_ENDPOINTS_ONLY

    def _curve_fields(road_obj: dict[str, Any]) -> dict[str, Any]:
        points = road_curve_points(road_obj)
        fidelity = GEOMETRY_FIDELITY_OBSERVED if points else GEOMETRY_FIDELITY_ENDPOINTS_ONLY
        return {"geometry_fidelity": fidelity, "road_centerline_geometry": fidelity,
                **({"points": points} if points else {})}

    roads_out = []
    if isinstance(rg.get("roads"), list) and rg["roads"]:
        for i, r in enumerate(rg["roads"]):
            if not isinstance(r, dict):
                continue
            prefab = str(r.get("prefab", ""))
            st, en = r.get("start") or {}, r.get("end") or {}
            road_ref = r.get("road") or {}
            rid = f"road:{road_ref.get('index')}:{road_ref.get('version')}" if road_ref else f"r{i}"
            item = {
                "id": rid, "prefab": prefab, "class": _class_guess(prefab),
                "from": f"n{r.get('startNode')}", "to": f"n{r.get('endNode')}",
                "start": {"x": st.get("x"), "z": st.get("z"), "y": st.get("y")},
                "end": {"x": en.get("x"), "z": en.get("z"), "y": en.get("y")},
                "length": r.get("length"), "flowPercent": r.get("flowPercent"), "volume": r.get("volume"),
                **_curve_fields(r),
            }
            item.update(_z_fields(r))
            roads_out.append(item)
    else:
        rb = s.get("roads") if isinstance(s.get("roads"), dict) else {}
        for i, r in enumerate(rb.get("roads") or []):
            if not isinstance(r, dict):
                continue
            prefab = str(r.get("prefab", ""))
            st, en = r.get("start") or {}, r.get("end") or {}
            item = {
                "id": f"road:{i}", "prefab": prefab, "class": _class_guess(prefab),
                "start": {"x": st.get("x"), "z": st.get("z")},
                "end": {"x": en.get("x"), "z": en.get("z")},
                "length": r.get("length"),
                "geometry_fidelity": GEOMETRY_FIDELITY_ENDPOINTS_ONLY,
                "road_centerline_geometry": GEOMETRY_FIDELITY_ENDPOINTS_ONLY,
            }
            item.update(_z_fields(r))
            roads_out.append(item)

    # road graph → legacy edges/nodes
    edges_out = []
    nodes_out = []
    if isinstance(rg.get("roads"), list):
        for i, r in enumerate(rg["roads"]):
            if not isinstance(r, dict):
                continue
            prefab = str(r.get("prefab", ""))
            road_ref = r.get("road") or {}
            rid = f"road:{road_ref.get('index')}:{road_ref.get('version')}" if road_ref else f"e{i}"
            st, en = r.get("start") or {}, r.get("end") or {}
            edge = {
                "id": rid, "prefab": prefab, "class": _class_guess(prefab),
                "from": f"n{r.get('startNode')}", "to": f"n{r.get('endNode')}",
                "start": {"x": st.get("x"), "z": st.get("z"), "y": st.get("y")},
                "end": {"x": en.get("x"), "z": en.get("z"), "y": en.get("y")},
                "length": r.get("length"), "length_m": r.get("length"),
                "flowPercent": r.get("flowPercent"), "volume": r.get("volume"),
                "part_of_building": r.get("partOfBuilding") is True,
                "ramp": ("ramp" in prefab.lower() or "匝道" in prefab),
                "oneway": any(word in prefab.lower() for word in ("oneway", "one-way", "单行")),
                "opening": ("ramp" in prefab.lower() or "匝道" in prefab),
                **({"native": r["native"]} if isinstance(r.get("native"), bool) else {}),  # 旧桥不返回，按未知处理
                **_curve_fields(r),
            }
            edge.update(_z_fields(r))
            edges_out.append(edge)
        for j, n in enumerate(rg.get("junctions") or []):
            if not isinstance(n, dict):
                continue
            node_ref = n.get("node") or {}
            pos = n.get("position") or {}
            nid = f"n{node_ref.get('index', j)}"
            nodes_out.append({
                "id": nid, "x": pos.get("x"), "y": pos.get("y"), "z": pos.get("z"),
                "signalized": bool(n.get("trafficLights")),
                "roundabout": bool(n.get("roundabout")),
                "external": bool(n.get("outsideConnection")),
                "gateway": bool(n.get("outsideConnection")),
                "roadsConnected": n.get("roadsConnected"),
                "segmentsConnected": n.get("segmentsConnected"),
            })

    traffic = s.get("traffic") if isinstance(s.get("traffic"), dict) else {}
    # map traffic flow onto edge ids (worstRoads road refs / road_graph flowPercent)
    traffic_edges = []
    queues = _queue_meters(s)
    for e in edges_out:
        row = {}
        if isinstance(e.get("flowPercent"), (int, float)):
            row = {"flow_percent": e["flowPercent"], "volume": e.get("volume"),
                   "congestion_proxy": round(max(0.0, 100.0 - float(e["flowPercent"])) / 100.0, 3)}
        if e["id"] in queues:
            row.update(queue_m=queues[e["id"]], queue_single_frame=True)
        if row:
            traffic_edges.append({"id": e["id"], **row})

    # gridmaps summary (direct observational evidence)
    gm_summary = _gridmap_summary(s)

    # Strict allowlist: unknown supplemental top-level keys (e.g. "education") must never
    # leak into the normalized view and be mistaken for source-aligned blind-field evidence.
    clean_source = {k: s[k] for k in SOURCE_TOP_KEYS if k in s and k not in NOT_AUDITED_BLOCKS}
    view = dict(clean_source)
    for mk in SNAPSHOT_METADATA_KEYS:
        if mk in s:
            view[mk] = s[mk]
    view.update({
        "_source_aligned": True,
        "_source": clean_source,
        "geometry_fidelity": top_fidelity,
        "road_centerline_geometry": top_fidelity,
        "city": city,
        "city_name": city_name,
        "state": state,
        "finance": finance,
        "budget": budget,
        "demand": legacy_demand,
        "demand_raw": demand,
        "electricity": electricity,
        "utilities": utilities,
        "labor": labor,
        "demographics": demographics,
        "production": prod,
        "supply_chain": supply_chain,
        "receptors": receptors,
        "facilities": facilities,
        "buildings": buildings_legacy,
        "transit_lines": lines,
        "transit_stops": stops,
        "lines": lines,
        "stops": stops,
        "gridmaps_summary": gm_summary,
        "garbage_accumulation_rate": garbage.get("accumulationRate"),
        "production_resources": resources,
        "micro": {
            "unemployment_pct": labor.get("unemploymentRate"),
            "import_dependence_pct": round(100.0 * max([i["import_share"] for i in imports], default=0.0), 1),
        },
        "infrastructure": {
            "ring_expressway": None,
            "underground_arterial": None,
            "underground_or_elevated_arterial": None,
            "high_voltage_ring": None,
            "substations": None,
            "rail_skeleton": bool(any(any(k in str(ln.get("type", "")).lower() for k in ("metro", "subway", "train", "rail", "地铁", "轻轨")) for ln in lines)) if lines else None,
            "pr_parking": None,
        },
    })
    # Carefully scope legacy `services` to emergency facilities only (avoid clobbering raw source for callers)
    # Raw source block remains at view["_source"]["services"]; legacy audit helpers read view["services"].
    view["services"] = {}
    _map_buildings(view, bld_block, s)  # 建筑清单完整时补上服务设施、建成用地和市中心
    if terrain_view:
        view["terrain"] = terrain_view
        view["grid"] = grid_view
    if roads_out:
        view["roads"] = roads_out
    # derived highway openings from ramp-prefab edges (indirect; exact ramp flag remains blind)
    openings_out = []
    for i, e in enumerate(edges_out):
        if e.get("ramp") or e.get("opening"):
            st, en = e.get("start") or {}, e.get("end") or {}
            if st.get("x") is not None and en.get("x") is not None:
                pts = e.get("points")
                mid = pts[len(pts) // 2] if pts and len(pts) > 2 else [(st["x"] + en["x"]) / 2.0, (st["z"] + en["z"]) / 2.0]
                openings_out.append({
                    "id": e.get("id", f"o{i}"), "x": mid[0], "z": mid[1],
                    "class": e.get("class", "expressway"), "corridor": e.get("prefab", "default"),
                    "geometry_fidelity": e["geometry_fidelity"],
                    "derived_from": "curve_midpoint" if pts else "endpoint_chord_midpoint",
                    "curve_geometry_verified": bool(pts),
                })
    if openings_out:
        view["highway_openings"] = openings_out
    if traffic:
        view["traffic"] = dict(traffic, edges=traffic_edges)
    if edges_out:
        view["road_graph"] = {"edges": edges_out, "nodes": nodes_out, "traffic": traffic_edges}
        view["edges"] = edges_out
        view["nodes"] = nodes_out
    # preserve legacy expected top-level keys for audit_multimodal_transit
    if lines:
        view["lines"] = lines
    if stops:
        view["stops"] = stops
    # statistics dict → expose flat current values for convenience
    stats = s.get("statistics")
    if isinstance(stats, dict):
        flat_stats = {}
        for k, v in stats.items():
            if isinstance(v, dict) and "current" in v:
                flat_stats[k] = v.get("current")
        view["statistics_current"] = flat_stats
        if "CrimeRate" in flat_stats:
            view["crime_rate"] = flat_stats["CrimeRate"]
    # derived noise sources from road segments (indirect; actual noise grid is direct via gridmaps)
    noise_sources = []
    for e in edges_out:
        if e.get("class") in ("expressway", "arterial"):
            st, en = e.get("start") or {}, e.get("end") or {}
            if all(isinstance(p.get(k), (int, float)) for p in (st, en) for k in ("x", "z")):
                if e.get("points"):
                    noise_sources.append({"id": e["id"], "kind": e["class"], "x": st["x"], "z": st["z"],
                                          "points": e["points"], "geometry_fidelity": e["geometry_fidelity"],
                                          "derived_from": "road_curve", "curve_geometry_verified": True})
                    continue
                noise_sources.append({"id": e["id"], "kind": e["class"], "x": st["x"], "z": st["z"],
                                      "x2": en["x"], "z2": en["z"],
                                      "geometry_fidelity": GEOMETRY_FIDELITY_ENDPOINTS_ONLY,
                                      "derived_from": "road_endpoints_chord",
                                      "curve_geometry_verified": False,
                                      "note": "endpoint chord only; do not use as true curve geometry green"})
    if noise_sources:
        view["noise_sources"] = noise_sources
    city_facts.apply(view, s)  # 对过表的分区改用在役能力，覆盖上面的扣减结果
    for key, lost in destroyed.items():
        if lost is None:
            _withhold_capacity(view, key)
    _flag_water_outages(view, s)
    _flag_game_icons(view, s)
    city_facts.flag_safety(view, s)
    city_facts.flag_readings(view, s)
    city_facts.flag_bridge_readings(view, s)
    return view


# 几何覆盖用的市政设施：按预制体名认。瞭望塔（FirewatchTower）不是消防站。
EMERGENCY_STATIONS = (
    ("fire", r"fire ?(house|station|headquarters)"), ("police", r"police ?(station|headquarters)"),
    ("healthcare", r"clinic|hospital"), ("garbage", r"landfill|incinerat|recycling"),
)
# 有业主的建筑当作用地的代理：快照没有分区多边形，只有建筑位置和地块进深。
SITE_KINDS = ("residential", "commercial", "office", "industrial")


def _map_buildings(view: dict[str, Any], block: Any, snapshot: Any) -> None:
    """从建筑清单补上服务设施、建成用地和市中心。清单截断时什么都不补：漏掉的设施会被说成没有。

    挂着已毁图标的设施不算在用，只记数量。
    """
    rows = block.get("buildings") if isinstance(block, dict) else None
    if not isinstance(rows, list):
        return
    total, returned = block.get("totalMatches"), block.get("returned")
    if _finite_num(total) and _finite_num(returned) and returned < total:
        return
    stations: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in EMERGENCY_STATIONS}
    lost: Counter = Counter()
    wrecked_rows = [r for r in _notification_rows(snapshot) if "Destroyed" in str(r.get("type"))]
    wrecked = {(t.get("index"), t.get("version")) for r in wrecked_rows
               if isinstance(t := r.get("target"), dict) and t.get("index") is not None}
    notices = snapshot.get("notifications") if isinstance(snapshot, dict) else None
    counts = notices.get("countsByType") if isinstance(notices, dict) else None
    if isinstance(counts, dict):  # 清单截断时对不上号的已毁对象
        total = sum(n for kind, n in counts.items() if "Destroyed" in str(kind) and _finite_num(n))
        if total > len(wrecked_rows):
            view["wrecked_unlisted"] = int(total - len(wrecked_rows))
    sites: list[dict[str, Any]] = []
    for i, b in enumerate(rows):
        pos = b.get("position") if isinstance(b, dict) else None
        if not isinstance(pos, dict) or not _finite_num(pos.get("x")) or not _finite_num(pos.get("z")):
            continue
        name = _hint_prefab(b.get("prefab"))
        ref = b.get("entity") if isinstance(b.get("entity"), dict) else {}
        for service, pattern in EMERGENCY_STATIONS:
            if not re.search(pattern, name):
                continue
            if (ref.get("index"), ref.get("version")) in wrecked:
                lost[service] += 1
            else:
                stations[service].append({"x": pos["x"], "z": pos["z"], "prefab": b.get("prefab")})
        kind = b.get("kind") or next((k for k in SITE_KINDS if k in name), None)
        if kind in SITE_KINDS:
            lot = b.get("lotMeters") if isinstance(b.get("lotMeters"), dict) else {}
            depth = lot.get("depth") if _finite_num(lot.get("depth")) else 32.0
            # 建筑中心到门前道路中线：半个进深加半条路宽。
            sites.append({"id": f"bld{i}", "x": pos["x"], "z": pos["z"], "kind": kind, "reach_m": depth / 2.0 + 20.0})
    view["services"] = {name: {"stations": found, "destroyed": lost[name]} for name, found in stations.items()}
    view["built_sites"] = sites
    core = [s for s in sites if s["kind"] != "industrial"]
    if core:  # 同道路体检原有的兜底口径（全部分区的中心取平均）
        view["city_center_m"] = [sum(s["x"] for s in core) / len(core), sum(s["z"] for s in core) / len(core)]
        view["city_center_basis"] = "住宅、商业和办公建筑的平均位置（不含工业）"


# 游戏告警图标类型名 -> (类别, 名称, 级别, 处置)。按顺序取第一个命中；None 表示不是问题（升级中）。
# 都是提醒级：缺水、污水倒灌的红灯由 _flag_water_outages 判，电力红灯看实供与需求。
ICON_GROUPS: tuple[tuple[str, tuple[str, str, str, str] | None], ...] = (
    (r"level+ing", None),
    (r"destroyed|damage|collapsed|abandoned|condemned", ("WRECKED", "毁损或弃置", "medium", "查灾害、污染、断供、租金后重建或拆除")),
    (r"not connected|disconnected", ("NOT_CONNECTED", "管线或电线未接", "medium", "选中该设施补接电线、水管或排污管")),
    # 名字里带 water 的污染图标（脏水）不是缺水。
    (r"dirty|pollut", ("POLLUTION", "污染", "medium", "按污染介质找污染源，水源受污染时泵站改址或换水源")),
    (r"resource.*connect|connection.*resource", ("RESOURCE_NOT_CONNECTED", "资源未连接", "medium", "给开采区或海上设施接资源输送连接")),
    (r"pathfind", ("PATHFIND_FAILED", "寻路失败", "medium", "查断路、单行方向和出入口")),
    (r"gate", ("GATE", "闸机问题", "medium", "核对闸机与进出通道")),
    (r"no .*(access|track|route|waterway)", ("NO_ACCESS", "缺道路、轨道或航道接入", "medium", "给该设施接上对应的路、轨或航道")),
    (r"fuel", ("NO_FUEL", "缺燃料", "medium", "核对本地开采、货运道路和外联")),
    (r"electric|power|battery", ("NO_POWER", "缺电", "high", "核对线路、变电站和发电能力")),
    (r"water|sewage", ("NO_WATER", "缺水或污水不通", "high", "核对供排水能力和管网接通")),
    (r"full", ("FACILITY_FULL", "设施已满", "medium", "扩容或补建同类设施")),
    (r"ambulance|hearse", ("WAITING_TRANSPORT", "等救护车或灵车", "medium", "补车辆和设施，核对道路可达")),
    (r"fire", ("FIRE", "建筑着火", "medium", "核对消防覆盖和消防车到达路径")),
    (r"accident", ("ACCIDENT", "交通事故", "medium", "查事故路段的路况和养护覆盖")),
    (r"crime", ("CRIME", "犯罪现场", "medium", "核对警力覆盖和出警路径")),
    (r"no input|missing.*resource", ("NO_INPUTS", "买原料运费过高", "medium", "图标表示单位运费超过 5，不等于没库存；就近补同类原料产地，或接铁路、港口货运")),
    (r"no customer", ("NO_CUSTOMERS", "缺客户", "medium", "核对商业过量、客源和可达性")),
    (r"worker", ("NO_WORKERS", "缺工人", "medium", "核对学历结构和通勤")),
    (r"no vehicle", ("NO_VEHICLES", "缺车辆", "medium", "核对车场车辆数和服务预算")),
    (r"garbage", ("GARBAGE", "垃圾堆积", "medium", "核对垃圾车数量、到达路径和处理能力")),
    (r"rent", ("HIGH_RENT", "租金过高", "medium", "增加同档住房或用地供给")),
    (r"maintenance", ("LOW_MAINTENANCE", "缺养护", "medium", "核对道路养护站覆盖和预算")),
    (r"traffic|bottleneck", ("TRAFFIC", "拥堵或瓶颈", "medium", "按治堵流程定位")),
)
ICON_OTHER = ("OTHER", "未归类告警", "medium", "在游戏里点开图标核对")
# 已经由红灯报过的图标不再重复列。
_ICON_REPORTED = {"Water Notification": "WATER_SERVICE_GAP", "Sewage Notification": "SEWAGE_BACKUP",
                  "Water Not Enough Production Notification": "WATER_SERVICE_GAP"}


def _flag_game_icons(view: dict[str, Any], snapshot: Any) -> None:
    """游戏自己挂的告警图标按类别合并成体检结论，每类一条，带数量、对象和位置。"""
    block = snapshot.get("notifications")
    rows = _notification_rows(snapshot)
    counts = block.get("countsByType") if isinstance(block, dict) else None
    if not isinstance(counts, dict):
        if not isinstance(block, dict) or not isinstance(block.get("notifications"), list):
            view.setdefault("bridge_advisories", []).append(
                ("GAME_ICONS_UNCHECKED", "快照没有告警图标清单，缺电缺水、未接线等图标没有检查", "在游戏画面里逐类查看告警图标"))
            return
        counts = Counter(str(r.get("type")) for r in rows)
    findings = view.setdefault("bridge_findings", [])
    reported = {f["code"] for f in findings}
    groups: dict[tuple[str, str, str, str], dict[str, int]] = {}
    for kind, number in counts.items():
        if not _finite_num(number) or number <= 0 or _ICON_REPORTED.get(kind) in reported:
            continue
        text = str(kind).lower()
        group = next((g for pattern, g in ICON_GROUPS if re.search(pattern, text)), ICON_OTHER)
        # 垃圾图标就是“超过告警线的建筑”；对过表的垃圾读数已经在判同一个数。
        if group is not None and not (group[0] == "GARBAGE" and "garbage_backlog" in view):
            groups.setdefault(group, {})[str(kind)] = int(number)
    for (code, label, severity, fix), types in groups.items():
        mine = [r for r in rows if str(r.get("type")) in types]
        targets = Counter(str((r.get("target") or {}).get("prefab") or "") for r in mine)
        targets.pop("", None)
        places = [[round(loc["x"]), round(loc["z"])] for loc in (r.get("location") for r in mine)
                  if isinstance(loc, dict) and _finite_num(loc.get("x")) and _finite_num(loc.get("z"))]
        total = sum(types.values())
        names = "、".join(f"{name} {count}" for name, count in types.items())
        common = "、".join(name for name, _ in targets.most_common(3))
        detail = f"游戏告警图标“{label}” {total} 个（{names}）"
        detail += f"；对象 {common}" if common else ""
        detail += f"；位置如 {'、'.join(f'({x},{z})' for x, z in places[:3])}" if places else ""
        detail += "；清单截断，位置不全" if len(mine) < total else ""
        findings.append({"code": f"GAME_ICON_{code}", "severity": severity, "detail": detail,
                         "entities": {"count": total, "types": types, "targets": dict(targets.most_common(5)),
                                      "positions": places[:10]}, "fix": fix})


def _class_guess(prefab: str) -> str:
    p = str(prefab or "").lower()
    if any(k in p for k in ("expressway", "freeway", "highway", "motorway", "ramp", "快速路", "高速")):
        return "expressway"
    if any(k in p for k in ("arterial", "large road", "large_road", "main", "primary", "大型道路", "主干")):
        return "arterial"
    if any(k in p for k in ("collector", "medium road", "medium_road", "secondary", "中型道路", "次干")):
        return "collector"
    if any(k in p for k in ("local", "small road", "small_road", "street", "alley", "小型道路", "支路")):
        return "local"
    return "unknown"


def render_view(data: dict[str, Any]) -> dict[str, Any]:
    """Return render_planning_map.py input view for either legacy or source-aligned snapshots."""
    if not is_source_aligned(data):
        return data
    v = normalize_snapshot(data)
    s = data
    terrain = s.get("terrain") or {}
    tview = v.get("terrain") or {}
    bounds = None
    if tview:
        bounds = {"x0": tview["x0"], "z0": tview["z0"],
                  "x1": tview["x0"] + len(tview["elevation"][0]) * tview["cell_m"],
                  "z1": tview["z0"] + len(tview["elevation"]) * tview["cell_m"]}
    roads = []
    for r in v.get("roads") or []:
        st, en = r.get("start") or {}, r.get("end") or {}
        pts = r.get("points") or [[st.get("x"), st.get("z")], [en.get("x"), en.get("z")]]
        if all(p[0] is not None and p[1] is not None for p in pts):
            roads.append({
                "id": r.get("id"), "prefab": r.get("prefab"), "class": r.get("class"), "points": pts,
                "geometry_fidelity": r.get("geometry_fidelity", GEOMETRY_FIDELITY_ENDPOINTS_ONLY),
                "road_centerline_geometry": r.get("road_centerline_geometry", GEOMETRY_FIDELITY_ENDPOINTS_ONLY),
                "start": r.get("start"), "end": r.get("end"),
                "z_offset_m": r.get("z_offset_m"), "nearest_z_layer": r.get("nearest_z_layer"),
                "z_layer": r.get("z_layer"), "z_within_tolerance": r.get("z_within_tolerance"),
                "z_status": r.get("z_status"),
            })
    zones = []
    # source zoning has no polygons; keep empty (never invent)
    transit_stops = []
    for st in v.get("transit_stops") or []:
        transit_stops.append({"type": st.get("type"), "name": st.get("name"), "x": st.get("x"), "z": st.get("z")})
    transit_lines = []
    stop_idx = {}
    for st in (s.get("transit_stops") or {}).get("stops", []) if isinstance(s.get("transit_stops"), dict) else []:
        ent = st.get("entity") or {}
        if ent:
            stop_idx[(ent.get("index"), ent.get("version"))] = st.get("position")
    for ln in (s.get("transit_lines") or {}).get("lines", []) if isinstance(s.get("transit_lines"), dict) else []:
        pts = []
        for sl in ln.get("stopList") or []:
            stop = sl.get("stop") or {}
            pos = stop_idx.get((stop.get("index"), stop.get("version")))
            if pos:
                pts.append([pos.get("x"), pos.get("z")])
        if len(pts) >= 2:
            transit_lines.append({"type": ln.get("type"), "name": ln.get("name"), "points": pts})
    # congestion points from bottlenecks (direct)
    congestion = []
    for b in ((s.get("traffic") or {}).get("bottlenecks") or {}).get("items", []) if isinstance(s.get("traffic"), dict) else []:
        pos = b.get("position") or {}
        if "x" in pos and "z" in pos:
            congestion.append({"x": pos.get("x"), "z": pos.get("z"), "severity": "high",
                               "label": f"bottleneck lanes={b.get('lanes')}"})
    return {
        "city": v.get("city", {}).get("name", "新港"),
        "bounds": bounds,
        "terrain": tview,
        "roads": roads,
        "zones": zones,
        "pollution_sources": [],
        "congestion_points": congestion,
        "transit": {"lines": transit_lines, "stops": transit_stops},
        "annotations": [],
        "geometry_fidelity": v["geometry_fidelity"],
        "road_centerline_geometry": v["geometry_fidelity"],
        "geometry_note": (None if v["geometry_fidelity"] == GEOMETRY_FIDELITY_OBSERVED else
                          "source-aligned roads only expose start/end (Bezier a/d); drawn as endpoint chords, "
                          "true curve geometry is UNOBSERVABLE"),
    }
