#!/usr/bin/env python3
"""gap_fill.py — 全城体检有严重问题时，判断哪些缺口可以先补建。

只说明哪些设施补得上：每张补缺口工单仍要市长批准，build_allowed 不因此变绿，划区照旧被拒。
路网红灯另列 traffic_fix：治堵单同样由市长逐单批准，否则它会被自己要消除的红灯拦住。
每个严重项要么映射到设施类别，要么属于治堵，要么写明为什么补建解决不了；都没登记的按未知拦下，
新增严重项必须先在这里登记。由 run_audit.py 调用，没有命令行入口。
"""
from __future__ import annotations

from typing import Any

# 按补建先后排列：泵站、污水厂也要用电。
LIFELINES = ("electricity", "substation", "water", "sewage")

# 预制体名取自游戏 Locale.cok 的 Assets.NAME 键。大医院、大学、水坝、核电、公交枢纽不在此列，仍走会诊。
PREFABS: dict[str, tuple[str, ...]] = {
    "electricity": ("WindTurbine01", "WindTurbine02", "WindTurbine03", "SolarPowerStation01", "GeothermalPowerPlant01",
                    "GasPowerPlant01", "SmallCoalPowerPlant01", "CoalPowerPlant01"),
    "substation": ("TransformerStation01", "TransformerStation02"),
    "water": ("WaterPumpingStation01", "GroundwaterPumpingStation01", "WaterTower01", "WaterTower02", "WaterTower03"),
    "sewage": ("SewageOutlet01", "WastewaterTreatmentPlant01"),
    "garbage": ("Landfill01", "IncinerationPlant01", "RecyclingCenter01"),
    "primary_school": ("ElementarySchool01", "ElementarySchool02", "ElementarySchool03"),
    "middle_school": ("HighSchool01", "HighSchool02", "HighSchool03"),
    "clinic": ("MedicalClinic01", "MedicalClinic02"),
    "small_park": tuple(f"CityPark{i:02d}" for i in range(1, 12)),
    "bus_stop": ("NA_BusStop01", "NA_BusStop02", "EU_BusStop01", "EU_BusStop02", "BusDepot01"),
}

# 这项登记只说覆盖不足，缺哪类服务由登记人写成 METRIC:类别。
COVERAGE = "manual:service_actual_coverage_capacity"
COVERAGE_SERVICES = ("clinic", "primary_school", "middle_school", "small_park", "bus_stop")

# 键是体检代码；同一代码要按学段、服务区分时写成“代码:学段”，见 key_of。
FILLABLE: dict[str, tuple[str, ...]] = {
    "UTILITY_ELECTRICITY_CRITICAL": ("electricity",), "ELECTRICITY_WINTER_SHORTAGE": ("electricity",),
    "SOLAR_CLOUDY_WINTER_SHORTFALL": ("electricity",), "power_reserve_pct": ("electricity",),
    "SUBSTATION_PRESSURE": ("substation",), "SUBSTATION_CAPACITY_SHORTAGE": ("substation",),
    "UTILITY_WATER_CRITICAL": ("water",), "WATER_SERVICE_GAP": ("water",), "water_reserve_pct": ("water",),
    "UTILITY_SEWAGE_CRITICAL": ("sewage",), "SEWAGE_BACKUP": ("sewage",),
    "UTILITY_GARBAGE_CRITICAL": ("garbage",), "GARBAGE_OVERFLOW_SECONDARY_POLLUTION": ("garbage",),
    "GARBAGE_UNCOLLECTED": ("garbage",), "garbage_load_pct": ("garbage",),
    "EDUCATION_SEAT_SHORTAGE:elementary": ("primary_school",), "elementary_saturation_pct": ("primary_school",),
    "EDUCATION_CAPACITY_OVERFLOW:elementary": ("primary_school",),
    "EDUCATION_CAPACITY_OVERFLOW:high_school": ("middle_school",),
    "SERVICE_COVERAGE_LOW:Education": ("primary_school",), "SERVICE_COVERAGE_LOW:Healthcare": ("clinic",),
    "service:primary_school": ("primary_school",), "service:middle_school": ("middle_school",),
    "service:clinic": ("clinic",), "service:small_park": ("small_park",),
    "service:bus_stop": ("bus_stop",), "service:bus_stop_500": ("bus_stop",),
    # 人看面板后用 --manual-check-abnormal 登记的缺口
    "manual:education_capacity_enrollment": ("primary_school", "middle_school"),
    **{f"manual:education_capacity_enrollment:{s}": (s,) for s in ("primary_school", "middle_school")},
    "manual:garbage_processing_backlog": ("garbage",), "manual:winter_peak_solar_split": ("electricity",),
    "manual:substation_loads_hv_ring_40mw": ("substation",),
    **{f"{COVERAGE}:{s}": (s,) for s in COVERAGE_SERVICES},
}

