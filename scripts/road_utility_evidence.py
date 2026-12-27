"""Validate the identity and provenance of the native utility observation for one current road."""

from __future__ import annotations

import math
import uuid
from typing import Any

from source_contract import CAPTURE_SESSION_FIELDS, voltage_edge_key
from definition_evidence import BRIDGE_VERSIONS as SCOPED_DEFINITIONS_BRIDGE_VERSIONS
from sim_hold import CLEANUP_WINDOW_VERSION


BRIDGE_VERSION = "0.9.0-searoc.9"
PREVIEW_IMPACT_BRIDGE_VERSION = "0.9.0-searoc.10"
HUB_JOINT_BRIDGE_VERSION = "0.9.0-searoc.12"
HUB_JOINT_DIAGNOSTICS_BRIDGE_VERSION = "0.9.0-searoc.13"
PREVIEW_IMPACT_BRIDGE_VERSIONS = (
    PREVIEW_IMPACT_BRIDGE_VERSION, HUB_JOINT_BRIDGE_VERSION, HUB_JOINT_DIAGNOSTICS_BRIDGE_VERSION, CLEANUP_WINDOW_VERSION,
    *SCOPED_DEFINITIONS_BRIDGE_VERSIONS,
)
NATIVE_BRIDGE_VERSIONS = (BRIDGE_VERSION, *PREVIEW_IMPACT_BRIDGE_VERSIONS)
NETWORKS = ("electricity", "water", "sewage")
NETWORK_STATUSES = ("CONNECTED", "DISCONNECTED", "ADVERSE", "UNOBSERVABLE")
POSITION_M = 0.01  # Unity coordinates also read independently by the road graph.


