#!/usr/bin/env python3
"""audit_road_hierarchy.py — CS2 路网合规与韧性体检（精简 JSON）。

检查项：
  1. 主干道交叉口过密（小于最小间距，默认 400 m）
  2. 支路违规直连主干道 / 快速路
  3. 断头路（本地/集散道路端点，排除 external 与 cul_de_sac_allowed）
  4. 快速路/主干路开口过密（highway_openings/corridor）
  5. [图论] 短路段排队溢出高危（<80 m 或排队长度超过路段存储）
  6. [图论] 单点故障：割边（Bridge）与割点（Articulation）导致片区断联
  7. [图论] 过境捷径：外部出入口之间的最短路穿越市中心且短于外环绕行（没有分区也没给 city_center_m 时不适用）
地图自带道路（native=true）的结构问题最高记 high；短路段只有实测排队达到段长才记 critical。

输入（文件或 stdin）：
{
  "nodes": [{"id":"n1","x":0,"z":0,"signalized":true}],
  "edges": [{"id":"e1","from":"n1","to":"n2","class":"arterial",
             "name":"Main Ave","lanes":6,"speed_limit":50,"ramp":false,
             "curve":[[0,0],[100,0],[200,0]]}],
  "zones": [{"id":"z1","kind":"residential","polygon":[[x,z],...]}],
  "traffic": {"edges":[{"id":"e1","v_c":0.95,"queue_m":180}]},
  "external_connections": ["n101", "n205"],
  "city_center_m": [1000,1000], "area_km2": 4.0
}
坐标单位：米（z 轴作为平面第二轴）。class 可用 expressway|arterial|collector|local 或自动从 prefab/name 推断。
traffic.edges 中可另附 v_c 和实测 queue_m。缺失实测时，回溢告警将 queue_m 留空，
有效 v_c 推算的长度另存 estimated_queue_m。
"""
from __future__ import annotations

import argparse
import heapq
import math
import sys
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (CLASS_CN, clean_id, dump_json, load_json, norm_class, num, parse_bool, point,  # noqa: E402
                     polyline_length, polyline_intersects_polygon, r1, r2, raw_identity_values,
                     with_identity)
import source_contract as sc  # noqa: E402


def _auto_run_id(prefix: str = "road") -> str:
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

SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
DEFAULT_BUFFER = {"industry": 400, "heavy_industry": 800, "landfill": 1000, "incinerator": 1000, "power_plant": 800,
                  "recycling": 300, "sewage": 300, "substation": 100, "port": 500, "freight": 500, "wind_turbine": 300}
AIR_KINDS = {"industry", "heavy_industry", "landfill", "incinerator", "power_plant", "recycling", "sewage", "port", "freight"}
_UNVERIFIED_GEOM = {"ENDPOINTS_ONLY", "UNOBSERVABLE", sc.UNOBSERVABLE}


def _geometry_fidelity(obj: dict) -> str | None:
    """Read geometry fidelity markers (ENDPOINTS_ONLY / UNOBSERVABLE / OBSERVED)."""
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


def _front_edges(g: dict, sites: list[dict]) -> list[int | None]:
    """每栋建筑门前的那条路：进深可及范围内最近的非快速路路段（按端点弦线）。"""
    coords, streets = g["coords"], []
    for k, e in enumerate(g["edges"]):
        if e["class"] == "expressway" or e["u"] not in coords or e["v"] not in coords:
            continue
        ax, az = coords[e["u"]]
        bx, bz = coords[e["v"]]
        dx, dz = bx - ax, bz - az
        streets.append((k, ax, az, dx, dz, dx * dx + dz * dz,
                        min(ax, bx), max(ax, bx), min(az, bz), max(az, bz)))
    out: list[int | None] = []
    for site in sites:
        x, z, best, found = site["x"], site["z"], site["reach_m"], None
        for k, ax, az, dx, dz, span, min_x, max_x, min_z, max_z in streets:
            if min_x - x > best or x - max_x > best or min_z - z > best or z - max_z > best:
                continue
            t = 0.0 if span == 0 else max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / span))
            distance = math.hypot(x - ax - t * dx, z - az - t * dz)
            if distance <= best:
                best, found = distance, k
        out.append(found)
    return out


def _forced_freight(g: dict, sites: list[dict], fronts: list[int | None],
                    gateways: list[str]) -> tuple[int, list[dict]] | None:
    """工业建筑去任何外联出入口是否都得走住宅门前的路。只看路网连通，不推车流量和选路。

    返回 (查过的工业建筑数, 绕不开的建筑)；工业、住宅或外联缺一项就没法查。
    """
    homes = {k for site, k in zip(sites, fronts) if site["kind"] == "residential" and k is not None}
    works = [(site, k) for site, k in zip(sites, fronts) if site["kind"] == "industrial" and k is not None]
    if not homes or not works or not gateways:
        return None

    def reach(banned: set[int]) -> set[str]:
        seen, stack = set(gateways), list(gateways)
        while stack:
            for nb, k in g["adj"].get(stack.pop(), []):
                if k not in banned and nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        return seen

    open_nodes, clear_nodes = reach(set()), reach(homes)
    checked, forced = 0, []
    for site, k in works:
        e = g["edges"][k]
        if e["u"] not in open_nodes and e["v"] not in open_nodes:
            continue  # 本来就没接到外联，归断路检查
        checked += 1
        if k in homes or (e["u"] not in clear_nodes and e["v"] not in clear_nodes):
            forced.append({**site, "edge_id": e["id"], "shared_street": k in homes})
    return checked, forced


