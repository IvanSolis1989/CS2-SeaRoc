"""Versioned native ordinary-car connections at two-road nodes."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Iterable

BRIDGE_VERSION = "0.9.0-searoc.13"
NATIVE_CONTINUITY_VERSIONS = (BRIDGE_VERSION, "0.9.0-searoc.14", "0.9.0-searoc.15")
FIELD = "vehicle_continuity"
ROAD_GRAPH = "/city/road-graph"
Ref = tuple[int, int]


class ContinuityError(ValueError):
    code = "PILOT_CONTINUITY_UNVERIFIED"


def entity(value: Any) -> Ref:
    if (not isinstance(value, dict) or any(type(value.get(k)) is not int or value[k] <= 0 for k in ("index", "version"))):
        raise ContinuityError("缺正整数 index/version 的原生实体引用")
    return value["index"], value["version"]


def eligible(node: dict, connected: dict) -> bool:
    return (type(node.get("roadsConnected")) is int and node["roadsConnected"] == 2
            and type(node.get("segmentsConnected")) is int and node["segmentsConnected"] == 2
            and node.get("partOfBuilding") is False and node.get("outsideConnection") is False
            and node.get("trafficLights") is False and node.get("roundabout") is False and len(connected) == 2)


def native_version(facts: Any) -> bool:
    return isinstance(facts, dict) and facts.get("bridgeVersion") in NATIVE_CONTINUITY_VERSIONS


def read_nodes(read: Callable[..., dict], refs: Iterable[Ref]) -> list[dict]:
    return [read(ROAD_GRAPH, continuityNodeIndex=index, continuityNodeVersion=version) for index, version in sorted(refs)]


def node_ref(record: Any) -> Ref:
    if not isinstance(record, dict) or not isinstance(record.get("vehicleContinuity"), dict):
        raise ContinuityError("缺原生 vehicleContinuity 响应")
    return entity(record["vehicleContinuity"].get("node"))


def _direction(end: str, *, inbound: bool) -> str:
    return "start_to_end" if (end == "end") == inbound else "end_to_start"


def verify(records: Any, nodes: dict, edges: dict, scene: dict, *, expected: Iterable[Ref] | None = None) -> tuple[dict, str]:
    """Check exact same-scene edge/owner/direction. Preserve negative evidence in the fingerprint."""
    if not isinstance(records, list) or not records or scene.get("paused") is not True:
        raise ContinuityError("二度节点需要非空记录和实际暂停现场")
    result, signatures = {}, []
    stamp = {"frameIndex": scene["frame"], **{k: scene["identity"][k] for k in
             ("sessionGuid", "loadGeneration", "editsSinceCheckpoint")}}
    for record in records:
        index, version = ref = node_ref(record)
        body = record["vehicleContinuity"]
        node, connected = nodes.get(index, {}), edges.get(index, {})
        if (record.get("sameFrame") is not True
                or any(type(record.get(k)) is not type(v) or record[k] != v for k, v in stamp.items())
                or entity(node.get("node")) != ref or not eligible(node, connected) or index in result):
            raise ContinuityError(f"节点 {index}:{version} 与同帧同载入二度路网实体不符")
        if (body.get("complete") is not True or "reason" not in body or body["reason"] is not None
                or "owner" not in body or body["owner"] is not None or any(type(body.get(k)) is not int or body[k] != 2
                    for k in ("roadsConnected", "segmentsConnected"))
                or not isinstance(body.get("edges"), list) or len(body["edges"]) != 2 or not isinstance(body.get("movements"), list)):
            raise ContinuityError(f"节点 {index}:{version} 原生二度车道连接不完整：{body.get('reason')!r}")
        ends = {}
        for row in body["edges"]:
            if not isinstance(row, dict):
                raise ContinuityError(f"节点 {index}:{version} 原生路段行无效")
            edge = entity(row.get("edge"))
            end = row.get("nodeEnd")
            if (edge not in connected or edge in ends or end not in ("start", "end") or "owner" not in row
                    or row["owner"] is not None or connected[edge].get("partOfBuilding") is not False
                    or connected[edge].get(f"{end}Node") != index or connected[edge].get(
                        "endNode" if end == "start" else "startNode") == index):
                raise ContinuityError(f"节点 {index}:{version} 路段所有权、端向或实体不符")
            ends[edge] = end
        pairs, movements, connectors = set(), [], set()
        for row in body["movements"]:
            if not isinstance(row, dict):
                raise ContinuityError(f"节点 {index}:{version} 原生转接行无效")
            source, target = (entity(row.get(k)) for k in ("fromEdge", "toEdge"))
            start, finish, connector = (entity(row.get(k)) for k in ("fromLane", "toLane", "connectorLane"))
            if (source not in ends or target not in ends or source == target or len({start, finish, connector}) != 3
                    or connector in connectors or entity(row.get("connectorOwner")) != ref
                    or entity(row.get("fromLaneOwner")) != source or entity(row.get("toLaneOwner")) != target
                    or row.get("fromDirection") != _direction(ends[source], inbound=True)
                    or row.get("toDirection") != _direction(ends[target], inbound=False)
                    or type(row.get("allowed")) is not bool):
                raise ContinuityError(f"节点 {index}:{version} 车道实体、版本、所有权或实际行驶方向不符")
            connectors.add(connector)
            allowed = row["allowed"]
            movements.append((source, target, start, finish, connector, allowed))
            if allowed:
                pairs.add((source, target))
        result[index] = pairs
        signatures.append((ref, sorted(ends.items()), sorted(movements)))
    if expected is not None and {ref for ref, *_ in signatures} != set(expected):
        raise ContinuityError("二度节点原生回读数量或 index/version 与指定范围不符")
    encoded = json.dumps(sorted(signatures), separators=(",", ":")).encode("ascii")
    return result, hashlib.sha256(encoded).hexdigest()