# 按楼栋数告警，说不清是能力不够还是送不到、收不走，先查管线、车辆和道路。
CHECK_NETWORK_FIRST = {"WATER_SERVICE_GAP", "SEWAGE_BACKUP", "GARBAGE_UNCOLLECTED"}
# 冬季缺口按夜间和阴天算，光伏补不上。
NO_SOLAR = {"SOLAR_CLOUDY_WINTER_SHORTFALL", "ELECTRICITY_WINTER_SHORTAGE", "manual:winter_peak_solar_split"}

FINANCE = {"CASH_NEGATIVE", "BANKRUPTCY_RISK", "OPEX_EXCEEDS_INCOME", "FINITE_BANKRUPTCY_COUNTDOWN",
           "FINITE_OPEX_RATIO_HIGH", "cash"}
NOT_FILLABLE: dict[str, str] = {
    **dict.fromkeys(FINANCE, "财政问题靠税费、预算或贷款解决，新设施只会再加造价和维护费"),
    **dict.fromkeys(("WATER_CONTAMINATED", "WATER_PUMP_POLLUTED", "WATER_INTAKE_CONTAMINATION_RISK"),
                    "先停用或迁移受污染的取水口，或治理上游；加泵站会把脏水送得更多"),
    **dict.fromkeys(("POLLUTION_BUFFER_VIOLATION", "AQUIFER_OR_RESOURCE_POLLUTION_RISK"),
                    "污染源要迁址，涉及拆改，走市长审批"),
    "MOVING_WAVE_RISK": "人口一次进来太多，要停新增住宅、分批投放",
    "NONRENEWABLE_DEPLETION_WARNING": "矿藏不可再生，要做产业转型",
    COVERAGE: f"须指出缺哪类服务，按 METRIC:类别 重新登记；可补的类别有 {'、'.join(COVERAGE_SERVICES)}",
    **dict.fromkeys(("high_rent_pct", "land_value_index"), "要增加住房供给，也就是划区，体检不健康时不放行"),
}


# 靠修路、改路消除的红灯，值是处理方向；修哪几处由市长逐单批准。
TRAFFIC: dict[str, str] = {
    "LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY": "取消支路与快速路的直接接口，改经集散路或匝道接入",
    "SHORT_LINK_SPILLBACK_RISK": "延长路段、减少紧邻信号路口，或改单行、右进右出",
    "SINGLE_POINT_OF_FAILURE_BRIDGE": "修第二条跨河或跨线通道",
    "manual:traffic_v_c_queue_lanes_speed": "处理体检读数超线或市长认定的堵点",
}


def empty() -> dict[str, Any]:
    """写进 audit_summary.json 的字段及默认值。"""
    return {"gap_fill_allowed": False, "gap_fill": [], "gap_fill_deferred": [], "gap_fill_not_fillable": [],
            "gap_fill_blockers": [], "gap_fill_finance_check": False, "traffic_fix_allowed": False, "traffic_fix": []}


def key_of(item: dict[str, Any]) -> str:
    code = str(item.get("code") or item.get("id") or "")
    entities = item.get("entities") or {}
    part = (entities.get("level") or entities.get("service")
            if code.startswith(("EDUCATION_", "SERVICE_COVERAGE_")) else None)
    return f"{code}:{part}" if part else code


