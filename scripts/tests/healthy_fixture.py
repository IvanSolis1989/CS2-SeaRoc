#!/usr/bin/env python3
"""健康源码对齐快照构造器（仅合成测试夹具，不含任何真实存档数据）。

基准负例是 ``fixtures/source_aligned_sample.json``：它 schema/coverage 合法，但保留了
``severity=critical`` 的专项红灯，用于断言 ``non_forecast_critical>0`` / ``city_health_ok=false``。

本模块在基准样本之上做 **域内修正**（改业务数据本身，而不是删 issues、改 severity 或改断言），
把 critical 逐条消掉，得到可走“合法放行”路径的健康样本：

1. 预算/现金类
   - 基准：``budget.totalIncome=46000``、``budget.totalExpenses=52000`` → OPEX 113%
     → ``city_growth.OPEX_EXCEEDS_INCOME``(critical, >100%) 与
     ``audit_city_systems.FINITE_OPEX_RATIO_HIGH``(critical, >100%)。
   - 修正依据（即 issue 自带 action/fix：“削减服务预算或提高税基”）：
     提高各税种与费用收入、精简 ServiceUpkeep/Education/Healthcare/FirePolice/LoanInterest 支出，
     使 ``totalExpenses/totalIncome = 44000/63000 ≈ 69.8% ≤ 85%``，且 ``balance>0``
     （不再有破产倒计时 BANKRUPTCY_RISK）。``income{}`` / ``expenses{}`` 分项之和与
     ``totalIncome`` / ``totalExpenses`` 保持自洽；维护费（RoadMaintenance+ServiceUpkeep=20000）
     占收入 31.7% ≤ 35%，不触发 MAINTENANCE 类告警。
2. 支路直连快速路类
   - 基准：``road_graph.roads[108]``（Small Road / 支路）终点 ``n7`` 与 ``Highway Ramp``
     （快速路匝道）共节点 → ``audit_road_hierarchy.LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY``(critical)。
   - 修正依据（即 issue 自带 fix：“取消该接口；支路只接次干路，快速路仅通过立交匝道接主干路”）：
     把该支路终点从匝道节点 ``n7`` 改接到主干路信号灯交叉口 ``n4``（Large Road），
     支路不再接入快速路节点；``roads.roads`` 同步改写并保持 ``roadsMatched == len(roads)``，
     ``junctions`` 的 ``roadsConnected``/``segmentsConnected`` 同步为 n7:3→2、n4:2→3。
3. 15 分钟生活圈服务覆盖类
   - 基准：bus_stop 仅 4/6 → ``check_service_coverage`` critical_services 非空、``health_ok=false``。
   - 修正依据（域内补充合成设施，不改断言/不删 issue）：
     在既有住宅需求点（6 个 residential building）周边补充建筑 prefab
     ``Small Park``，并补 1 个
     ``transit_stops`` 公交站；合计使默认必查服务全部 ``status=ok``、
     ``critical_services=[]``、``warn_services=[]``、``health_ok=true``。
4. 电力实供类
   - 基准：需求 140、实供 138，即使当期生产 190，仍存在欠供。
   - 修正：合成健康对照的实供填 140，与需求一致，保留原负样本。

健康样本仍必须满足：full coverage + 健康时序 + 逐项人工确认全部当前盲区
（含运行期注入的 ``road_centerline_geometry``）之后，才允许 ``build_allowed=true``。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"
BASE_SAMPLE = FIXTURES / "source_aligned_sample.json"

#: 基准负例的 critical（健康样本必须逐条域内消除）
BASELINE_CRITICALS = (
    "OPEX_EXCEEDS_INCOME",
    "FINITE_OPEX_RATIO_HIGH",
    "LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY",
    "UTILITY_ELECTRICITY_CRITICAL",
)

# 域内修正 1：预算（收入提高 + 服务预算精简），分项之和必须等于合计
HEALTHY_BUDGET_INCOME = {
    "TaxResidential": 22000,
    "TaxCommercial": 12000,
    "TaxIndustrial": 7000,
    "TaxOffice": 6000,
    "Fees": 16000,
}
HEALTHY_BUDGET_EXPENSES = {
    "RoadMaintenance": 8000,
    "ServiceUpkeep": 12000,
    "Garbage": 4000,
    "Education": 7000,
    "Healthcare": 5000,
    "FirePolice": 5000,
    "LoanInterest": 3000,
}

# 域内修正 2：支路 108 取消与快速路匝道节点 n7 的接口，改接主干路节点 n4
REROUTED_ROAD_INDEX = 108
REROUTED_FROM_NODE = 7
REROUTED_TO_NODE = 4
REROUTED_END = {"x": 0, "y": 110.0, "z": 320}
REROUTED_LENGTH = 320.0


def load_base_sample() -> dict:
    """负例样本：schema/coverage 合法，但保留 3 个 critical。"""
    return json.loads(BASE_SAMPLE.read_text(encoding="utf-8"))


def _fix_budget(data: dict) -> None:
    budget = data["budget"]
    income_total = sum(HEALTHY_BUDGET_INCOME.values())
    expense_total = sum(HEALTHY_BUDGET_EXPENSES.values())
    budget["income"] = dict(HEALTHY_BUDGET_INCOME)
    budget["expenses"] = dict(HEALTHY_BUDGET_EXPENSES)
    budget["totalIncome"] = income_total
    budget["totalExpenses"] = expense_total
    budget["totalTaxIncome"] = (income_total
                                - HEALTHY_BUDGET_INCOME["Fees"])
    budget["balance"] = income_total - expense_total
    budget["moneyDelta"] = income_total - expense_total
    budget["note"] = ("hourly-updated monthly rates; expense values are positive costs; "
                      "healthy variant: opex ratio 69.8% <= 85%, balance > 0")


def _fix_local_road_off_expressway_node(data: dict) -> None:
    """取消支路 108 与快速路匝道节点 n7 的接口（改接主干路节点 n4）。"""
    graph = data["road_graph"]
    touched = 0
    for road in graph["roads"]:
        if int(road["road"]["index"]) != REROUTED_ROAD_INDEX:
            continue
        assert int(road["startNode"]) == 1 or int(road["endNode"]) == REROUTED_FROM_NODE, road
        if int(road["endNode"]) == REROUTED_FROM_NODE:
            road["endNode"] = REROUTED_TO_NODE
            road["end"] = dict(REROUTED_END)
        else:
            road["startNode"] = REROUTED_TO_NODE
            road["start"] = dict(REROUTED_END)
        road["length"] = REROUTED_LENGTH
        touched += 1
    assert touched == 1, f"expected exactly one road {REROUTED_ROAD_INDEX}, got {touched}"

    for road in data["roads"]["roads"]:
        if int(road["entity"]["index"]) != REROUTED_ROAD_INDEX:
            continue
        road["end"] = {"x": REROUTED_END["x"], "z": REROUTED_END["z"]}
        road["length"] = REROUTED_LENGTH
        touched += 1
    assert touched == 2, f"roads.roads mirror missing, touched={touched}"

    for junction in graph["junctions"]:
        idx = int(junction["node"]["index"])
        if idx == REROUTED_FROM_NODE:
            junction["roadsConnected"] = 2
            junction["segmentsConnected"] = 2
        elif idx == REROUTED_TO_NODE:
            junction["roadsConnected"] = 3
            junction["segmentsConnected"] = 3


# 域内修正 3：补齐默认必查服务覆盖（设施来自建筑 prefab 与 transit_stops，需求点即现有住宅建筑）
HEALTHY_FACILITY_BUILDINGS = (
    (315, "Small Park", -240, 120),     # small_park 半径 300 补齐原小公园仅 4/6 的缺口
)
HEALTHY_BUS_STOP = {
    "entity": {"index": 505, "version": 1},
    "type": "Bus",
    "passenger": True,
    "cargo": False,
    "outsideConnection": False,
    "name": "健康样本补充公交站",
    "prefab": "Bus Stop",
    "position": {"x": -240, "y": 100, "z": 120},
    "station": None,
    "road": None,
    "active": True,
    "lines": [],
}


def _add_healthy_facilities(data: dict) -> None:
    """补充合成设施（建筑 prefab + transit stop），让默认必查服务全部健康。"""
    bld_block = data.get("buildings")
    buildings = bld_block.get("buildings") if isinstance(bld_block, dict) else None
    assert isinstance(buildings, list), "base fixture buildings block missing"
    existing_indices = {int(b.get("entity", {}).get("index", -1)) for b in buildings}
    for idx, prefab, x, z in HEALTHY_FACILITY_BUILDINGS:
        assert idx not in existing_indices, f"duplicate synthetic building index {idx}"
        buildings.append({
            "entity": {"index": idx, "version": 1},
            "prefab": prefab,
            "isSubBuilding": False,
            "position": {"x": x, "y": 100.0, "z": z},
        })
    bld_block["totalMatches"] = len(buildings)
    bld_block["returned"] = len(buildings)

    stops_block = data.get("transit_stops")
    stops = stops_block.get("stops") if isinstance(stops_block, dict) else None
    assert isinstance(stops, list), "base fixture transit_stops block missing"
    stops.append(copy.deepcopy(HEALTHY_BUS_STOP))
    stops_block["totalMatches"] = len(stops)
    stops_block["returned"] = len(stops)


def build_healthy_snapshot() -> dict:
    """Return a full-coverage source-aligned snapshot with the baseline criticals fixed."""
    data = copy.deepcopy(load_base_sample())
    _fix_budget(data)
    _fix_local_road_off_expressway_node(data)
    _add_healthy_facilities(data)
    electricity = data["services"]["electricity"]
    electricity["fulfilledConsumption"] = electricity["consumption"]
    # 基准样本带 2 处瓶颈，体检按读数判异常；健康样本须是没有瓶颈的城市。
    data["traffic"]["bottlenecks"] = {"count": 0, "lanes": 0, "items": []}
    data["source"] = (str(data.get("source", "")) +
                      " | healthy_variant: budget OPEX 69.8% + local road 108 rerouted off ramp node n7"
                      " + synthetic service facilities (small park/bus stop) + electricity demand met"
                      " + no traffic bottlenecks")
    return data


if __name__ == "__main__":  # pragma: no cover - manual inspection helper
    out = Path(__file__).with_name("fixtures") / "source_aligned_healthy_preview.json"
    out.write_text(json.dumps(build_healthy_snapshot(), ensure_ascii=False), encoding="utf-8")
    print(out)
