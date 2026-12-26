#!/usr/bin/env python3
"""audit_multimodal_transit.py — 多式联运/公交线路体检（精简 JSON）。

检查项：
  1) 线路利用率筛查（>90% 高、<30% 低）；源快照只用于瞬时负载复核
  2) 轨交/公交枢纽换乘步行距离过长（显式 transfers、同 hub_id 跨模式、轨道站 150 m 内无公交喂给）
  3) 主干道/快速路过密开口（高速 <1000 m、主干路 <150 m）
  4) 工业货运车流穿行居住片区（工业 flow 折线穿过 residential polygon，或路段 freight_flow 超阈值）
  5) 开通半天以上、多次读数一直没载过人的客运线路（逐线读数由 record_metrics 记在时序里）
  6) 开着却一辆车都没有的客运线路（车库座数和基础容量能认出时判断是否已满）

输入（文件或 stdin）：
{
  "lines": [{"id":"m1","type":"metro","name":"M1","stops":["s1","s2"],"vehicles":10,
             "capacity_per_vehicle":150,"trips_per_day":6,"daily_riders":12000,"daily_capacity":18000}],
  "stops": [{"id":"s1","x":0,"z":0,"type":"metro","hub_id":"h1","name":"中心站"}],
  "zones": [{"id":"z1","kind":"residential","polygon":[[x,z],...]}],
  "industrial_flows": [{"id":"f1","path":[[x,z],...],"vehicles_per_day":120}],
  "highway_openings": [{"id":"o1","x":0,"z":0,"class":"expressway","corridor":"E1"}],
  "transfers": [{"from":"s1","to":"s2"}]    // 可选，显式换乘对
}
补充线路日量按同一统计日提供，trips_per_day 为每辆车当日班次数。
"""
from __future__ import annotations

import argparse
import math
import re
import sys
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (clean_id, dump_json, load_json, parse_bool, point,  # noqa: E402
                     polyline_intersects_polygon, r1, r2, raw_identity_values, segments_intersect, with_identity)
import source_contract as sc  # noqa: E402
from forecast_trends import FRAMES_PER_MONTH  # noqa: E402
from record_metrics import line_key  # noqa: E402

# 线路没客的判断口径，都是初值，待市长确认。首末两次读数隔满 12 游戏小时，至少有一次落在白天，不会把夜里空车当故障。
EMPTY_READINGS, EMPTY_HOURS = 3, 12.0
# 时序里一直没车、头一次读到还不满这么久的线当作刚开，先不报；初值，待市长确认。
DISPATCH_HOURS = 3.0
# 线路类型 → (中文名, 车库叫法, 认车库的预制件名)
DEPOT_TYPES = {"bus": ("公交", "公交车库", r"busdepot"), "tram": ("有轨电车", "电车车库", r"tramdepot"),
               "metro": ("地铁", "地铁车辆段", r"subwayyard"), "subway": ("地铁", "地铁车辆段", r"subwayyard"),
               "train": ("客运火车", "铁路车辆段", r"(rail|train)(yard|depot)")}
# 不含扩建件的车位。出处：cities2-kb 的 Service buildings 表（标注核到 1.6）。公交在实城对上过（6 座停满 150 辆），
# 电车和地铁未实机验证。表外的车库认不出容量。
DEPOT_CAPACITY = {"BusDepot01": 25, "TramDepot01": 10, "SubwayYard01": 10}
SOURCE_RADIUS_M, SOURCE_BUILDINGS = 400.0, 5  # 站边这么近有这么多栋住宅或岗位建筑，算这一站有客源
SOURCE_KINDS = ("residential", "commercial", "industrial", "office")


