"""Report observed faults and point to existing repair approvals without issuing one."""
from __future__ import annotations

from typing import Any


WATER = ("water", "buildingsWithoutWater", "Water Notification")
SEWAGE = ("water", "buildingsWithSewageBackup", "Sewage Notification")
POWER = ("electricity", "buildingsWithoutPower", "Electricity Notification")
UTILITY_FIELDS = {"no_water": WATER, "sewage_backup": SEWAGE, "no_power": POWER}
NEXT_ACTION = {
    "deadlocks": ("traffic_fix", "核对互锁路段、进出口及受影响通路，明确要修的路段"),
    "no_water": ("gap_fill", "先查缺水楼栋与管网接通，再区分送不到和供水不足"),
    "sewage_backup": ("gap_fill", "先查倒灌楼栋、污水管网和排水路径，再区分堵塞和排水能力不足"),
    "no_power": ("gap_fill", "先查缺电楼栋、电网接通和过载，再区分输配受限和供电不足"),
}


def notification_counts(response: dict[str, Any], fields: list[str]) -> tuple[dict[str, int], dict[str, Any]]:
    """Count only complete pages. Preserve identifiable positive samples from incomplete pages."""
    rows = response.get("notifications")
    total, returned = response.get("total"), response.get("returned")
    if not isinstance(rows, list):
        return {}, {}
    page_complete = (type(total) is int and type(returned) is int and total == returned == len(rows)
                     and response.get("unknownPrefabCount", 0) == 0
                     and all(isinstance(row, dict) and isinstance(row.get("type"), str)
                             and row["type"] and row["type"] != "Unknown" for row in rows))
    counts, evidence = {}, {}
    for field in fields:
        icon = UTILITY_FIELDS[field][2]
        targets, complete = {}, page_complete
        for row in rows:
            if not isinstance(row, dict) or row.get("type") != icon:
                continue
            target = row.get("target")
            if not isinstance(target, dict) or any(type(target.get(k)) is not int or target[k] <= 0 for k in ("index", "version")):
                complete = False
                continue
            targets[target["index"], target["version"]] = {"target": target, "location": row.get("location")}
        if complete:
            counts[field] = len(targets)
        evidence[field] = {"endpoint": "/city/notifications", "field": icon, "unit": "warning_icon_targets",
                           "complete": complete, "total": total, "returned": returned,
                           "count_lower_bound": None if complete or not targets else len(targets),
                           "locations_reported": list(targets.values())[:12]}
    return counts, evidence


def observed(reading: dict[str, Any]) -> dict[str, Any]:
    """Return positive signals even when another required field was unreadable."""
    result = {}
    for field, (channel, direction) in NEXT_ACTION.items():
        value = reading.get(field)
        source = reading["incident_sources"].get(field, {})
        lower_bound = source.get("count_lower_bound")
        known = type(value) is int and value > 0
        if not known and lower_bound is None:
            continue
        result[field] = {
            "count": value if known else None, **({"count_lower_bound": lower_bound} if not known else {}),
            "state_frame": reading["frame"], "game_time": reading.get("game_time"),
            "source": source, "affected_scope": "UNVERIFIED",
            "next_action": direction, "repair_channel": channel,
            "approval": "需当前 full 摘要列入对应抢修清单并取得逐单批准；治堵须点名路段",
        }
    return result
