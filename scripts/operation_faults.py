"""从执行器已经取得的原生读数定位本工步的四条停手线。"""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from math import dist
from typing import Any

import city_plan
from source_contract import _finite_num, _terrain_height_at, road_curve_points


OUTAGE_ICONS = {
    "no_water": "Water Notification",
    "no_power": "Electricity Notification",
    "sewage_backup": "Sewage Notification",
}


def _entity(value: Any) -> tuple[int, int] | None:
    if isinstance(value, dict):
        value = value.get("index"), value.get("version")
    if isinstance(value, tuple) and len(value) == 2 and all(type(part) is int and part > 0 for part in value):
        return value
    return None


def _rows(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, list):
        yield from (row for row in value if isinstance(row, dict))


def _rect(value: Any) -> tuple[float, float, float, float] | None:
    if isinstance(value, (list, tuple)) and len(value) == 4 and all(_finite_num(v) for v in value):
        return city_plan._rect(value)
    return None


def _match(entity: Any, position: Any, targets: set[tuple[int, int]], rect: Any) -> str | None:
    if _entity(entity) in targets:
        return "entity"
    if rect is None or not isinstance(position, dict):
        return None
    x, z = position.get("x"), position.get("z")
    x0, z0, x1, z1 = rect
    if _finite_num(x) and _finite_num(z) and x0 <= x <= x1 and z0 <= z <= z1:
        return "rect"
    return None


def related(reading: dict[str, Any], step: dict[str, Any], *, road_ids: Iterable[Any] = ()) -> list[dict[str, Any]]:
    """交回已证直接影响的原生明细，保留城市总数和缺读语义由调用方记录。

    road_ids 来自调用方已核实的当前对象及必要接续。地理匹配只用工步原有矩形。
    空列表只表示这份读数没有可归属的正例。
    """
    targets = {ref for value in road_ids if (ref := _entity(value)) is not None}
    rect = _rect((step.get("expect") or {}).get("rect"))
    matches = []
    for item in _rows(reading.get("deadlock_items")):
        for location in _rows(item.get("locations")):
            matched_by = _match(location.get("entity"), location.get("position"), targets, rect)
            if matched_by:
                matches.append({"kind": "deadlocks", "matched_by": matched_by, "item": item, "location": location})
                break

    outages = reading.get("outage_targets")
    if isinstance(outages, dict):
        for key, icon in OUTAGE_ICONS.items():
            for item in _rows(outages.get(key)):
                if item.get("type") != icon:
                    continue
                matched_by = _match(item.get("target"), item.get("location"), targets, rect)
                if matched_by:
                    matches.append({"kind": key, "matched_by": matched_by, "item": item})
    return matches


def _edge_contact(a: city_plan.Point, b: city_plan.Point, axis: int, edge: float, low: float, high: float,
                  outside: int, half_width: float) -> city_plan.Point | None:
    """取道路中心线在矩形某边外、半幅路宽内沿边正长度重叠的中点。"""
    along = b[axis] - a[axis]
    if not along or abs(along) < dist(a, b) * city_plan.PARALLEL_COS:
        return None
    begin, end = sorted(((low - a[axis]) / along, (high - a[axis]) / along))
    offset = outside * (a[1 - axis] - edge)
    across = outside * (b[1 - axis] - a[1 - axis])
    if across:
        edge_begin, edge_end = sorted((-offset / across, (half_width - offset) / across))
        begin, end = max(begin, edge_begin), min(end, edge_end)
    elif not 0 <= offset <= half_width:
        return None
    begin, end = max(0.0, begin), min(1.0, end)
    if begin >= end:
        return None
    at = (begin + end) / 2
    return a[0] + (b[0] - a[0]) * at, a[1] + (b[1] - a[1]) * at


def _fronts(rect: tuple[float, float, float, float], points: list[city_plan.Point], half_width: float,
            road: dict[str, Any], terrain: Any) -> bool:
    x0, z0, x1, z1 = rect
    a0, b0, a1, b1 = city_plan._bbox(points)
    if a0 - half_width > x1 or a1 + half_width < x0 or b0 - half_width > z1 or b1 + half_width < z0:
        return False
    edges = ((0, z0, x0, x1, -1), (0, z1, x0, x1, 1), (1, x0, z0, z1, -1), (1, x1, z0, z1, 1))
    for a, b in zip(points, points[1:]):
        for axis, edge, low, high, outside in edges:
            contact = _edge_contact(a, b, axis, edge, low, high, outside, half_width)
            if contact is None:
                continue
            ground, _ = _terrain_height_at(terrain, *contact)
            elevation = city_plan._road_height(road, city_plan._nearest(points, contact)[1])
            if ground is not None and elevation is not None and abs(elevation - ground) < city_plan.ELEVATION_LIMIT_M:
                return True
    return False


def frontage_ids(snapshot: dict[str, Any], steps: Iterable[dict[str, Any]],
                 plan: dict[str, Any]) -> dict[str, list[dict[str, int]]]:
    """按编单快照的实际道路给分区框列出已定位的直接临街实体。"""
    zones = {}
    for step in steps:
        expect = step.get("expect") or {}
        if expect.get("kind") == "zone" and (rect := _rect(expect.get("rect"))) is not None:
            zones[step["op_id"]] = rect
    if not zones:
        return {}

    found: dict[str, set[tuple[int, int]]] = {op: set() for op in zones}
    for road in city_plan._existing_roads(snapshot) or []:
        prefab = road.get("prefab")
        ref = _entity(road.get("road"))
        if ref is None or road.get("partOfBuilding") is not False or not city_plan._serves_lots(prefab):
            continue
        try:
            half_width = city_plan._prefab_number(plan, prefab, "network", "width") / 2
        except city_plan.DataMissing:
            continue
        curve = road_curve_points(road)
        if not curve:
            continue
        points = [city_plan._xz(raw) for raw in curve]
        for op, rect in zones.items():
            if _fronts(rect, points, half_width, road, snapshot.get("terrain")):
                found[op].add(ref)
    return {op: [{"index": index, "version": version} for index, version in sorted(refs)]
            for op, refs in found.items() if refs}