def _traffic_measurement(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        measurement = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return measurement if math.isfinite(measurement) and measurement >= 0 else None


def _node_id(v, coords: dict, autogen: list) -> str:
    """Resolve endpoint reference: existing node id, or coordinate dict/list."""
    p = point(v)
    if p is not None and not isinstance(v, str):
        key = f"n@{round(p[0], 1)},{round(p[1], 1)}"
        coords.setdefault(key, p)
        return key
    if isinstance(v, dict) and ("id" in v or "node" in v or "node_id" in v):
        return str(v.get("id", v.get("node", v.get("node_id"))))
    if isinstance(v, str):
        return v
    autogen.append(str(len(autogen)))
    return autogen[-1]


def build_graph(data: dict) -> dict:
    coords: dict[str, tuple[float, float]] = {}
    node_meta: dict[str, dict] = {}
    for n in data.get("nodes") or []:
        nid = str(n.get("id", n.get("node_id", n.get("index"))))
        p = point(n)
        if p:
            coords[nid] = p
        node_meta[nid] = dict(n)

    edges: list[dict] = []
    raw_edges = data.get("edges")
    if raw_edges is None and isinstance(data.get("road_graph"), dict):
        raw_edges = data["road_graph"].get("edges")
    autogen: list[str] = []
    for idx, e in enumerate(raw_edges or []):
        if not isinstance(e, dict):
            continue
        u_raw = e.get("from", e.get("node_a", e.get("source", e.get("start", e.get("a")))))
        v_raw = e.get("to", e.get("node_b", e.get("target", e.get("end", e.get("b")))))
        # endpoints as nested dicts with coordinates or ids
        if isinstance(u_raw, dict):
            if "x" in u_raw and "z" in u_raw:
                u = _node_id(u_raw, coords, autogen)
            else:
                u = str(u_raw.get("id", u_raw.get("node", u_raw.get("node_id"))))
        else:
            u = _node_id(u_raw, coords, autogen) if u_raw is not None else (autogen.append(str(len(autogen))) or autogen[-1])
        if isinstance(v_raw, dict):
            if "x" in v_raw and "z" in v_raw:
                v = _node_id(v_raw, coords, autogen)
            else:
                v = str(v_raw.get("id", v_raw.get("node", v_raw.get("node_id"))))
        else:
            v = _node_id(v_raw, coords, autogen) if v_raw is not None else (autogen.append(str(len(autogen))) or autogen[-1])
        eid = str(e.get("id", e.get("edge_id", e.get("index", f"e{idx}"))))
        cls = e.get("class") or e.get("road_class")
        if cls:
            cls_n = norm_class(cls)
            if cls_n == "unknown":
                # explicit names
                c = str(cls).lower()
                cls_n = c if c in ("expressway", "arterial", "collector", "local") else norm_class(e.get("prefab"), e.get("name"), e.get("type"))
        else:
            cls_n = norm_class(e.get("prefab"), e.get("name"), e.get("type"), e.get("kind"))
        pts: list[tuple[float, float]] = []
        curve_geometry = False
        for key in ("curve", "points", "centerline", "geometry"):
            seq = e.get(key)
            if isinstance(seq, dict):
                seq = seq.get("coordinates") or []
            if seq:
                pts = [p for p in (point(x) for x in seq) if p is not None]
                if pts:
                    curve_geometry = len(pts) >= 2
                    break
        if len(pts) < 2 and u in coords and v in coords:
            pts = [coords[u], coords[v]]
        if pts:
            coords.setdefault(u, pts[0])
            coords.setdefault(v, pts[-1])
        length = float(e.get("length_m")) if e.get("length_m") is not None else (polyline_length(pts) if len(pts) >= 2 else 0.0)
        st_raw = e.get("start") if isinstance(e.get("start"), dict) else None
        en_raw = e.get("end") if isinstance(e.get("end"), dict) else None
        z_info = e.get("z_layer_info") if isinstance(e.get("z_layer_info"), dict) else None
        if z_info is None and st_raw and en_raw and (("y" in st_raw) or ("y" in en_raw)):
            terrain = data.get("terrain")
            if not isinstance(terrain, dict) and isinstance(data.get("_source"), dict):
                terrain = data["_source"].get("terrain")
            if isinstance(terrain, dict):
                z_info = sc.z_layer_from_road_y({"start": st_raw, "end": en_raw}, terrain)
        z_info = z_info or {}
        edges.append({
            "idx": len(edges), "id": eid, "u": u, "v": v, "class": cls_n,
            "name": e.get("name", e.get("corridor", "")), "lanes": e.get("lanes"),
            "speed_limit": e.get("speed_limit", e.get("speed")), "length_m": length,
            "points": pts, "external": bool(e.get("external")), "ramp": bool(e.get("ramp")),
            "opening": bool(e.get("opening")), "right_in_right_out": bool(e.get("right_in_right_out")),
            "signalized": e.get("signalized"), "oneway": bool(e.get("oneway")), "native": e.get("native") is True,
            "start": st_raw, "end": en_raw,
            "geometry_fidelity": e.get("geometry_fidelity"),
            "road_centerline_geometry": e.get("road_centerline_geometry"),
            "curve_geometry": curve_geometry,
            "z_offset_m": e.get("z_offset_m", z_info.get("z_offset_m")),
            "start_z_offset_m": e.get("start_z_offset_m", z_info.get("start_z_offset_m")),
            "end_z_offset_m": e.get("end_z_offset_m", z_info.get("end_z_offset_m")),
            "nearest_z_layer": e.get("nearest_z_layer", z_info.get("nearest_z_layer")),
            "z_layer": e.get("z_layer", z_info.get("z_layer")),
            "z_within_tolerance": e.get("z_within_tolerance", z_info.get("within_tolerance")),
            "z_status": e.get("z_status", z_info.get("status") or "UNKNOWN"),
            "z_layer_info": z_info or None,
        })

    for nid in coords:
        node_meta.setdefault(nid, {"id": nid})

    adj: dict[str, list[tuple[str, int]]] = defaultdict(list)
    inc: dict[str, list[int]] = defaultdict(list)
    for e in edges:
        adj[e["u"]].append((e["v"], e["idx"]))
        adj[e["v"]].append((e["u"], e["idx"]))
        inc[e["u"]].append(e["idx"])
        inc[e["v"]].append(e["idx"])

    traffic: dict[str, dict] = {}
    tr = data.get("traffic")
    if isinstance(tr, dict):
        tr = tr.get("edges") or tr.get("links") or []
    if isinstance(tr, list):
        for t in tr:
            if isinstance(t, dict):
                traffic[str(t.get("id", t.get("edge_id")))] = t

    return {"coords": coords, "node_meta": node_meta, "edges": edges, "adj": adj, "inc": inc, "traffic": traffic}


def _components(g: dict) -> list[set[str]]:
    seen: set[str] = set()
    comps = []
    for n in g["coords"]:
        if n in seen:
            continue
        stack = [n]
        seen.add(n)
        comp = set()
        while stack:
            cur = stack.pop()
            comp.add(cur)
            for nb, _ in g["adj"].get(cur, []):
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        comps.append(comp)
    return comps


def _tarjan(g: dict) -> tuple[set[int], set[str]]:
    """Return (bridge edge indices, articulation node ids) via DFS low-link."""
    sys.setrecursionlimit(100000)
    disc: dict[str, int] = {}
    low: dict[str, int] = {}
    bridges: set[int] = set()
    arts: set[str] = set()
    timer = [0]

    def dfs(u: str, parent_edge: int) -> None:
        disc[u] = low[u] = timer[0]
        timer[0] += 1
        children = 0
        for v, ei in g["adj"].get(u, []):
            if ei == parent_edge:
                continue
            if v not in disc:
                children += 1
                dfs(v, ei)
                low[u] = min(low[u], low[v])
                if low[v] > disc[u]:
                    bridges.add(ei)
                if parent_edge != -1 and low[v] >= disc[u]:
                    arts.add(u)
            else:
                low[u] = min(low[u], disc[v])
        if parent_edge == -1 and children > 1:
            arts.add(u)

    for n in g["coords"]:
        if n not in disc:
            dfs(n, -1)
    return bridges, arts


def _dijkstra(g: dict, src: str, banned: set[str] | None = None,
              directed: bool = False) -> tuple[dict[str, float], dict[str, tuple[str, int]]]:
    banned = banned or set()
    dist: dict[str, float] = {src: 0.0}
    prev: dict[str, tuple[str, int]] = {}
    pq: list[tuple[float, str]] = [(0.0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, float("inf")) + 1e-9:
            continue
        for v, ei in g["adj"].get(u, []):
            if v in banned:
                continue
            e = g["edges"][ei]
            if directed and e["oneway"] and e["u"] != u:  # 单行路只能从起点开到终点
                continue
            w = e["length_m"] if e["length_m"] > 0 else 1e-6
            nd = d + w
            if nd < dist.get(v, float("inf")) - 1e-9:
                dist[v] = nd
                prev[v] = (u, ei)
                heapq.heappush(pq, (nd, v))
    return dist, prev


def _reconstruct(prev: dict[str, tuple[str, int]], src: str, dst: str) -> tuple[list[str], list[int]]:
    nodes = [dst]
    eids: list[int] = []
    cur = dst
    while cur != src and cur in prev:
        p, ei = prev[cur]
        nodes.append(p)
        eids.append(ei)
        cur = p
    nodes.reverse()
    eids.reverse()
    return nodes, eids


def _brandes_edge_betweenness(g: dict, max_sources: int = 200) -> tuple[dict[int, float], bool, int]:
    """Undirected weighted edge betweenness (Brandes). Samples evenly if |V| > max_sources."""
    from collections import deque
    nodes = sorted(g["coords"].keys())
    n = len(nodes)
    if n < 3:
        return {}, False, n
    if n > max_sources:
        step = n / float(max_sources)
        sources = [nodes[int(i * step)] for i in range(max_sources)]
        approx = True
    else:
        sources = nodes
        approx = False
    ew = {}
    for e in g["edges"]:
        ew[e["idx"]] = e["length_m"] if e["length_m"] > 0 else 1e-6
    eb = defaultdict(float)
    for s in sources:
        S: list[str] = []
        pred: dict[str, list[tuple[str, int]]] = defaultdict(list)
        sigma: dict[str, float] = defaultdict(float)
        sigma[s] = 1.0
        dist: dict[str, float] = {s: 0.0}
        dq = deque([s])
        while dq:
            v = dq.popleft()
            S.append(v)
            for w, ei in g["adj"].get(v, []):
                nd = dist[v] + ew[ei]
                if w not in dist or nd < dist[w] - 1e-9:
                    dist[w] = nd
                    dq.append(w)
                    sigma[w] = sigma[v]
                    pred[w] = [(v, ei)]
                elif abs(nd - dist[w]) <= 1e-9:
                    pred[w].append((v, ei))
                    sigma[w] += sigma[v]
        delta: dict[str, float] = defaultdict(float)
        while S:
            w = S.pop()
            for v, ei in pred[w]:
                c = sigma[v] / sigma[w] if sigma[w] > 0 else 0.0
                contrib = c * (1.0 + delta[w])
                eb[ei] += contrib
                delta[v] += contrib
    k = len(sources)
    denom = max(1.0, float(k * (n - 1)))
    return {ei: val / denom for ei, val in eb.items()}, approx, k


def _closeness_centrality(g: dict, max_sources: int = 400) -> tuple[dict[str, float], bool]:
    """Weighted closeness (integration) per node; WF improved formula; samples if |V| > max_sources."""
    nodes = sorted(g["coords"].keys())
    n = len(nodes)
    if n < 3:
        return {}, False
    if n > max_sources:
        step = n / float(max_sources)
        targets = [nodes[int(i * step)] for i in range(max_sources)]
        approx = True
    else:
        targets = nodes
        approx = False
    out: dict[str, float] = {}
    for s in targets:
        dist, _ = _dijkstra(g, s)
        reach = len(dist) - 1
        if reach <= 0:
            out[s] = 0.0
            continue
        total = sum(v for k, v in dist.items() if k != s)
        if total <= 0:
            out[s] = 0.0
        else:
            out[s] = (reach / total) * (reach / max(1, n - 1))
    return out, approx


def _space_syntax(g: dict, top_n: int = 5, max_sources: int = 200) -> dict:
    coords, edges = g["coords"], g["edges"]
    eb, approx_eb, samples = _brandes_edge_betweenness(g, max_sources=max_sources)
    close, approx_cl = _closeness_centrality(g, max_sources=max(200, max_sources * 2))
    eb_sorted = sorted(eb.items(), key=lambda kv: -kv[1])[:max(1, top_n)]
    hi_edges = []
    for ei, val in eb_sorted:
        if val <= 0:
            continue
        e = edges[ei]
        hi_edges.append({
            "edge_id": e["id"], "class": e["class"], "name": e["name"], "length_m": r1(e["length_m"]),
            "betweenness": round(val, 5), "share_of_max_pct": 100.0,
            "advice": "高穿行度高危动脉：禁止沿街划商业/高密住宅、禁止布设开启桥/临时施工/路侧停车；优先立体分流或设公交专用道",
        })
    if eb_sorted and eb_sorted[0][1] > 0:
        topv = eb_sorted[0][1]
        for h in hi_edges:
            h["share_of_max_pct"] = r1(100.0 * (h["betweenness"] or 0) / topv) if topv else 0.0
    cl_sorted = sorted(close.items(), key=lambda kv: -kv[1])[:max(1, top_n)]
    hi_nodes = []
    for nid, val in cl_sorted:
        if val <= 0:
            continue
        p = coords[nid]
        hi_nodes.append({
            "node_id": nid, "x": r1(p[0]), "z": r1(p[1]), "x_snap_m": r1(round(p[0] / 8.0) * 8.0), "z_snap_m": r1(round(p[1] / 8.0) * 8.0),
            "closeness": round(val, 5), "degree": len(g["adj"].get(nid, [])),
            "advice": "高整合度天然中心：优先作为核心轨交枢纽/CBD/公交枢纽选址，禁止布置重污染或纯低密住宅",
        })
    return {
        "method": "Brandes edge betweenness + weighted closeness (integration); 1 格 = 8 m",
        "approximate": bool(approx_eb or approx_cl), "betweenness_sources": samples,
        "high_betweenness_arteries": hi_edges,
        "high_integration_centers": hi_nodes,
    }


def audit(data: dict, *, min_arterial_spacing: float = 400.0, min_expressway_opening: float = 1000.0,
          min_arterial_opening: float = 150.0, short_link_max_m: float = 80.0, center_radius_m: float = 600.0,
          min_saving_pct: float = 3.0, min_isolated_nodes: int = 3, max_issues: int = 40,
          landuse_check: bool = False, syntax_top_n: int = 5, syntax_samples: int = 200,
          save_id: str | None = None, run_id: str | None = None,
          synthetic: bool | str | None = None, revision: str | None = None) -> dict:
    data = sc.normalize_snapshot(data)
    city_name = _city_from_data(data)
    g = build_graph(data)
    coords, edges, adj, inc, meta = g["coords"], g["edges"], g["adj"], g["inc"], g["node_meta"]
    issues: list[dict] = []

    def add(code: str, severity: str, entities: dict, detail: str, fix: str) -> None:
        issues.append({"code": code, "severity": severity, "entities": entities, "detail": detail, "fix": fix})

    def structural(*involved: int) -> str:
        """路网结构问题的严重度：涉及的路段全是地图自带时，不是玩家造成的，不拦施工。"""
        return "high" if all(edges[k]["native"] for k in involved) else "critical"

    edges_by_node: dict[str, list[int]] = inc

    def is_bend(n: str) -> bool:
        """只是一条路中间的接头（弧线与直线相接、长路拆段），没有别的路相交，也没有信号灯，不算路口。"""
        incs, m = edges_by_node.get(n, []), meta.get(n, {})
        return (len(incs) == 2 and incs[0] != incs[1] and num(m.get("roadsConnected")) <= 2
                and not any(m.get(key) for key in ("signalized", "external", "gateway", "roundabout")))

    def stretch(k: int, same_class: bool, enough: float) -> tuple[list[int], str, str]:
        """从路段 k 往两头越过接头，走到真正的路口：(沿途路段, 起点, 终点)。累计够 enough 米就不再走。"""
        path, ends, total = [k], [edges[k]["u"], edges[k]["v"]], edges[k]["length_m"]
        for side in (0, 1):
            here = k
            while total < enough and is_bend(ends[side]):
                a, b = edges_by_node[ends[side]]
                here = b if a == here else a
                if here in path or same_class and edges[here]["class"] != edges[k]["class"]:
                    break
                path = [here, *path] if side == 0 else [*path, here]
                total += edges[here]["length_m"]
                ends[side] = edges[here]["v"] if edges[here]["u"] == ends[side] else edges[here]["u"]
        return path, ends[0], ends[1]

    # 1) arterial spacing
    close_pairs = 0
    measured: set[int] = set()
    for k, e in enumerate(edges):
        if e["class"] != "arterial" or k in measured:
            continue
        if e["length_m"] <= 0:
            continue
        path, u, v = stretch(k, True, min_arterial_spacing)
        length = sum(edges[i]["length_m"] for i in path)
        if length < min_arterial_spacing:
            measured.update(path)
        if u == v and is_bend(u):
            continue  # 自成一圈的路，上面没有路口
        def is_junction(n: str) -> bool:
            incs = edges_by_node.get(n, [])
            art = sum(1 for k in incs if edges[k]["class"] == "arterial")
            ramps = sum(1 for k in incs if edges[k]["class"] == "expressway")
            sig = meta.get(n, {}).get("signalized")
            return (art >= 2 or sig is True) and ramps == 0
        if is_junction(u) and is_junction(v) and length < min_arterial_spacing:
            close_pairs += 1
            add("ARTERIAL_INTERSECTION_SPACING_LOW", "high",
                {"edge_id": e["id"], "from": u, "to": v, "length_m": r1(length), "min_m": min_arterial_spacing,
                 **({"path_edges": [edges[i]["id"] for i in path]} if len(path) > 1 else {})},
                f"主干路交叉口间距 {r1(length)} m < {min_arterial_spacing:.0f} m",
                "合并过密支路接口或迁改主干路交叉口；中心区困难条件不得小于 400 m（50 格）")

    # 2) illegal direct connections
    local_art = 0
    local_exp = 0
    for e in edges:
        if e["class"] == "local":
            for node in (e["u"], e["v"]):
                incs = edges_by_node.get(node, [])
                expressways = [k for k in incs if k != e["idx"] and edges[k]["class"] == "expressway"]
                has_art = any(edges[k]["class"] == "arterial" for k in incs if k != e["idx"])
                if expressways:
                    local_exp += 1
                    add("LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY", structural(e["idx"], *expressways),
                        {"edge_id": e["id"], "node": node, "class": CLASS_CN["local"]},
                        "支路直接接入快速路节点", "取消该接口；支路只接次干路，快速路仅通过立交匝道接主干路/辅路")
                elif has_art:
                    local_art += 1
                    roro = e["right_in_right_out"] or bool(meta.get(node, {}).get("right_in_right_out"))
                    add("LOCAL_DIRECTLY_CONNECTS_ARTERIAL", "medium" if roro else "high",
                        {"edge_id": e["id"], "node": node, "right_in_right_out": roro},
                        "支路直接接入主干路节点" + ("（已标右进右出，仍需间距≥150 m）" if roro else ""),
                        "改为接入次干路；确需接入时仅右进右出、间距 ≥150 m（19 格）且不得设于交叉口功能区")
        es = str(e.get("signalized", "")).lower()
        if e["right_in_right_out"] and e["class"] == "local":
            pass

    # 3) dead ends
    dead_ends: list[str] = []
    for n, incs in edges_by_node.items():
        if len(incs) == 1 and not g["adj"].get(n):
            pass
    for n in coords:
        nb = adj.get(n, [])
        if len(nb) != 1:
            continue
        e = edges[nb[0][1]]
        if e["class"] not in ("local", "collector"):
            continue
        if meta.get(n, {}).get("external") or meta.get(n, {}).get("gateway") or e["external"]:
            continue
        if meta.get(n, {}).get("cul_de_sac_allowed") or e.get("cul_de_sac_allowed"):
            continue
        dead_ends.append(n)
        add("DEAD_END_ROAD", "low", {"node": n, "edge_id": e["id"], "class": e["class"],
                                      "x": r1(coords[n][0]), "z": r1(coords[n][1])},
            "断头路", "尽量连成环路/网格；必须保留时设回车空间并控制长度；每个街坊至少 2 个对外连接")

    # 4) highway / arterial opening spacing
    opening_issues = 0
    openings_raw = data.get("highway_openings")
    openings: list[dict] = []
    if isinstance(openings_raw, list) and openings_raw:
        for o in openings_raw:
            if isinstance(o, dict):
                p = point(o)
                if p:
                    cls = str(o.get("class", "expressway")).lower()
                    cls = "arterial" if "arterial" in cls or "主干" in cls else "expressway"
                    openings.append({"id": str(o.get("id", f"o{len(openings)}")), "x": p[0], "z": p[1],
                                     "class": cls, "corridor": str(o.get("corridor", o.get("road", "default")))})
    else:
        # derive from ramp/opening edges midpoints
        for e in edges:
            if e["class"] == "expressway" and (e["ramp"] or e["opening"]) and len(e["points"]) >= 2:
                mid = e["points"][len(e["points"]) // 2]
                openings.append({"id": e["id"], "x": mid[0], "z": mid[1], "class": "expressway",
                                 "corridor": e["name"] or "default"})
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for o in openings:
        groups[(o["class"], o["corridor"])].append(o)
    for (cls, corr), lst in groups.items():
        thr = min_expressway_opening if cls == "expressway" else min_arterial_opening
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                d = math.hypot(lst[i]["x"] - lst[j]["x"], lst[i]["z"] - lst[j]["z"])
                if d < thr:
                    opening_issues += 1
                    add("EXPRESSWAY_OPENING_TOO_CLOSE" if cls == "expressway" else "ARTERIAL_OPENING_TOO_CLOSE",
                        "high" if cls == "expressway" else "medium",
                        {"corridor": corr, "openings": [lst[i]["id"], lst[j]["id"]], "distance_m": r1(d), "min_m": thr},
                        f"{'快速路' if cls == 'expressway' else '主干路'}开口间距 {r1(d)} m < {thr:.0f} m",
                        "合并/取消过密开口；快速路相邻出入口 ≥1000 m，主干路沿街开口 ≥150 m")

    # 原生快照读不到匝道属性时 openings 为空，此时开口间距是看不到，不是 0 处问题。
    openings_known = not data.get("_source_aligned") or "highway_openings" in data

    # 5) short-link queue spillback risk
    spill_risks = 0
    traffic = g["traffic"]
    queue_hint = sc.observability_for(["traffic_v_c_queue_lanes_speed"])[0]["manual_check_hint"]
    node_main = {n for n in coords if any(edges[k]["class"] in ("expressway", "arterial", "collector") for k in edges_by_node.get(n, []))}
    for k, e in enumerate(edges):
        length = e["length_m"]
        if length <= 0:
            continue
        t = traffic.get(e["id"], {})
        vc = _traffic_measurement(t.get("v_c", t.get("vc", t.get("saturation"))))
        queue_m = _traffic_measurement(t.get("queue_m", t.get("queue")))
        # 能排队的是两个路口之间的全长；弧线接头不把它切短。实测排队和 v/c 仍按本段算。
        short = length < short_link_max_m and sum(edges[i]["length_m"] for i in stretch(k, False, short_link_max_m)[0]) < short_link_max_m
        queue_over = queue_m is not None and queue_m > length * 0.8
        high_vc = vc is not None and vc >= 0.85
        attaches_major = (e["u"] in node_main) or (e["v"] in node_main) or e["class"] in ("arterial", "expressway")
        if (short and (attaches_major or high_vc)) or (queue_over and attaches_major) or (high_vc and length < short_link_max_m * 1.5):
            spill_risks += 1
            queue_full = queue_m is not None and queue_m >= length
            single_frame = t.get("queue_single_frame") is True
            sev = "critical" if queue_full and not single_frame else ("high" if length < short_link_max_m or high_vc or queue_full else "medium")
            entities = {
                "edge_id": e["id"], "from": e["u"], "to": e["v"], "length_m": r1(length), "storage_cells": r2(length / 8.0),
                "queue_m": None if queue_m is None else r1(queue_m),
                "queue_status": sc.UNOBSERVABLE if queue_m is None else "SINGLE_FRAME" if single_frame else "OBSERVED",
                "estimated_queue_m": None,
                "v_c": None if vc is None else r2(vc), "class": e["class"],
            }
            if queue_m is None:
                entities["manual_check_hint"] = queue_hint
                if vc is not None:
                    entities["estimated_queue_m"] = r1(min(240.0, max(0.0, (vc - 0.7) * 500.0)))
            add("SHORT_LINK_SPILLBACK_RISK", sev, entities,
                f"路段 {r1(length)} m（{r2(length / 8.0)} 格）存在排队回溢风险",
                "延长路段/减少紧邻信号交叉口，进口道不设在该短段；或改为单行/右进右出减少排队空间")

    # 6) bridges & articulation points
    bridges, arts = _tarjan(g)
    # zone assignment
    zones_raw = data.get("zones") or []
    zone_info: list[tuple[str, tuple[float, float]]] = []
    for zi, z in enumerate(zones_raw):
        if not isinstance(z, dict):
            continue
        poly = [p for p in (point(q) for q in (z.get("polygon") or z.get("points") or [])) if p is not None]
        c = point(z)
        if not c and poly:
            c = (sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly))
        if c:
            zone_info.append((str(z.get("id", f"z{zi}")), c))

    def nearest_node(c: tuple[float, float]) -> str | None:
        best, bd = None, float("inf")
        for n, p in coords.items():
            d = math.hypot(p[0] - c[0], p[1] - c[1])
            if d < bd:
                bd, best = d, n
        return best

    zone_nodes = {zid: nearest_node(c) for zid, c in zone_info}
    # 快照没有分区多边形，用有业主的建筑代表用地：记到门前路段较近的一端。
    sites = data.get("built_sites") or []
    fronts = _front_edges(g, sites) if sites else []
    built_at: Counter = Counter()
    for site, k in zip(sites, fronts):
        if k is not None:
            here = (site["x"], site["z"])
            built_at[min((edges[k]["u"], edges[k]["v"]), key=lambda n: math.dist(coords[n], here))] += 1
    component_by_node = {n: component for component in _components(g) for n in component}

    gateways: list[str] = []
    raw_ext = data.get("external_connections") or data.get("gateways") or []
    for x in raw_ext:
        if isinstance(x, dict):
            nid = str(x.get("node", x.get("id", "")))
        else:
            nid = str(x)
        if nid in coords and nid not in gateways:
            gateways.append(nid)
    for n, m in meta.items():
        if (parse_bool(m.get("external")) or parse_bool(m.get("gateway"))) and n in coords and n not in gateways:
            gateways.append(n)
    known_gateways = set(gateways)

    raw_coverage = data.get("coverage")
    coverage = raw_coverage if isinstance(raw_coverage, dict) else {}
    # Match the coverage declarations accepted by validate_snapshot_schema.
    scope_fields = ((coverage, "scope"), (coverage, "coverage_scope"), (data, "coverage_scope"))
    complete_fields = ((coverage, "complete"), (coverage, "coverage_complete"), (data, "coverage_complete"))
    scopes = [fields[key] for fields, key in scope_fields if key in fields]
    completeness = [fields[key] for fields, key in complete_fields if key in fields]
    partial_graph = (
        (raw_coverage is not None and not isinstance(raw_coverage, dict))
        or any(not isinstance(scope, str) or scope.strip().lower() != "full" for scope in scopes)
        or any(flag is not True for flag in completeness)
    )
    if data.get("_source_aligned"):
        partial_graph = partial_graph or not scopes or not completeness

    bridge_risks = 0
    for ei in sorted(bridges):
        e = edges[ei]
        u, v = e["u"], e["v"]
        # BFS from u without bridge
        side: set[str] = set()
        stack = [u]
        seen = {u}
        while stack:
            cur = stack.pop()
            side.add(cur)
            for nb, ke in adj.get(cur, []):
                if ke == ei or nb in seen:
                    continue
                seen.add(nb)
                stack.append(nb)
        other = component_by_node[u] - side
        has_gateway = not known_gateways.isdisjoint(side)
        other_has_gateway = not known_gateways.isdisjoint(other)
        use_gateways = not partial_graph and (has_gateway or other_has_gateway)
        if use_gateways:
            if has_gateway and other_has_gateway:
                continue
            isolated = other if has_gateway else side
            basis = "KNOWN_GATEWAYS_IN_GRAPH"
            detail = "割边：一旦中断，下列一侧在输入图中将失去通往已知网关的路径"
        else:
            isolated = side if len(side) <= len(other) else other
            basis = "TOPOLOGY_ONLY"
            detail = "割边：输入图会分成两侧；以下是较小一侧的拓扑筛查，网关可达性需另行核实"
        z_iso = [zid for zid, zn in zone_nodes.items() if zn in isolated]
        if len(isolated) >= min_isolated_nodes or z_iso:
            bridge_risks += 1
            sev = structural(ei) if use_gateways and z_iso else "high"
            cut = sum(built_at[n] for n in isolated) if sites else None
            add("SINGLE_POINT_OF_FAILURE_BRIDGE", sev,
                {"edge_id": e["id"], "class": e["class"], "length_m": r1(e["length_m"]), "from": u, "to": v,
                 "isolated_nodes": len(isolated), "isolated_zones": z_iso[:6], "isolation_basis": basis,
                 **({} if cut is None else {"isolated_buildings": cut})},
                f"{detail}（{len(isolated)} 个节点、{len(z_iso)} 个片区" + (f"、{cut} 栋建筑" if cut else "") + "）",
                "增设第二条独立通道/环路跨河或跨铁路连接；关键桥隧预留双通道与应急绕行")

    art_risks = 0
    for n in sorted(arts):
        if n not in coords:
            continue
        # test removal impact only if component is big
        if len(component_by_node[n]) < min_isolated_nodes + 2:
            continue
        neighs = [nb for nb, _ in adj.get(n, [])]
        if len(neighs) < 2:
            continue
        # check if removal separates any zone-bearing or >=min_isolated_nodes part
        seen: set[str] = {n}
        pieces = []
        for nb in neighs:
            if nb in seen:
                continue
            part = set()
            stack = [nb]
            seen.add(nb)
            while stack:
                cur = stack.pop()
                part.add(cur)
                for nx, _ in adj.get(cur, []):
                    if nx not in seen:
                        seen.add(nx)
                        stack.append(nx)
            pieces.append(part)
        if len(pieces) < 2:
            continue
        zones_cut = sum(1 for zid, zn in zone_nodes.items() if zn in seen and zn != n)
        max_part = max(len(p) for p in pieces)
        if zones_cut > 0 or any(len(p) >= min_isolated_nodes for p in pieces):
            art_risks += 1
            add("ARTICULATION_POINT_RISK", "high" if zones_cut else "medium",
                {"node": n, "x": r1(coords[n][0]), "z": r1(coords[n][1]), "parts": [len(p) for p in pieces][:6],
                 "zones_beyond": zones_cut},
                "割点：该节点事故/封闭会把路网切成多个互不连通的部分",
                "在割点附近增加跨接道路或环路，分散转弯流量；避免所有跨区交通必经单一节点")

    # 7) through-traffic shortcut
    # Edge flags suggest shortcut endpoints without proving which endpoint is a gateway.
    for e in edges:
        if e["external"]:
            for n in (e["u"], e["v"]):
                if n in coords and n not in gateways:
                    gateways.append(n)
    center = point(data.get("city_center_m") or data.get("center_m") or data.get("city_center"))
    if not center and zone_info:
        center = (sum(c[0] for _, c in zone_info) / len(zone_info), sum(c[1] for _, c in zone_info) / len(zone_info))
    center_nodes = {n for n, p in coords.items() if center and math.hypot(p[0] - center[0], p[1] - center[1]) <= center_radius_m}
    # 有市中心、且外部出入口齐全（全图里不足两个就是没有过境）才算得出来。
    shortcut_computable = bool(center) and (len(gateways) >= 2
                                            or bool(data.get("_source_aligned")) and not partial_graph)
    routes: list[dict] = []
    if len(gateways) >= 2 and center_nodes:
        gateways = gateways[:10]
        for i in range(len(gateways)):
            for j in range(i + 1, len(gateways)):
                if gateways[i] in center_nodes or gateways[j] in center_nodes:
                    continue
                # 单行路分方向，两个方向任一成立就记这一对。
                for a, b in ((gateways[i], gateways[j]), (gateways[j], gateways[i])):
                    dist_full, prev = _dijkstra(g, a, directed=True)
                    if b not in dist_full:
                        continue
                    path_nodes, path_eids = _reconstruct(prev, a, b)
                    touched = [n for n in path_nodes if n in center_nodes]
                    # 全程走快速路穿过中心范围，没有占用城市街道。
                    if not any(edges[k]["class"] != "expressway"
                               and not center_nodes.isdisjoint((edges[k]["u"], edges[k]["v"])) for k in path_eids):
                        continue
                    dist_bypass, _ = _dijkstra(g, a, banned=center_nodes, directed=True)
                    bypass = dist_bypass.get(b)
                    full = dist_full[b]
                    saving_pct = None if bypass is None or bypass <= 0 else (bypass - full) / bypass * 100.0
                    if bypass is None or saving_pct >= min_saving_pct:
                        routes.append({"gateways": [a, b], "path_length_m": r1(full),
                                       "bypass_length_m": None if bypass is None else r1(bypass),
                                       "saving_pct": None if saving_pct is None else r1(saving_pct),
                                       "center_nodes_traversed": len(touched),
                                       "path_edges": [edges[k]["id"] for k in path_eids][:14]})
                        break
    if routes:  # 一条结论带出全部出入口对；第一对给出路径
        first = routes[0]
        # 市中心由建筑位置推出来时，换个算法结论就可能变，只作提醒。
        basis = data.get("city_center_basis")
        add("THROUGH_TRAFFIC_SHORTCUT", "medium" if basis else "high",
            {**first, "routes": len(routes), "gateway_pairs": [route["gateways"] for route in routes],
             **({"center_m": [r1(center[0]), r1(center[1])], "center_basis": basis} if basis else {})},
            f"{len(routes)} 对外部出入口之间存在穿越市中心的捷径" + ("" if first["bypass_length_m"] is not None else "（无外环绕行路径）")
            + (f"；市中心取{basis}，是推算的，换算法可能不成立；按单行方向算路网最短路，不是实测车流" if basis else ""),
            "规划外环/绕城快速通道并提高中心区支路通行阻力（限速/单行/禁货），避免过境交通穿城")
    shortcut_routes = len(routes) if shortcut_computable else None

    # optional land-use freight conflict (data provided)
    freight_conflicts: int | None = None  # 没有货运流线数据时是看不到，不是 0
    if data.get("industrial_flows") and data.get("zones"):
        freight_conflicts = 0
        for fl in data.get("industrial_flows") or []:
            pts = [p for p in (point(q) for q in (fl.get("path") or fl.get("points") or [])) if p is not None]
            if len(pts) < 2:
                p1, p2 = point(fl.get("from")), point(fl.get("to"))
                pts = [p for p in (p1, p2) if p is not None]
            if len(pts) < 2:
                continue
            vol = float(fl.get("vehicles_per_day", fl.get("volume", 0)) or 0)
            if vol < float(fl.get("threshold", 50)):
                continue
            for z in zones_raw:
                if not isinstance(z, dict) or "resident" not in str(z.get("kind", "")).lower():
                    continue
                poly = [p for p in (point(q) for q in (z.get("polygon") or z.get("points") or [])) if p is not None]
                if len(poly) >= 3 and polyline_intersects_polygon(pts, poly):
                    freight_conflicts += 1
                    add("FREIGHT_THROUGH_RESIDENTIAL", "high",
                        {"flow": fl.get("id"), "zone": z.get("id"), "vehicles_per_day": r1(vol)},
                        "工业货运车流穿越居住片区", "货运改走独立快速/主干货运通道，工业区独立接入高速并客货分离")
                    break

    # 没有货运流线时仍能查一件事：工业建筑去外联是否绕不开住宅门前的路。
    forced_result = (_forced_freight(g, sites, fronts, sorted(known_gateways))
                     if sites and not partial_graph else None)
    checked_works, forced = forced_result if forced_result else (None, [])
    if forced:
        cells: dict[tuple[int, int], list[dict]] = defaultdict(list)
        for site in forced:
            cells[(int(site["x"] // 500), int(site["z"] // 500))].append(site)
        clusters = [{"x": round(sum(s["x"] for s in members) / len(members)),
                     "z": round(sum(s["z"] for s in members) / len(members)), "count": len(members),
                     "edge_id": members[0]["edge_id"]}
                    for members in sorted(cells.values(), key=len, reverse=True)[:3]]
        shared = sum(site["shared_street"] for site in forced)
        add("FREIGHT_THROUGH_RESIDENTIAL", "medium",
            {"buildings": len(forced), "checked": checked_works, "shared_street": shared, "clusters": clusters,
             "basis": "network_forced_route"},
            f"{len(forced)} / {checked_works} 栋工业建筑去任何外联都要走住宅门前的路（其中 {shared} 栋与住宅同街）："
            + "、".join(f"({c['x']},{c['z']}) {c['count']} 栋" for c in clusters),
            "给工业区单独接出货运路到主干路或高速，不经住宅街")

    syntax = _space_syntax(g, top_n=syntax_top_n, max_sources=syntax_samples)
    # summary & sorting
    issues.sort(key=lambda x: (SEV_ORDER.get(x["severity"], 9), x["code"], str(x.get("entities", {}).get("edge_id", ""))))
    counts = Counter(i["severity"] for i in issues)
    total_len = sum(e["length_m"] for e in edges)
    area_km2 = data.get("area_km2")
    density = None
    if area_km2 and float(area_km2) > 0:
        density = round(total_len / 1000.0 / float(area_km2), 2)
    class_counts = Counter(e["class"] for e in edges)
    truncated = len(issues) > max_issues
    out_issues = issues[:max_issues]

    # Terrain-relative z-layer audit (never invent an exact layer when outside tolerance)
    z_rows: list[dict] = []
    z_counts: Counter = Counter()
    z_known = z_out = z_unknown = 0
    for e in edges:
        zinfo = e.get("z_layer_info") if isinstance(e.get("z_layer_info"), dict) else {}
        status = e.get("z_status") or zinfo.get("status") or "UNKNOWN"
        z_offset = e.get("z_offset_m") if e.get("z_offset_m") is not None else zinfo.get("z_offset_m")
        nearest = e.get("nearest_z_layer") if e.get("nearest_z_layer") is not None else zinfo.get("nearest_z_layer")
        z_layer = e.get("z_layer") if e.get("z_layer") is not None else zinfo.get("z_layer")
        within = e.get("z_within_tolerance")
        if within is None:
            within = zinfo.get("within_tolerance")
        if status == "OK" and z_layer:
            z_known += 1
            z_counts[z_layer] += 1
        elif status == "UNKNOWN":
            z_unknown += 1
            z_counts["UNKNOWN"] += 1
        else:
            z_out += 1
            z_counts[status] += 1
        z_rows.append({
            "edge_id": e["id"], "z_offset_m": z_offset,
            "start_z_offset_m": e.get("start_z_offset_m", zinfo.get("start_z_offset_m")),
            "end_z_offset_m": e.get("end_z_offset_m", zinfo.get("end_z_offset_m")),
            "nearest_z_layer": nearest, "z_layer": z_layer,
            "within_tolerance": within, "status": status,
            "sample_method": zinfo.get("sample_method"),
            "geometry_fidelity": e.get("geometry_fidelity"),
        })
    endpoints_only_edges = 0
    for e in edges:
        efid = _geometry_fidelity(e)
        if efid is None and not e.get("curve_geometry") and e.get("points"):
            efid = "ENDPOINTS_ONLY"  # only endpoint/node chord is known; curve geometry is unverified
        if efid == sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY:
            endpoints_only_edges += 1
    top_fid = _geometry_fidelity(data)
    geometry_unverified = bool(
        endpoints_only_edges
        or top_fid in _UNVERIFIED_GEOM
        or any(_geometry_fidelity(e) in _UNVERIFIED_GEOM for e in edges)
    )
    if endpoints_only_edges or top_fid == sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY:
        geom_fidelity = sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY
    elif top_fid == "UNOBSERVABLE" or any(_geometry_fidelity(e) == "UNOBSERVABLE" for e in edges):
        geom_fidelity = "UNOBSERVABLE"
    else:
        geom_fidelity = None
    geometry_status = (sc.UNOBSERVABLE if geometry_unverified
                       else ("OBSERVED" if edges else None))
    health_ok = _health_ok_from_issues(issues)
    z_layers = {
        "metric": "z_layer_from_road_y",
        "datum": "relative_to_terrain_m",
        "datum_note": "z_offset_m = road.y - terrain_height(x,z); positive = above terrain",
        "tolerance_m": sc.Z_LAYER_DEFAULT_TOLERANCE_M,
        "edges_total": len(edges),
        "within_tolerance_edges": z_known,
        "out_of_tolerance_edges": z_out,
        "unknown_edges": z_unknown,
        "counts_by_z_layer": dict(z_counts),
        "edges": z_rows[:200],
        "edges_truncated": len(z_rows) > 200,
    }
    geom_fidelity = sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY if endpoints_only_edges else None
    result = {
        "ok": True,
        "health_ok": health_ok,
        "city_health_ok": health_ok,
        "manual_review_required": geometry_unverified,
        "geometry_unverified": geometry_unverified,
        "geometry_status": geometry_status,
        "geometry_fidelity": geom_fidelity,
        "road_centerline_geometry": geom_fidelity,
        "summary": {
            "nodes": len(coords), "edges": len(edges), "total_road_km": round(total_len / 1000.0, 2),
            "road_density_km_per_km2": density,
            "edge_classes": dict(class_counts),
            "issues_total": len(issues), "issues_shown": len(out_issues), "issues_truncated": truncated,
            "by_severity": dict(counts),
            "arterial_spacing_issues": close_pairs, "local_arterial_links": local_art, "local_expressway_links": local_exp,
            "dead_ends": len(dead_ends), "opening_spacing_issues": opening_issues if openings_known else None,
            "spillback_risks": spill_risks, "bridge_risks": bridge_risks, "articulation_risks": art_risks,
            "shortcut_routes": shortcut_routes, "freight_conflicts": freight_conflicts,
            "freight_forced_buildings": None if forced_result is None else len(forced),
            "freight_industrial_checked": checked_works,
            "z_layer_known_edges": z_known, "z_layer_out_of_tolerance_edges": z_out,
            "z_layer_unknown_edges": z_unknown,
            "endpoints_only_edges": endpoints_only_edges,
            "geometry_status": geometry_status,
            "geometry_unverified": geometry_unverified,
            "manual_review_required": geometry_unverified,
            "road_centerline_geometry": geom_fidelity,
            "health_ok": health_ok,
            "city_health_ok": health_ok,
            "syntax_top_betweenness_edge": syntax["high_betweenness_arteries"][0]["edge_id"] if syntax["high_betweenness_arteries"] else None,
            "syntax_top_integration_node": syntax["high_integration_centers"][0]["node_id"] if syntax["high_integration_centers"] else None,
        },
        "thresholds": {
            "min_arterial_spacing_m": min_arterial_spacing, "min_expressway_opening_m": min_expressway_opening,
            "min_arterial_opening_m": min_arterial_opening, "short_link_max_m": short_link_max_m,
            "center_m": None if not center else [r1(center[0]), r1(center[1])], "center_radius_m": center_radius_m,
            "shortcut_min_saving_pct": min_saving_pct, "min_isolated_nodes": min_isolated_nodes,
        },
        "space_syntax": syntax,
        "z_layers": z_layers,
        "geometry_fidelity": geom_fidelity,
        "geometry_fidelity_note": (("ENDPOINTS_ONLY: road geometry uses start/end chords; topology/length remain valid "
                                     "but curve geometry is UNOBSERVABLE") if geom_fidelity == sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY
                                    else ("UNOBSERVABLE: road curve geometry cannot be verified" if geom_fidelity else None)),
        "observability": sc.observability_for_script("audit_road_hierarchy"),
        "issues": out_issues,
    }
    return _attach_identity(result, city=city_name, save_id=save_id, run_id=run_id,
                            synthetic=synthetic, revision=revision)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="CS2 路网国标合规 + 图论韧性体检（短路段溢出/割边割点/过境捷径），输出精简 JSON")
    ap.add_argument("--input", "-i", default=None, help="输入 JSON 路径；省略或 - 为 stdin")
    ap.add_argument("--out", "-o", default=None, help="输出 JSON 路径（默认 stdout）")
    ap.add_argument("--min-arterial-spacing", type=float, default=400.0, help="主干路交叉口最小间距 m（默认 400）")
    ap.add_argument("--min-expressway-opening", type=float, default=1000.0, help="快速路相邻出入口最小间距 m（默认 1000）")
    ap.add_argument("--min-arterial-opening", type=float, default=150.0, help="主干路沿街开口最小间距 m（默认 150）")
    ap.add_argument("--short-link-max-m", type=float, default=80.0, help="短路段阈值 m（默认 80 = 10 格）")
    ap.add_argument("--center-radius", type=float, default=600.0, help="市中心核心半径 m（默认 600）")
    ap.add_argument("--min-saving-pct", type=float, default=3.0, help="穿越市中心路径比外环短多少百分比才报过境捷径（默认 3）")
    ap.add_argument("--min-isolated-nodes", type=int, default=3, help="割边/割点隔离多少节点才报警（默认 3）")
    ap.add_argument("--max-issues", type=int, default=40, help="最多输出问题条数（默认 40，防刷屏）")
    ap.add_argument("--syntax-top-n", type=int, default=5, help="空间句法输出 Top N 高危动脉/天然中心（默认 5）")
    ap.add_argument("--syntax-samples", type=int, default=200, help="大图穿行度采样源点数（默认 200，>节点数则精确计算）")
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
    ident_info = _resolve_cli_identity(data, args, auto_prefix="road")
    identity = ident_info["identity"]
    missing_only = bool(ident_info["missing"]) and not ident_info["conflicts"]
    legacy_bypass = bool(missing_only and args.allow_legacy)
    if ident_info["status"] != "OK" and not legacy_bypass:
        err = _identity_error_payload(identity, ident_info["errors"], ident_info["details"],
                                      ident_info["status"], diagnostic_only=bool(args.allow_legacy))
        dump_json(err, args.out)
        return 2
    res = audit(data, min_arterial_spacing=args.min_arterial_spacing, min_expressway_opening=args.min_expressway_opening,
                min_arterial_opening=args.min_arterial_opening, short_link_max_m=args.short_link_max_m,
                center_radius_m=args.center_radius, min_saving_pct=args.min_saving_pct,
                min_isolated_nodes=args.min_isolated_nodes, max_issues=args.max_issues,
                syntax_top_n=args.syntax_top_n, syntax_samples=args.syntax_samples,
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
