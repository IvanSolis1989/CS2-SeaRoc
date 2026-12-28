#!/usr/bin/env python3
"""Convert a SeaRoc Next scene into detached plan_parts drafts and a capability inventory."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

import city_plan
import plan_parts
from _common import load_json, point_in_polygon


WORLD_XZ = "world x east / z north"
ROAD_DECORATION = set(city_plan.UPGRADE_NAMES) - {"tram"}


def _scene_sha256(scene):
    data = json.dumps(scene, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _identifier(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]+", value))


def _object(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} 须为 JSON 对象")
    return value


def _rows(value, name):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError(f"{name} 须为 JSON 对象数组")
    return value


def _prefab(plan, bindings, name, fields):
    if not city_plan._is_text(name):
        return None
    base = plan.get("prefabs", {})
    supplied = bindings.get("prefabs", {})
    if name in base and name in supplied and base[name] != supplied[name]:
        raise ValueError(f"{name} 的资产资料与原方案冲突")
    info = base.get(name, supplied.get(name))
    for key in fields:
        info = info.get(key) if isinstance(info, dict) else None
    if not isinstance(info, dict):
        return None
    full = base.get(name, supplied.get(name))
    if full.get("name") != name:
        return None
    return full


def _positive(info, *fields):
    return all(city_plan._is_num(info.get(key)) and info[key] > 0 for key in fields)


def _placement_points(row, shape, min_size):
    geometry = _object(row.get("geometry"), "placement.geometry")
    points = geometry.get("points_xz")
    if geometry.get("type") != shape or not isinstance(points, list) or len(points) < min_size:
        raise ValueError(f"{row['id']} 缺可用的 {shape} 坐标")
    points = [list(point) if isinstance(point, tuple) else point for point in points]
    if any(not city_plan._is_xz(point) for point in points):
        raise ValueError(f"{row['id']} 坐标不符合世界 x/z 格式")
    return points


def _facility(row, spec, plan, bindings, prefix, phase):
    name = spec.get("prefab")
    info = _prefab(plan, bindings, name, ("building", "lotMeters"))
    if info is None or not _positive(info["building"]["lotMeters"], "width", "depth"):
        return None, None, "BUILDING_PREFAB_OR_LOT_UNVERIFIED"
    if "Shoreline" in str((info.get("placement") or {}).get("flags")):
        return None, None, "SHORELINE_DESIGN_NOT_SUPPORTED"
    service, position, rotation = spec.get("service"), spec.get("at"), spec.get("rotation")
    if not city_plan._is_text(service) or not city_plan._is_xz(position) or not city_plan._is_num(rotation):
        return None, None, "BUILDING_POSITION_ROTATION_OR_SERVICE_MISSING"
    item = {"id": prefix + row["id"], "phase": phase, "service": service, "prefab": name,
            "place": "free", "x": position[0], "z": position[1], "rotation": rotation}
    owner = plan_parts.owner("facilities", item)
    if owner is None or row["kind"] == "school" and service != "education":
        return None, None, "BUILDING_DESIGN_OR_OWNER_MISMATCH"
    if not point_in_polygon(position, _placement_points(row, "polygon", 3)):
        return None, None, "BUILDING_ANCHOR_OUTSIDE_DESIGN"
    return item, info, None


def _walking_set(scene, prefab, plan, bindings, phase):
    info = _prefab(plan, bindings, prefab, ("network",))
    if (info is None or not _positive(info["network"], "width", "maxSlope")
            or "Pathway" not in str(info["network"].get("layers", "")).split(", ")):
        return None
    handoff = _object(scene.get("planning_handoff"), "planning_handoff")
    walk_ids = {row["id"] for row in scene["placements"] if row["kind"] == "walk"}
    supplied_ids = handoff.get("walk_candidate_ids")
    if not city_plan._is_texts(supplied_ids) or len(supplied_ids) != len(walk_ids) or set(supplied_ids) != walk_ids:
        raise ValueError("步道分块与场景步道编号不一致")
    candidates = _object(handoff.get("candidate_set"), "candidate_set")
    nodes = []
    for row in _rows(candidates.get("nodes"), "candidate_set.nodes"):
        if not _identifier(row.get("id")) or not city_plan._is_xz([row.get("x"), row.get("z")]):
            raise ValueError("步道候选节点编号或坐标无效")
        nodes.append({key: row[key] for key in ("id", "x", "z")})
    links = []
    locations = {node["id"]: (node["x"], node["z"]) for node in nodes}
    for row in _rows(candidates.get("links"), "candidate_set.links"):
        ends = [row.get("from"), row.get("to")]
        if (not _identifier(row.get("id")) or row.get("net") != "path"
                or any(not _identifier(end) or end not in locations for end in ends)
                or locations[ends[0]] == locations[ends[1]]):
            raise ValueError("步道候选缺有效的两端节点或不是步道")
        links.append({"id": row["id"], "phase": phase, "net": "path", "prefab": prefab,
                      "from": ends[0], "to": ends[1]})
    if not links or {end for row in links for end in (row["from"], row["to"])} != set(locations):
        raise ValueError("步道候选为空或含未引用节点")
    return {"nodes": nodes, "links": links, "prefabs": {prefab: info}}


def _tree_assets(catalog):
    if catalog is None:
        return set()
    catalog = _object(catalog, "bindings.tree_catalog")
    if catalog.get("category") == "tree":
        rows = _rows(catalog.get("prefabs"), "tree_catalog.prefabs")
        if catalog.get("totalMatches") != len(rows) or catalog.get("returned") != len(rows):
            return set()
    elif catalog.get("kind") == "tree" and catalog.get("status") == "CATALOG":
        rows = _rows(catalog.get("rows"), "tree_catalog.rows")
        if catalog.get("truncated") is not False or catalog.get("matches") != len(rows):
            return set()
        rows = [row for row in rows if row.get("kind") == "tree" and row.get("existingPlacementRoute") == "/build/place"]
    else:
        return set()
    counts = Counter(row["name"] for row in rows if city_plan._is_text(row.get("name")))
    return {row["name"] for row in rows if city_plan._is_text(row.get("name"))
            and row.get("locked") is False and counts[row["name"]] == 1}


def _upgrade(row, prefix, phase):
    names, side, segments = row.get("upgrades"), row.get("side"), row.get("segments")
    if not city_plan._is_texts(names) or not names or len(names) != len(set(names)):
        return None, "UPGRADE_NAMES_MISSING_OR_REPEATED"
    if not set(names) <= ROAD_DECORATION:
        return None, "UPGRADE_WITHOUT_LEGACY_DESIGN_CHANNEL"
    if side not in ("left", "right", "both") or not city_plan._is_segments(segments):
        return None, "EXISTING_ROAD_GEOMETRY_OR_SIDE_UNVERIFIED"
    if any(seg["from"] == seg["to"] for seg in segments):
        return None, "EXISTING_ROAD_GEOMETRY_OR_SIDE_UNVERIFIED"
    fields = ("prefab", "from", "to", "controls", "y", "native")
    return {"id": prefix + row["id"], "phase": phase, "upgrades": names, "side": side,
            "segments": [{key: seg[key] for key in fields if key in seg and seg[key] is not None} for seg in segments]}, None


def _check_new_ids(plan, parts):
    base_ids = {row["id"] for key in plan_parts.COLLECTIONS for row in plan.get(key, [])}
    new_ids = set()
    for part in parts.values():
        for key, rows in part["set"].items():
            if key == "prefabs":
                continue
            for row in rows:
                item_id = row["id"]
                if item_id in base_ids or item_id in new_ids:
                    raise ValueError(f"草稿编号重复或会覆盖原方案：{item_id}")
                new_ids.add(item_id)


def convert_layout(scene, plan, bindings=None):
    """Return review material and ordinary detached plan_parts fragments. No game calls."""
    _object(scene, "scene")
    _object(plan, "plan")
    if (scene.get("schema_version") != 1 or scene.get("units") != "m"
            or scene.get("coordinate_system") != WORLD_XZ or not _identifier(scene.get("site_id"))
            or scene.get("status") != "DESIGN_ONLY" or scene.get("authorization") is not None):
        raise ValueError("需要 next_scene v1 未授权的世界米制设计")
    if plan.get("schema_version") != 1:
        raise ValueError("需要 city_plan v1 原方案")
    source = _object(scene.get("source"), "scene.source")
    geometry_basis = scene.get("geometry_basis")
    if geometry_basis not in ("illustrative", "provided_geometry"):
        raise ValueError("不认识地块几何来源")
    provided = geometry_basis == "provided_geometry" and source.get("kind") != "illustrative"
    scene_sha, base_sha = _scene_sha256(scene), city_plan.plan_sha256(plan)
    rows = _rows(scene.get("placements"), "scene.placements")
    if any(not _identifier(row.get("id")) or not city_plan._is_text(row.get("kind")) for row in rows):
        raise ValueError("每个景观条目须有稳定 ID 和类型")
    kinds = {row["id"]: row["kind"] for row in rows}
    if len(kinds) != len(rows):
        raise ValueError("景观条目 ID 重复")
    bindings = {} if bindings is None else _object(bindings, "bindings")
    phase = None
    if bindings:
        if bindings.get("scene_sha256") != scene_sha or bindings.get("base_sha256") != base_sha:
            raise ValueError("绑定指定的场景或原方案指纹不匹配")
        phase = bindings.get("phase")
        if not city_plan._is_int(phase) or phase not in {row["no"] for row in plan.get("phases", [])}:
            raise ValueError("绑定须选原方案已定义的分期")
    buildings = _object(bindings.get("buildings", {}), "bindings.buildings")
    trees = _object(bindings.get("trees", {}), "bindings.trees")
    _object(bindings.get("prefabs", {}), "bindings.prefabs")
    if (any(kinds.get(key) not in ("school", "massing") for key in buildings)
            or any(kinds.get(key) != "tree" for key in trees)):
        raise ValueError("建筑或树资产绑定不指向本场景同类条目")
    tree_assets = _tree_assets(bindings.get("tree_catalog"))
    upgrades = _rows(bindings.get("roadside_upgrades", []), "bindings.roadside_upgrades")
    if (any(not _identifier(row.get("id")) or row["id"] in kinds for row in upgrades)
            or len({row["id"] for row in upgrades}) != len(upgrades)):
        raise ValueError("道路升级候选须有独立稳定 ID")

    parts, unplaced, tree_candidates, asset_variations = {}, [], [], []
    prefix = f"NEXT-{scene['site_id']}-"

    def part_set(owner):
        return parts.setdefault(owner, {"agent": owner, "base_sha256": base_sha, "set": {},
                                        "notes": "SeaRoc Next 离线设计草稿。由对应规划局审阅并按原流程核验。"})["set"]

    def report(row, code):
        unplaced.append({"id": row["id"], "kind": row["kind"], "label": row.get("label"), "reason": code})

    walking = None
    if provided and bindings.get("walk_prefab") and any(row["kind"] == "walk" for row in rows):
        walking = _walking_set(scene, bindings["walk_prefab"], plan, bindings, phase)
        if walking:
            part_set(plan_parts.PARKING).update(walking)
    for row in rows:
        item_id, kind = row["id"], row["kind"]
        if not provided:
            report(row, "ILLUSTRATIVE_GEOMETRY")
        elif kind in ("school", "massing"):
            if item_id not in buildings:
                report(row, "BUILDING_ASSET_AND_SITE_BINDING_MISSING")
                continue
            item, info, reason = _facility(row, _object(buildings[item_id], item_id), plan, bindings, prefix, phase)
            if reason:
                report(row, reason)
                continue
            block = part_set(plan_parts.owner("facilities", item))
            block.setdefault("facilities", []).append(item)
            block.setdefault("prefabs", {})[item["prefab"]] = info
        elif kind == "tree":
            name = trees.get(item_id)
            if isinstance(name, str) and name in tree_assets:
                points = _placement_points(row, "point", 1)
                if len(points) != 1:
                    raise ValueError(f"{item_id} 须为单个树点")
                tree_candidates.append({"id": item_id, "prefab": name, "at": points[0], "phase": phase,
                                        "bridge_capability": "/build/place", "status": "NO_TREE_PLAN_READBACK"})
                report(row, "NO_TREE_PLAN_READBACK")
            else:
                report(row, "TREE_PREFAB_UNBOUND_OR_UNVERIFIED")
        elif kind == "walk":
            if walking is None:
                report(row, "WALK_PREFAB_UNBOUND_OR_UNVERIFIED")
            else:
                name = bindings["walk_prefab"]
                width = walking["prefabs"][name]["network"]["width"]
                if row.get("width_m") != width:
                    asset_variations.append({"id": item_id, "kind": kind, "prefab": name,
                                             "design_width_m": row.get("width_m"), "native_width_m": width})
        else:
            report(row, "NO_STANDARD_LAYOUT_WRITE_CHANNEL")

    for row in upgrades:
        item, reason = _upgrade(row, prefix, phase) if provided else (None, "ILLUSTRATIVE_GEOMETRY")
        if item is None:
            report({**row, "kind": "roadside_upgrade"}, reason)
            continue
        part_set(plan_parts.owner("upgrades", item)).setdefault("upgrades", []).append(item)

    _check_new_ids(plan, parts)
    return {
        "schema_version": 1, "status": "DESIGN_DRAFT", "authorization": None,
        "site_id": scene["site_id"], "geometry_basis": geometry_basis,
        "scene_sha256": scene_sha, "base_sha256": base_sha, "proposal_id": plan.get("proposal_id"), "phase": phase,
        "parts": parts, "tree_candidates": tree_candidates, "unplaced": unplaced, "asset_variations": asset_variations,
        "unplaced_by_kind": dict(sorted(Counter(row["kind"] for row in unplaced).items())),
        "scene_suppressed": _rows(scene.get("suppressed", []), "scene.suppressed"),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--bindings", type=Path)
    parser.add_argument("--out-dir", type=Path, help="new detached directory for draft fragments and review JSON")
    args = parser.parse_args(argv)
    try:
        draft = convert_layout(load_json(str(args.scene)), city_plan.load_plan(args.plan),
                               load_json(str(args.bindings)) if args.bindings else None)
        if args.out_dir:
            plan_parts_dir = args.plan.resolve().with_name(f"{draft['proposal_id']}.parts")
            target = args.out_dir.resolve()
            if target == plan_parts_dir or plan_parts_dir in target.parents:
                raise ValueError("请用独立草稿目录，正式分块由对应规划局登记")
            args.out_dir.mkdir()
            files = {f"{name}.json": part for name, part in draft["parts"].items()}
            files["layout-review.json"] = draft
            for name, body in files.items():
                (args.out_dir / name).write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(draft, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