def _auto_run_id(prefix: str = "transit") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _city_from_data(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    c = data.get("city")
    if isinstance(c, dict) and c.get("name") is not None:
        return clean_id(c.get("name"))
    if isinstance(c, str) and c.strip():
        return c.strip()
    cn = data.get("city_name")
    if isinstance(cn, str) and cn.strip():
        return cn.strip()
    for container_key, field in (("city_overview", "cityName"), ("state", "cityName")):
        block = data.get(container_key)
        if isinstance(block, dict) and block.get(field):
            return clean_id(block.get(field))
    return None


def _with_identity_complete(payload: Any, identity: dict[str, Any]) -> Any:
    out = with_identity(payload, identity)
    if isinstance(out, dict):
        rev = clean_id(identity.get("revision"))
        if "revision" not in out:
            out["revision"] = rev
        nested = out.get("identity")
        if isinstance(nested, dict) and "revision" not in nested:
            nested["revision"] = rev
    return out


def _attach_identity(res: dict, *, city: str | None = None, save_id: str | None = None,
                     run_id: str | None = None, synthetic: bool | str | None = None,
                     revision: str | None = None) -> dict:
    """仅当显式传入身份参数时附加身份块；未传时保持旧纯函数返回不变。"""
    if save_id is None and run_id is None and synthetic is None and revision is None:
        return res
    syn_parsed = parse_bool(synthetic) if synthetic is not None else None
    if synthetic is not None and syn_parsed is None:
        res = dict(res)
        res.update({
            "ok": False, "status": "IDENTITY_MISMATCH", "identity_ok": False,
            "identity_errors": ["IDENTITY_MISMATCH", "INVALID_SYNTHETIC"],
            "health_ok": False, "city_health_ok": False,
        })
        summary = res.get("summary")
        if isinstance(summary, dict):
            summary = dict(summary)
            summary["health_ok"] = False
            summary["city_health_ok"] = False
            res["summary"] = summary
    ident = {
        "city": city if city is not None else res.get("city"),
        "save_id": clean_id(save_id),
        "run_id": clean_id(run_id),
        "synthetic": syn_parsed,
        "revision": clean_id(revision),
    }
    return _with_identity_complete(res, ident)


def _resolve_cli_identity(data: Any, args: argparse.Namespace, *, auto_prefix: str) -> dict[str, Any]:
    raw = data if isinstance(data, dict) else {}
    city = getattr(args, "city", None) or _city_from_data(raw)
    save_id = clean_id(getattr(args, "save_id", None))
    req_run_id = clean_id(getattr(args, "run_id", None))
    req_rev = clean_id(getattr(args, "revision", None))
    syn_arg = getattr(args, "synthetic", None)
    syn_parsed = parse_bool(syn_arg) if syn_arg is not None else None

    missing: list[str] = []
    conflicts: list[str] = []
    details: list[str] = []

    def issue(code: str, detail: str) -> None:
        if code not in conflicts:
            conflicts.append(code)
        details.append(f"{code}: {detail}")

    if not save_id:
        missing.append("MISSING_SAVE_ID")
    if syn_arg is None:
        missing.append("MISSING_SYNTHETIC")
    elif syn_parsed is None:
        issue("INVALID_SYNTHETIC", f"CLI --synthetic={syn_arg!r} 必须为明确 true/false")

    def _values(field: str) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for label, val in raw_identity_values(raw, field):
            v = clean_id(val)
            if v:
                out.append((label, v))
        return out

    sid_vals = _values("save_id")
    if len({v for _, v in sid_vals}) > 1:
        issue("SAVE_ID_MISMATCH", f"输入快照 save_id 自冲突: {sid_vals!r}")
    if save_id:
        for label, v in sid_vals:
            if v != save_id:
                issue("SAVE_ID_MISMATCH", f"{label}={v!r} != CLI save_id={save_id!r}")

    run_vals = _values("run_id")
    if len({v for _, v in run_vals}) > 1:
        issue("RUN_ID_MISMATCH", f"输入快照 run_id 自冲突: {run_vals!r}")
    if req_run_id:
        for label, v in run_vals:
            if v != req_run_id:
                issue("RUN_ID_MISMATCH", f"{label}={v!r} != CLI run_id={req_run_id!r}")
    eff_run_id = req_run_id or (run_vals[0][1] if run_vals else None) or _auto_run_id(auto_prefix)

    syn_vals: list[tuple[str, bool]] = []
    for label, val in raw_identity_values(raw, "synthetic"):
        parsed = parse_bool(val)
        if parsed is None:
            issue("INVALID_SYNTHETIC", f"{label}={val!r} 不是明确布尔值")
        else:
            syn_vals.append((label, parsed))
    if len({v for _, v in syn_vals}) > 1:
        issue("SYNTHETIC_MISMATCH", f"输入快照 synthetic 自冲突: {syn_vals!r}")
    if syn_parsed is not None:
        for label, v in syn_vals:
            if v != syn_parsed:
                issue("SYNTHETIC_MISMATCH", f"{label}={v} != CLI synthetic={syn_parsed}")

    rev_vals = _values("revision")
    if len({v for _, v in rev_vals}) > 1:
        issue("REVISION_MISMATCH", f"输入快照 revision 自冲突: {rev_vals!r}")
    if req_rev:
        for label, v in rev_vals:
            if v != req_rev:
                issue("REVISION_MISMATCH", f"{label}={v!r} != CLI revision={req_rev!r}")
    eff_rev = req_rev or (rev_vals[0][1] if rev_vals else None)

    if conflicts:
        errors = ["IDENTITY_MISMATCH", *conflicts, *missing]
    else:
        errors = list(missing)
    if conflicts:
        status = "IDENTITY_MISMATCH"
    elif missing:
        status = "IDENTITY_REQUIRED"
    else:
        status = "OK"
    identity = {
        "city": city,
        "save_id": save_id,
        "run_id": eff_run_id,
        "synthetic": syn_parsed,
        "revision": eff_rev,
    }
    return {"identity": identity, "errors": list(dict.fromkeys(errors)), "details": details,
            "status": status, "missing": missing, "conflicts": conflicts}


def _identity_error_payload(identity: dict[str, Any], errors: list[str], details: list[str],
                            status: str, *, diagnostic_only: bool = False) -> dict[str, Any]:
    if status == "IDENTITY_REQUIRED":
        msg = ("IDENTITY_REQUIRED: 独立 CLI 必须显式提供 --save-id 与 --synthetic true|false"
               "（run_id 可自动生成）；仅旧诊断场景可显式 --allow-legacy。")
    else:
        msg = "IDENTITY_MISMATCH: " + "; ".join(details or errors)
    payload: dict[str, Any] = {
        "ok": False, "status": status, "identity_ok": False,
        "identity_errors": errors,
        "pipeline_ok": False, "health_ok": False, "city_health_ok": False,
        "build_allowed": False, "manual_review_required": False, "geometry_unverified": False,
        "needs_user_confirmation": True,
        "summary": {"status": status, "health_ok": False, "city_health_ok": False},
        "error": msg,
    }
    if diagnostic_only:
        payload["legacy_diagnostic"] = True
        payload["diagnostic_only"] = True
    return _with_identity_complete(payload, identity)

SEV = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def _ntype(t: str) -> str:
    t = str(t or "").lower()
    if any(k in t for k in ("metro", "subway", "地铁", "rail", "train", "火车", "国铁")):
        return "rail"
    if any(k in t for k in ("tram", "light", "轻轨", "有轨")):
        return "tram"
    if any(k in t for k in ("bus", "公交", "brt")):
        return "bus"
    if "ferry" in t or "轮渡" in t:
        return "ferry"
    return t or "other"


def _linetype(t: str) -> str:
    t = _ntype(t)
    return t


def _fidelity(obj: dict) -> str | None:
    """读取几何保真标记（ENDPOINTS_ONLY / UNOBSERVABLE / OBSERVED...），缺省返回 None。"""
    if not isinstance(obj, dict):
        return None
    raw = None
    for key in ("geometry_fidelity", "curve_fidelity", "centerline_fidelity", "road_centerline_geometry"):
        if obj.get(key) is not None:
            raw = obj.get(key)
            break
    if isinstance(raw, dict):
        for key in ("geometry_fidelity", "fidelity", "status", "centerline"):
            if raw.get(key) is not None:
                raw = raw.get(key)
                break
    if raw is None:
        return None
    s = str(raw).strip().upper()
    if not s:
        return None
    if "ENDPOINT" in s or "CHORD" in s or "STRAIGHT" in s:
        return "ENDPOINTS_ONLY"
    if "UNOBSERV" in s or "UNKNOWN" in s:
        return "UNOBSERVABLE"
    return s


def _item_is_t1(item: dict) -> bool:
    if not isinstance(item, dict):
        return False
    for key in ("t1", "t1_redline", "t1_redline_override", "is_t1"):
        if item.get(key) is True:
            return True
    sev = str(item.get("severity") or "").strip().lower()
    if sev in ("t1", "t1_redline", "t1_redline_override"):
        return True
    code = str(item.get("code") or "").upper()
    if "T1" in code.replace("-", "_").split("_"):
        return True
    ent = item.get("entities")
    if isinstance(ent, dict):
        for key in ("t1", "t1_redline", "t1_redline_override"):
            if ent.get(key) is True:
                return True
    return False


def _health_ok_from_issues(items: list[dict]) -> bool:
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("severity") or "").strip().lower() == "critical" or _item_is_t1(item):
            return False
    return True