def _obj(value: Any, field: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{field} 必须是对象")
    return value


def _nat(value: Any) -> bool:
    return type(value) is int and value >= 0


def _guid(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return bool(uuid.UUID(value).int)
    except ValueError:
        return False


def _number(value: Any) -> bool:
    return type(value) is int and value.bit_length() <= 53 or type(value) is float and math.isfinite(value)


def _same_position(left: Any, right: Any) -> bool:
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    a, b = ([p.get(axis) for axis in "xyz"] for p in (left, right))
    return all(map(_number, a + b)) and math.dist(a, b) <= POSITION_M


def validate_target_binding(observation: dict) -> None:
    """Bind the selected road to the old target or the sole replacement, in native direction."""
    actual = _obj(observation.get("observed_road"), "observed_road")
    target = _obj(observation.get("target"), "target")
    old, current = map(voltage_edge_key, (target.get("road"), actual.get("road")))
    after = observation.get("after")
    if old is None or current is None or type(after) is not bool or type(target.get("invert")) is not bool:
        raise ValueError("道路目标实体、方向或观测阶段不可核实")
    prefab = target.get("prefab" if after else "from_prefab")
    if not isinstance(prefab, str) or not prefab.strip() or actual.get("prefab") != prefab:
        raise ValueError("实际道路资产和本阶段目标不符")
    if not after:
        if current != old:
            raise ValueError("施工前实际道路实体与目标不符")
        return
    prior = observation.get("old_entity")
    expected_prior = {"road": actual["road"], "prefab": prefab} if current == old else None
    old_prefab = target.get("from_prefab")
    if (not isinstance(old_prefab, str) or not old_prefab.strip() or old_prefab == prefab
            or "old_entity" not in observation or prior != expected_prior):
        raise ValueError("施工后未证实唯一道路实体已换成目标资产")
    reverse = target["invert"]
    original = ("end", "start") if reverse else ("start", "end")
    ends = ("start", "end")
    if not all(_same_position(actual.get(end), target.get(was)) for end, was in zip(ends, original)):
        raise ValueError("施工后道路和原目标三维端点不符")
    path = target.get("native_path")
    controls = actual.get("controls")
    if (not isinstance(path, list) or len(path) != 2
            or [[actual[end][axis] for axis in "xz"] for end in ends] != actual.get("native_path")
            or actual["native_path"] != (path[::-1] if reverse else path)
            or not isinstance(controls, list) or len(controls) != 6 or not all(map(_number, controls))):
        raise ValueError("施工后道路的原生方向、路径或曲线控制点不可核实")


def _validate_scene(raw: dict, observation: dict) -> None:
    if (observation.get("kind") != "local_traffic_observation" or observation.get("status") != "OBSERVED"
            or observation.get("same_frame") is not True or observation.get("issues") != []
            or raw.get("sameFrame") is not True or raw.get("simulationPaused") is not True):
        raise ValueError("道路和管线回读须同属已核实的暂停帧")
    scene = _obj(observation.get("scene_before"), "scene_before")
    frame = raw.get("frameIndex")
    if (scene != observation.get("scene_after") or scene.get("paused") is not True
            or scene.get("city_loaded") is not True or scene.get("loading") is not False
            or not _nat(frame) or not _nat(scene.get("frame")) or frame != scene["frame"]):
        raise ValueError("管线 frameIndex 与现场暂停帧不符")
    identity = _obj(scene.get("identity"), "scene_before.identity")
    for key in CAPTURE_SESSION_FIELDS:
        valid = _guid if key in ("sessionGuid", "instigatorGuid") else _nat
        if not valid(raw.get(key)) or not valid(identity.get(key)) or raw[key] != identity[key]:
            raise ValueError(f"管线 {key} 与现场读档身份不符或未知")
    session = _obj(observation.get("session"), "session")
    if (session != {"session_guid": raw["sessionGuid"], "load_generation": raw["loadGeneration"], "frame": frame}
            or not _nat(session.get("load_generation")) or not _nat(session.get("frame"))
            or not _nat(observation.get("edits_since_checkpoint"))
            or observation["edits_since_checkpoint"] != raw["editsSinceCheckpoint"]):
        raise ValueError("现场回执的摘要身份不符")
    bridge_version = raw.get("bridgeVersion")
    game_version = raw.get("gameVersion")
    if (bridge_version not in NATIVE_BRIDGE_VERSIONS or bridge_version != observation.get("bridge_version")
            or not isinstance(game_version, str) or not game_version.strip()
            or game_version != observation.get("game_version")):
        raise ValueError("管线回执游戏或桥版本与现场读数不符")


def validate_readback(raw: Any, observation: Any) -> None:
    """Bind the native GET to the independent road graph and state. Raise ValueError on mismatch.

    This validates collection and identity. Operational continuity and asset preservation
    require separate evidence and a separate decision.
    """
    raw = _obj(raw, "road_utility_observation")
    observation = _obj(observation, "local_traffic_observation")
    if type(raw.get("schemaVersion")) is not int or raw["schemaVersion"] != 1 or raw.get("scope") != "CURRENT_ROAD_ONLY":
        raise ValueError("管线回执 schemaVersion 或 scope 不适用于本路段")
    _validate_scene(raw, observation)
    validate_target_binding(observation)
    road = _obj(raw.get("road"), "road")
    actual = observation["observed_road"]
    native_length, rounded_length = road.get("nativeCurveLengthM"), actual.get("length_m")
    if (voltage_edge_key(road.get("entity")) != voltage_edge_key(actual.get("road"))
            or road.get("prefab") != actual.get("prefab") or voltage_edge_key(road.get("prefabEntity")) is None):
        raise ValueError("管线回执的道路或资产实体与路网实读不符")
    if (not _number(native_length) or not _number(rounded_length) or native_length <= 0 or rounded_length <= 0
            or abs(native_length - rounded_length) > 0.5):
        raise ValueError("原生 Curve 长度缺失或与道路读数不符")
    nodes = []
    for end in ("start", "end"):
        endpoint = _obj(road.get(end), f"road.{end}")
        node = voltage_edge_key(endpoint.get("entity"))
        if (node is None or node != voltage_edge_key(actual.get(end + "_node"))
                or not _same_position(endpoint.get("position"), actual.get(end))):
            raise ValueError(f"管线回执的 {end} 节点或三维坐标与路网实读不符")
        nodes.append(node)
    if nodes[0] == nodes[1]:
        raise ValueError("管线回执的道路两端须为不同节点")
    networks = _obj(raw.get("networks"), "networks")
    for name in NETWORKS:
        network = _obj(networks.get(name), f"networks.{name}")
        if network.get("status") not in NETWORK_STATUSES:
            raise ValueError(f"network.{name}.status 缺失或未知")
    _obj(raw.get("attachments"), "attachments")
    for key in ("solverFreshness", "preservation"):
        field = _obj(raw.get(key), key)
        reason = field.get("reason")
        if field.get("status") != "UNOBSERVABLE" or not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"原生端点未提供 {key}，回执必须保留未知及其原因")