def electricity_is_network(payload: dict[str, Any]) -> bool:
    """本地发电有余仍欠供：缺的是线路、变电站或外部连接，再建电厂没有用。"""
    summary = payload.get("summary") or {}
    util = (summary.get("utilities") or {}).get("electricity") or {}
    made, wanted = util.get("capacity"), util.get("consumption")
    if made is None:
        el = summary.get("electricity") or {}
        made, wanted = el.get("generation_mw"), (el.get("current_supply") or {}).get("demand")
    # 0.95 是 city_growth_check 判定本地能力不够的负载线。
    return isinstance(made, (int, float)) and isinstance(wanted, (int, float)) and 0 < wanted < made * 0.95


def review(sources: list[dict[str, Any]], *, build_allowed: bool, mode: str | None, cash: float | None,
           blockers: list[str]) -> dict[str, Any]:
    """sources 每项：step、code、key、detail，另可带 cooldown，或用 facilities 改写默认类别。"""
    finance_check = mode == "finite"
    if build_allowed:
        return {**empty(), "gap_fill_finance_check": finance_check}
    items: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    not_fillable: list[dict[str, Any]] = []
    traffic: list[dict[str, Any]] = []
    blockers = list(blockers)
    cooling = {f for src in sources if src.get("cooldown") for f in FILLABLE.get(src["key"], ())}
    for src in sources:
        key, head = src["key"], {"step": src["step"], "code": src["code"], "key": src["key"]}  # 市长按 key 批准，分得清学段和类别
        if key in FILLABLE:
            facilities = list(src.get("facilities") or FILLABLE[key])
            # 人工登记的多半是同一个缺口；刚建过的类别仍只观察。
            left = [f for f in facilities if f not in cooling] if src["step"] == "manual" else facilities
            facilities = left or facilities
            item = {**head, "facilities": facilities,
                    "prefabs": [p for f in facilities for p in PREFABS[f]
                                if not (key in NO_SOLAR and p.startswith("Solar"))],
                    "basis": src.get("detail"),
                    "check_network_first": key in CHECK_NETWORK_FIRST or "facilities" in src}
            if src.get("cooldown") or not left:
                deferred.append({**item, "reason": "IN_COOLDOWN：刚干预过，冷却期内只观察"})
            else:
                items.append(item)
        elif key in TRAFFIC:
            traffic.append({**head, "basis": src.get("detail"), "places": src.get("places") or [], "direction": TRAFFIC[key]})
        elif key in NOT_FILLABLE:
            not_fillable.append({**head, "reason": NOT_FILLABLE[key]})
        elif src["step"] == "manual":
            category = "".join(key.split(":")[2:])
            not_fillable.append({**head, "reason": "人工认定异常，不是补一座设施能解决的" if not category
                                 else f"登记的类别 {category} 没有可直接补建的设施，走会诊"})
        else:
            blockers.append(f"GAP_FILL_UNMAPPED:{key}")

    finance_red = finance_check and any(n["code"] in FINANCE for n in not_fillable)
    lifelines = any(i["facilities"][0] in LIFELINES for i in items)
    if finance_red and (cash is None or cash <= 0):
        blockers.append("GAP_FILL_NO_CASH")  # 游戏在现金不足时也不让放
    if lifelines or finance_red:
        reason = ("FINANCE_RED：财政红灯时只补水电污" if finance_red
                  else "LIFELINES_BEFORE_SERVICES：先补水电污，新设施会加重欠供")
        deferred += [{**i, "reason": reason} for i in items if i["facilities"][0] not in LIFELINES]
        items = sorted((i for i in items if i["facilities"][0] in LIFELINES),
                       key=lambda i: LIFELINES.index(i["facilities"][0]))
    if finance_red:
        deferred += [{**item, "reason": "FINANCE_RED：财政红灯时只补水电污"} for item in traffic]
        traffic = []
    blockers = list(dict.fromkeys(blockers))
    return {"gap_fill_allowed": bool(items and not blockers), "gap_fill": items, "gap_fill_deferred": deferred,
            "gap_fill_not_fillable": not_fillable, "gap_fill_blockers": blockers,
            "gap_fill_finance_check": finance_check,
            "traffic_fix_allowed": bool(traffic and not blockers), "traffic_fix": traffic}