def _nonnegative_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _geometry_rows(value: Any) -> list | tuple:
    if value is None:
        return ()
    return value if isinstance(value, (list, tuple)) else (None,)


def _geometry_input(record: dict, primary: str, alias: str) -> Any:
    value = record.get(primary)
    if value is None or (isinstance(value, (list, tuple)) and not value):
        value = record.get(alias)
    return None if isinstance(value, (list, tuple)) and not value else value


def _geometry_points(raw: Any, minimum: int) -> list[tuple[float, float]] | None:
    if not isinstance(raw, (list, tuple)) or len(raw) < minimum:
        return None
    points = []
    for vertex in raw:
        try:
            p = point(vertex)
        except (TypeError, ValueError, OverflowError):
            return None
        if p is None or not all(math.isfinite(coord) for coord in p):
            return None
        points.append(p)
    return points if len(set(points)) >= minimum else None


def _point_on_segment(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> bool:
    px, pz = p
    ax, az = a
    bx, bz = b
    return (min(ax, bx) <= px <= max(ax, bx) and min(az, bz) <= pz <= max(az, bz)
            and (bx - ax) * (pz - az) == (bz - az) * (px - ax))


def _residential_polygon(raw: Any) -> list[tuple[float, float]] | None:
    points = _geometry_points(raw, 3)
    if points is None:
        return None
    if points[0] == points[-1]:
        points.pop()
    count = len(points)
    if count < 3 or len(set(points)) != count:
        return None
    edges = list(zip(points, points[1:] + points[:1]))
    doubled_area = sum(a[0] * b[1] - b[0] * a[1] for a, b in edges)
    if not math.isfinite(doubled_area) or doubled_area == 0:
        return None
    for i, (a, b) in enumerate(edges):
        limit = count - 1 if i == 0 else count
        for j in range(i + 2, limit):
            c, d = edges[j]
            if (segments_intersect(a, b, c, d) or _point_on_segment(a, c, d) or _point_on_segment(b, c, d)
                    or _point_on_segment(c, a, b) or _point_on_segment(d, a, b)):
                return None
    return points


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _without_vehicles(line: dict) -> bool:
    """开着、两站以上、一辆车都没有的客运线路。车数或站数读不到的不算。"""
    stops = line.get("stops")
    if not isinstance(stops, int):
        stops = sum(s.get("isStop") is not False for s in line.get("stopList") or [])
    return (not line.get("isCargo") and line.get("active") is not False
            and type(line.get("vehicles")) is int and line["vehicles"] == 0 and stops >= 2)


def lines_without_vehicles(snapshot: dict, load: dict[str, dict]) -> list[dict]:
    """没车的客运线路，按类型合并成一条提醒。snapshot 是原始快照，load 见 record_metrics.line_load_now。"""
    frame = ((snapshot.get("state") or {}).get("simulation") or {}).get("frameIndex")
    block, listed = snapshot.get("transit_lines"), snapshot.get("buildings")
    lines = (block.get("lines") if isinstance(block, dict) else None) or []
    rows = listed.get("buildings") if isinstance(listed, dict) else None
    whole = isinstance(rows, list) and listed.get("returned") == listed.get("totalMatches")
    idle: dict[str, list[tuple[str, bool]]] = defaultdict(list)  # 类型 → [(线名, 有没有历史)]
    for line in lines:
        if not _without_vehicles(line):
            continue
        seen = load.get(line_key(line))
        history = False
        if seen:
            hours = (frame - seen["since"]) * 24 / FRAMES_PER_MONTH
            history = seen["max_vehicles"] > 0 or hours > 0  # 有过车的线不是刚开的
            if history and seen["max_vehicles"] == 0 and hours < DISPATCH_HOURS:
                continue
        idle[str(line.get("type"))].append((str(line.get("name")), history))
    found = []
    for kind, names in idle.items():
        label, depot_name, pattern = DEPOT_TYPES.get(kind, (kind, None, None))
        same = [l for l in lines if str(l.get("type")) == kind and not l.get("isCargo")]
        vehicles = sum(l["vehicles"] for l in same if _number(l.get("vehicles")))
        partial = any(not _number(l.get("vehicles")) for l in same)
        detail = (f"{len(names)} 条{label}线开着却没有车：{'、'.join(n for n, _ in names)}。"
                  f"{label}客运线现在{'至少' if partial else '共'} {vehicles} 辆车")
        donors = sorted((l for l in same if l.get("active") is not False and _number(l.get("vehicles"))
                         and l["vehicles"] > 1 and _number(l.get("usage"))),
                        key=lambda l: (l["usage"], -l["vehicles"], str(l.get("name"))))[:3]
        spare = "；或把车多客少的线减几辆让出来"
        if donors:
            spare += "：" + "、".join(f"{l.get('name')}（{l['vehicles']} 辆，载客率 {l['usage']:.0%}）" for l in donors) + "（载客率是单次读数）"
        check = "查车库接没接路、车出不出得来，线路和轨道断没断"
        depots = capacity = full = None
        if depot_name is None:
            detail += "；这一类的车库认不出"
            fix = "到游戏的线路面板查没车的原因"
        elif not whole or any(not b.get("prefab") for b in rows):
            detail += f"；建筑清单没拿全，{depot_name}座数查不准"
            fix = f"到游戏里看{depot_name}还有没有空车位：满了就加一座{spare}；没满就{check}"
        else:
            prefabs = [str(b["prefab"]) for b in rows
                       if re.search(pattern, str(b["prefab"]), re.I) and not re.search(r"extra|extension", str(b["prefab"]), re.I)]
            depots = len(prefabs)
            if not depots:
                detail += f"；没有{depot_name}"
                fix = f"先建一座{depot_name}"
            else:
                detail += f"；{depot_name} {depots} 座"
                fix = f"加一座{depot_name}{spare}"
                if all(p in DEPOT_CAPACITY for p in prefabs):
                    capacity = sum(DEPOT_CAPACITY[p] for p in prefabs)
                    detail += f"，按基础容量估共 {capacity} 辆（扩建件认不出）"
                    if vehicles > capacity:
                        detail += "，车数已超过它，应是装过扩建件，满没满不判断"
                    elif vehicles == capacity:
                        full = True
                        detail += "，已满"
                    elif not partial:
                        full = False
                        detail += f"，还空 {capacity - vehicles} 个车位"
                        fix = f"按基础容量估车位还有空，不像车不够：{check}"
                else:
                    detail += "，容量认不出，满没满不判断"
        new = [name for name, history in names if not history]
        if new:
            who = "这些线" if len(new) == len(names) else "、".join(new)
            detail += f"。{who}没有历史读数，若是刚开的线，过几小时再看"
        found.append({"code": "LINE_NO_VEHICLES", "severity": "medium",
                      "entities": {"type": kind, "lines": [n for n, _ in names], "vehicles": vehicles,
                                   "depots": depots, "depot_capacity": capacity, "full": full},
                      "detail": detail, "fix": fix})
    return found


def empty_lines(snapshot: dict, load: dict[str, dict]) -> list[dict]:
    """开通半天以上、读数够次数而在车人数一直是 0 的客运线路。snapshot 是原始快照，load 见 record_metrics.line_load_now。

    先看站边有没有住宅和岗位再说原因；站点位置或建筑清单拿不全时只报现象。
    """
    frame = ((snapshot.get("state") or {}).get("simulation") or {}).get("frameIndex")
    block, listed = snapshot.get("transit_lines"), snapshot.get("buildings")
    rows = listed.get("buildings") if isinstance(listed, dict) else None
    whole = isinstance(rows, list) and listed.get("returned") == listed.get("totalMatches")
    homes = [p for b in rows or [] if isinstance(b, dict) and b.get("kind") in SOURCE_KINDS and (p := point(b.get("position")))]
    found = []
    for line in (block.get("lines") if isinstance(block, dict) else None) or []:
        if _without_vehicles(line):
            continue  # 归到 LINE_NO_VEHICLES
        seen = load.get(line_key(line))
        if not seen or seen["max_on_board"] > 0 or seen["readings"] < EMPTY_READINGS:
            continue
        hours = (frame - seen["since"]) * 24 / FRAMES_PER_MONTH
        if hours < EMPTY_HOURS:
            continue
        stops = [s for s in line.get("stopList") or [] if s.get("isStop") is not False]
        places = [point(s.get("position")) for s in stops]
        detail = f"线路 {line.get('name')}（{line.get('type')}）{hours:.0f} 游戏小时里读了 {seen['readings']} 次，在车人数一直是 0，现在 {seen['vehicles']} 辆车"
        entities = {"line": line.get("name"), "type": line.get("type"), "readings": seen["readings"], "hours": r1(hours),
                    "vehicles": seen["vehicles"], "max_vehicles": seen["max_vehicles"]}
        if not whole or not places or None in places:
            cause, fix = "UNKNOWN", "站点位置或建筑清单没拿全，原因没有判断；到游戏里看站边有没有房子、车在不在动"
        else:
            served = sum(sum(math.hypot(p[0] - at[0], p[1] - at[1]) <= SOURCE_RADIUS_M for p in homes) >= SOURCE_BUILDINGS
                         for at in places)
            entities.update(stops=len(places), stops_with_source=served)
            detail += f"；{len(places)} 站里 {served} 站 {SOURCE_RADIUS_M:.0f} m 内有住宅或岗位（至少 {SOURCE_BUILDINGS} 栋）"
            if served < 2:  # 要有上车的一头和下车的一头
                cause, fix = "NO_SOURCE", "没客源，先在站边放地"
            else:
                cause, fix = "SUSPECTED_FAULT", "疑似故障：查车在不在动、乘客能不能走进站、轨道断没断"
        found.append({"code": "LINE_NO_PASSENGERS", "severity": "medium", "entities": {**entities, "cause": cause},
                      "detail": detail, "fix": fix})
    return found


def audit(data: dict, *, high_util: float = 0.90, low_util: float = 0.30, target_util: float = 0.85,
          max_walk_m: float = 150.0, feeder_search_m: float = 500.0,
          expressway_opening_m: float = 1000.0, arterial_opening_m: float = 150.0,
          freight_threshold: float = 50.0, max_issues: int = 40,
          save_id: str | None = None, run_id: str | None = None,
          synthetic: bool | str | None = None, revision: str | None = None,
          empty_lines: list[dict] | None = None, idle_lines: list[dict] | None = None) -> dict:
    data = sc.normalize_snapshot(data)
    city_name = _city_from_data(data)
    source_aligned = bool(data.get("_source_aligned"))
    issues: list[dict] = [*(empty_lines or []), *(idle_lines or [])]
    advisories: list[dict] = []
    geom_flags: set[str] = set()
    top_fid = _fidelity(data)
    if top_fid:
        geom_flags.add(top_fid)
    unverified_geom_checks = 0

    def add(code: str, severity: str, entities: dict, detail: str, fix: str) -> None:
        issues.append({"code": code, "severity": severity, "entities": entities, "detail": detail, "fix": fix})

    lines = data.get("lines") or []
    line_out = []
    high_cnt = low_cnt = 0
    for i, ln in enumerate(lines):
        if not isinstance(ln, dict):
            continue
        lid = str(ln.get("id", f"line{i}"))
        typ = _linetype(ln.get("type", ln.get("mode", "")))
        vehicles = ln.get("vehicles", ln.get("vehicle_count"))
        active = ln.get("active")
        is_cargo = ln.get("isCargo", ln.get("cargo")) is True
        util = ln.get("utilization")
        riders = cap = vehicle_daily_cap = None
        label = "利用率"
        if not source_aligned and not is_cargo:
            riders = _nonnegative_number(ln.get("daily_riders"))
            stated_cap = ln.get("daily_capacity")
            cap = _nonnegative_number(stated_cap)
            cap_veh = _nonnegative_number(ln.get("capacity_per_vehicle"))
            trips = _nonnegative_number(ln.get("trips_per_day"))
            if cap_veh and trips:
                vehicle_daily_cap = _nonnegative_number(cap_veh * trips)
            if stated_cap is None and vehicle_daily_cap:
                fleet_count = _nonnegative_number(vehicles)
                if fleet_count:
                    cap = _nonnegative_number(fleet_count * vehicle_daily_cap)
            if cap and riders is not None:
                util = riders / cap
                label = "日利用率"
            if util is None and riders is None and cap is None and active is not False:
                continue
        util = float(util) if util is not None else None
        pct = r1(util * 100) if util is not None else None
        rec = {"id": lid, "type": typ, "name": ln.get("name", lid), "utilization_pct": pct,
               "riders": None if riders is None else r1(riders), "capacity": None if not cap else r1(cap),
               "vehicles": vehicles}
        if isinstance(active, bool):
            rec["active"] = active
        if source_aligned:
            label = "瞬时载荷率"
            rec["utilization_basis"] = "instantaneous"
        if source_aligned or is_cargo:
            on_board_field = "cargo_on_board" if is_cargo else "passengers_on_board"
            # Older normalized snapshots put the same instantaneous count in `passengers`.
            rec[on_board_field] = ln.get(on_board_field, ln.get("on_board", ln.get("passengers")))
        if active is False or is_cargo:
            line_out.append(rec)
            continue
        if util is not None and util > high_util:
            high_cnt += 1
            extra = None
            fix = "复核高峰时段的载荷、等待积压与运行班次，再评估是否需要增加运力"
            if cap and riders is not None and vehicle_daily_cap and 0 < target_util < util:
                required_capacity = riders / target_util
                extra = max(1, math.ceil((required_capacity - cap) / vehicle_daily_cap))
                fix = f"加车 {extra} 辆/列，或缩短发车间隔/加挂编组"
            rec["suggested_extra_vehicles"] = extra
            add("LINE_HIGH_LOAD", "high", {"line_id": lid, "type": typ, "utilization_pct": pct},
                f"线路 {lid} {label} {pct}% > {high_util*100:.0f}%", fix)
        elif util is not None and util < low_util:
            low_cnt += 1
            fix = ("复核采样时段、车辆运行情况与高峰需求，再评估线路与班次" if source_aligned else
                   "重划线路/缩减班次/与相邻线路合并；避免长距蛇形空跑，保留高频短线接驳")
            add("LINE_LOW_UTILIZATION", "medium", {"line_id": lid, "type": typ, "utilization_pct": pct},
                f"线路 {lid} {label} {pct}% < {low_util*100:.0f}%", fix)
        line_out.append(rec)

    stops_raw = data.get("stops") or []
    stops: dict[str, dict] = {}
    excluded_stop_ids: set[str] = set()
    for i, s in enumerate(stops_raw):
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id", f"s{i}"))
        passenger = s.get("passenger")
        if s.get("active") is False or passenger is False or (s.get("cargo") is True and passenger is not True):
            excluded_stop_ids.add(sid)
        p = point(s)
        if not p:
            continue
        stops[sid] = {"id": sid, "x": p[0], "z": p[1], "type": _ntype(s.get("type", s.get("mode", ""))),
                      "hub_id": s.get("hub_id"), "name": s.get("name", sid)}
    passenger_stops = [s for sid, s in stops.items() if sid not in excluded_stop_ids]

    transfer_issues = 0
    # explicit transfer pairs
    for t in data.get("transfers") or []:
        if not isinstance(t, dict):
            continue
        from_id, to_id = str(t.get("from")), str(t.get("to"))
        if from_id in excluded_stop_ids or to_id in excluded_stop_ids:
            continue
        a = stops.get(from_id)
        b = stops.get(to_id)
        wm = t.get("walk_m")
        if a and b:
            w = float(wm) if wm is not None else math.hypot(a["x"] - b["x"], a["z"] - b["z"])
        elif wm is not None:
            w = float(wm)
        else:
            continue
        if w > max_walk_m:
            transfer_issues += 1
            add("TRANSFER_WALK_TOO_LONG", "medium",
                {"from": t.get("from"), "to": t.get("to"), "walk_m": r1(w), "max_m": max_walk_m},
                f"换乘步行 {r1(w)} m > {max_walk_m:.0f} m", "合并站点/增设步行连廊或天桥；调整线路共站，缩短换乘距离至 ≤150 m")
    # hub groups
    hubs: dict[str, list[dict]] = defaultdict(list)
    for s in passenger_stops:
        if s.get("hub_id"):
            hubs[str(s["hub_id"])].append(s)
    for hid, lst in hubs.items():
        types = {s["type"] for s in lst}
        if len(types) >= 2 and len(lst) >= 2:
            worst = (0.0, None, None)
            for i in range(len(lst)):
                for j in range(i + 1, len(lst)):
                    if lst[i]["type"] != lst[j]["type"]:
                        d = math.hypot(lst[i]["x"] - lst[j]["x"], lst[i]["z"] - lst[j]["z"])
                        if d > worst[0]:
                            worst = (d, lst[i]["id"], lst[j]["id"])
            if worst[0] > max_walk_m:
                transfer_issues += 1
                add("TRANSFER_WALK_TOO_LONG", "high",
                    {"hub_id": hid, "stops": [worst[1], worst[2]], "walk_m": r1(worst[0]), "max_m": max_walk_m},
                    f"枢纽 {hid} 跨模式换乘步行 {r1(worst[0])} m > {max_walk_m:.0f} m",
                    "同枢纽内公交站/轨道站合并或设地下/天桥步行直连，控制 ≤150 m")
    # rail stops feeder gaps
    rail_stops = [s for s in passenger_stops if s["type"] == "rail"]
    bus_stops = [s for s in passenger_stops if s["type"] in ("bus", "tram")]
    feeder_gaps = 0
    for rs in rail_stops:
        if not bus_stops:
            feeder_gaps += 1
            transfer_issues += 1
            add("RAIL_STOP_FEEDER_GAP", "high", {"stop_id": rs["id"], "nearest_feeder_m": None},
                "轨道站无公交/有轨电车接驳站", "在轨道站 150 m 内设高频短线公交站/换乘枢纽")
            continue
        nearest = min(math.hypot(rs["x"] - bs["x"], rs["z"] - bs["z"]) for bs in bus_stops)
        if max_walk_m < nearest <= feeder_search_m:
            feeder_gaps += 1
            transfer_issues += 1
            add("RAIL_STOP_FEEDER_GAP", "medium", {"stop_id": rs["id"], "nearest_feeder_m": r1(nearest)},
                f"轨道站最近公交接驳距离 {r1(nearest)} m（>{max_walk_m:.0f} m）", "把公交站移至轨道站 150 m 内，或增设接驳线")
        elif nearest > feeder_search_m:
            feeder_gaps += 1
            transfer_issues += 1
            add("RAIL_STOP_FEEDER_GAP", "high", {"stop_id": rs["id"], "nearest_feeder_m": r1(nearest)},
                f"轨道站 {feeder_search_m:.0f} m 内无公交接驳（最近 {r1(nearest)} m）", "增设高频短线喂给公交并在站旁设停靠站")

    # openings density
    openings = []
    for i, o in enumerate(data.get("highway_openings") or []):
        if not isinstance(o, dict):
            continue
        p = point(o)
        if not p:
            continue
        cls = _ntype(o.get("class", "expressway"))
        cls = "arterial" if "arterial" in str(o.get("class", "")).lower() or "主干" in str(o.get("class", "")) else "expressway"
        openings.append({"id": str(o.get("id", f"o{i}")), "x": p[0], "z": p[1], "class": cls,
                         "corridor": str(o.get("corridor", o.get("road", "default")))})
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for o in openings:
        groups[(o["class"], o["corridor"])].append(o)
    dense_openings = 0
    for (cls, corr), lst in groups.items():
        thr = expressway_opening_m if cls == "expressway" else arterial_opening_m
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                d = math.hypot(lst[i]["x"] - lst[j]["x"], lst[i]["z"] - lst[j]["z"])
                if d < thr:
                    dense_openings += 1
                    add("DENSE_HIGHWAY_OPENING", "high" if cls == "expressway" else "medium",
                        {"corridor": corr, "openings": [lst[i]["id"], lst[j]["id"]], "distance_m": r1(d), "min_m": thr},
                        f"{'快速路' if cls == 'expressway' else '主干路'}开口过密：{r1(d)} m < {thr:.0f} m",
                        "合并/取消过密开口；快速路相邻出入口 ≥1000 m，主干路沿街开口 ≥150 m")

    # freight through residential
    zones = []
    unverified_zones = 0
    for i, z in enumerate(_geometry_rows(data.get("zones"))):
        if not isinstance(z, dict):
            unverified_zones += 1
            continue
        kind = str(z.get("kind", z.get("type", ""))).lower()
        if "resident" not in kind and "居住" not in kind and kind not in ("r", "residential"):
            continue
        poly = _residential_polygon(_geometry_input(z, "polygon", "points"))
        if poly is None:
            unverified_zones += 1
            continue
        zones.append({"id": str(z.get("id", f"z{i}")), "polygon": poly})
    freight_conflicts = 0
    freight_checked_routes = freight_unverified_routes = 0
    flows = _geometry_input(data, "industrial_flows", "freight_flows")
    for i, fl in enumerate(_geometry_rows(flows)):
        if not isinstance(fl, dict):
            freight_unverified_routes += 1
            continue
        fid = _fidelity(fl)
        if fid:
            geom_flags.add(fid)
        raw_path = _geometry_input(fl, "path", "points")
        used_endpoints = raw_path is None
        pts = _geometry_points([fl.get("from"), fl.get("to")] if used_endpoints else raw_path, 2)
        if pts is None:
            freight_unverified_routes += 1
            continue
        if used_endpoints and fid not in ("ENDPOINTS_ONLY", "UNOBSERVABLE"):
            fid = "ENDPOINTS_ONLY"
            geom_flags.add(fid)
        ends_only = fid in ("ENDPOINTS_ONLY", "UNOBSERVABLE")
        vol = _nonnegative_number(fl.get("vehicles_per_day", fl.get("volume")))
        if vol is None or not zones:
            freight_unverified_routes += 1
            continue
        if ends_only or unverified_zones:
            freight_unverified_routes += 1
        else:
            freight_checked_routes += 1
        if vol < freight_threshold:
            continue
        if ends_only:
            unverified_geom_checks += 1
        for z in zones:
            if polyline_intersects_polygon(pts, z["polygon"]):
                freight_conflicts += 1
                ents = {"flow_id": fl.get("id", f"f{i}"), "zone_id": z["id"], "vehicles_per_day": r1(vol)}
                detail = "工业货运流穿越居住片区"
                if ends_only:
                    ents.update({"geometry_fidelity": fid or "ENDPOINTS_ONLY", "requires_manual_review": True,
                                 "distance_basis": "straight_chord_endpoints"})
                    detail += "（仅端点弦线近似，真实曲线走向需人工截图复核）"
                add("FREIGHT_THROUGH_RESIDENTIAL", "high", ents, detail,
                    "货运改走独立高速/货运专线；工业区独立接高速/货运站，客货分离")
                break
    # edges with freight_flow
    for i, e in enumerate(_geometry_rows(data.get("edges"))):
        if not isinstance(e, dict):
            freight_unverified_routes += 1
            continue
        fid = _fidelity(e)
        raw_path = _geometry_input(e, "curve", "points")
        used_endpoints = raw_path is None
        if used_endpoints:
            raw_path = [e.get("start", e.get("from")), e.get("end", e.get("to"))]
        pts = _geometry_points(raw_path, 2)
        if used_endpoints and fid not in ("ENDPOINTS_ONLY", "UNOBSERVABLE") and (source_aligned or pts is not None):
            fid = "ENDPOINTS_ONLY"
        if fid:
            geom_flags.add(fid)
        if "freight_flow" not in e and "truck_volume" not in e:
            continue
        ff = _nonnegative_number(e.get("freight_flow", e.get("truck_volume")))
        if ff is None or not zones or pts is None:
            freight_unverified_routes += 1
            continue
        ends_only = fid in ("ENDPOINTS_ONLY", "UNOBSERVABLE")
        if ends_only or unverified_zones:
            freight_unverified_routes += 1
        else:
            freight_checked_routes += 1
        if ff < freight_threshold:
            continue
        if ends_only:
            unverified_geom_checks += 1
        for z in zones:
            if polyline_intersects_polygon(pts, z["polygon"]):
                freight_conflicts += 1
                ents = {"edge_id": str(e.get("id", f"e{i}")), "zone_id": z["id"], "vehicles_per_day": r1(ff)}
                detail = "货运车流经过居住片区路段"
                if ends_only:
                    ents.update({"geometry_fidelity": fid or "ENDPOINTS_ONLY", "requires_manual_review": True,
                                 "distance_basis": "straight_chord_endpoints"})
                    detail += "（仅端点弦线近似，真实曲线走向需人工截图复核）"
                add("FREIGHT_THROUGH_RESIDENTIAL", "high", ents, detail,
                    "设置重卡禁行/绕行货运通道，工业与居住之间避免共线")
                break

    geometry_fidelity = None
    if "ENDPOINTS_ONLY" in geom_flags:
        geometry_fidelity = "ENDPOINTS_ONLY"
    elif "UNOBSERVABLE" in geom_flags:
        geometry_fidelity = "UNOBSERVABLE"
    requires_manual_review = bool(geometry_fidelity in ("ENDPOINTS_ONLY", "UNOBSERVABLE"))
    geometry_unverified = requires_manual_review
    geometry_status = sc.UNOBSERVABLE if requires_manual_review else ("OBSERVED" if geom_flags else None)
    freight_status = "OBSERVED" if freight_checked_routes and not freight_unverified_routes else sc.UNOBSERVABLE
    if requires_manual_review:
        advisories.append({
            "code": "ROAD_GEOMETRY_ENDPOINTS_ONLY_MANUAL_REVIEW",
            "detail": f"道路/货运几何仅为端点弦线（{geometry_fidelity}），无法确认真实曲线穿区与开口位置；未触发冲突≠安全",
            "action": "人工截图/游戏内面板复核曲线段与居住片区相对位置；拓扑与长度检查仍有效，几何结论不得按直线绿灯光放行",
        })

    # 清单只列前 max_issues 条，没车和一直没客的线排在同级最前，免得被成片的“客流偏低”挤掉。
    first = {"LINE_NO_VEHICLES": 0, "LINE_NO_PASSENGERS": 1}
    issues.sort(key=lambda x: (SEV.get(x["severity"], 9), first.get(x["code"], 2), x["code"], str(x["entities"].get("line_id", ""))))
    health_ok = _health_ok_from_issues(issues)
    counts: dict[str, int] = {}
    for it in issues:
        counts[it["severity"]] = counts.get(it["severity"], 0) + 1
    result = {
        "ok": True,
        "health_ok": health_ok,
        "city_health_ok": health_ok,
        "summary": {
            "lines": len(lines), "stops": len(stops), "high_load_lines": high_cnt, "low_utilization_lines": low_cnt,
            "lines_without_passengers": None if empty_lines is None else [f"{i['entities']['line']}：{i['fix']}" for i in empty_lines],
            "lines_without_vehicles": None if idle_lines is None else [f"{i['detail']}。建议：{i['fix']}" for i in idle_lines],
            "transfer_walk_issues": transfer_issues, "rail_feeder_gaps": feeder_gaps,
            # 原生快照没有匝道属性和货运流线时这两项没查过，写 None，不写 0。
            "dense_openings": None if source_aligned and "highway_openings" not in data else dense_openings,
            "freight_residential_conflicts": (None if not (freight_conflicts or freight_checked_routes
                                                           or freight_unverified_routes) else freight_conflicts),
            "freight_residential_checked_routes": freight_checked_routes,
            "freight_residential_unverified_routes": freight_unverified_routes,
            "freight_residential_unverified_zones": unverified_zones,
            "freight_residential_check_status": freight_status,
            "geometry_fidelity": geometry_fidelity, "road_centerline_geometry": geometry_fidelity,
            "geometry_status": geometry_status, "geometry_unverified_checks": unverified_geom_checks,
            "geometry_manual_review_required": requires_manual_review,
            "manual_review_required": requires_manual_review,
            "geometry_unverified": geometry_unverified,
            "health_ok": health_ok, "city_health_ok": health_ok,
            "issues_total": len(issues), "issues_shown": min(len(issues), max_issues), "by_severity": counts,
        },
        "geometry_fidelity": geometry_fidelity,
        "road_centerline_geometry": geometry_fidelity,
        "geometry_status": geometry_status,
        "manual_review_required": requires_manual_review,
        "geometry_unverified": geometry_unverified,
        "thresholds": {"high_utilization_pct": high_util * 100, "low_utilization_pct": low_util * 100,
                       "max_transfer_walk_m": max_walk_m, "expressway_opening_m": expressway_opening_m,
                       "arterial_opening_m": arterial_opening_m, "freight_threshold": freight_threshold},
        "lines": line_out[:20],
        "observability": sc.observability_for_script("audit_multimodal_transit"),
        "advisories": advisories,
        "issues": issues[:max_issues],
    }
    return _attach_identity(result, city=city_name, save_id=save_id, run_id=run_id,
                            synthetic=synthetic, revision=revision)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="多式联运转运/公交客流/枢纽换乘/高速开口/货运穿城 体检（精简 JSON）")
    ap.add_argument("--input", "-i", default=None, help="输入 JSON；省略或 - 为 stdin")
    ap.add_argument("--out", "-o", default=None, help="输出 JSON（默认 stdout）")
    ap.add_argument("--high-util", type=float, default=0.90, help="高负载利用率阈值（默认 0.90）")
    ap.add_argument("--low-util", type=float, default=0.30, help="低效线路利用率阈值（默认 0.30）")
    ap.add_argument("--max-walk-m", type=float, default=150.0, help="最大换乘步行距离 m（默认 150）")
    ap.add_argument("--freight-threshold", type=float, default=50.0, help="货运穿城冲突日车次阈值（默认 50）")
    ap.add_argument("--max-issues", type=int, default=40, help="最多输出问题条数（默认 40）")
    ap.add_argument("--city", default=None, help="城市显示名（仅展示）")
    ap.add_argument("--save-id", default=None, help="存档唯一 ID（必填）")
    ap.add_argument("--run-id", default=None, help="本轮运行 ID（缺省自动生成）")
    ap.add_argument("--synthetic", nargs="?", const="true", default=None,
                    help="显式 synthetic 标记（--synthetic 或 --synthetic true/false；必填）")
    ap.add_argument("--revision", default=None, help="存档 revision 元数据（与输入快照核对并原样输出）")
    ap.add_argument("--allow-legacy", action="store_true",
                    help="仅诊断：缺省身份场景显式放行，输出 diagnostic_only=true，不得作为正式审计成果")
    args = ap.parse_args(argv)
    data = load_json(args.input)
    ident_info = _resolve_cli_identity(data, args, auto_prefix="transit")
    identity = ident_info["identity"]
    missing_only = bool(ident_info["missing"]) and not ident_info["conflicts"]
    legacy_bypass = bool(missing_only and args.allow_legacy)
    if ident_info["status"] != "OK" and not legacy_bypass:
        err = _identity_error_payload(identity, ident_info["errors"], ident_info["details"],
                                      ident_info["status"], diagnostic_only=bool(args.allow_legacy))
        dump_json(err, args.out)
        return 2
    res = audit(data, high_util=args.high_util, low_util=args.low_util, max_walk_m=args.max_walk_m,
                freight_threshold=args.freight_threshold, max_issues=args.max_issues,
                save_id=identity["save_id"], run_id=identity["run_id"],
                synthetic=identity["synthetic"], revision=identity["revision"])
    if args.allow_legacy:
        res["legacy_diagnostic"] = True
        res["diagnostic_only"] = True
        res["identity"] = identity
    dump_json(res, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
