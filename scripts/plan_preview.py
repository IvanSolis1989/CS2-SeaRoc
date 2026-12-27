#!/usr/bin/env python3
"""plan_preview.py — 只预演，不编工单、不落地；一次可以试多个变体。从 plan_executor.py preview 进来，不单独运行。

用法
  plan_executor.py preview --plan P (--phase N | --ids L12 F30 … | --draft 草稿.json) [--vary 变体.json] --out F
                           [--max-seconds 90] [--retain-access-evidence]
会联机：自己取工单锁、短暂停，做完恢复成停下前的样子、释放锁。身份取自 logs/snapshot/audit_summary.json，体检红灯也能预演。
到时没跑完就先收尾，用同一条命令再跑一次会接着做（认 --out 里的记录；方案、草稿、变体或 revision 变了就从头来）。

--ids 是方案里的编号；写节点就预演接在它上面的线。--draft 和方案条目同格式：
  {"nodes": [...], "links": [...], "facilities": [...], "prefabs": {...}}，编号已有的整条替换，没有的新增；
  也可以直接给规划局的分块文件（用它的 set 和 remove）。没写 phase 的沿用原条目的，新条目算最后一期。只在内存里拼，不改方案。
--vary 只写数据，各条的取值全部两两组合，上限 200 个：
  {"vary": [{"id": "N12", "dx": [-8, 0, 8], "elev": {"from": 0, "to": 10, "step": 5}},
            {"ids": ["N3", "N4"], "dz": [-16, 0, 16]}]}     ids 里的一起挪同样的量
  节点：dx、dz（米）、elev（改成这个高程）、delev（在原高程上加减）；线：control_dx、control_dz（挪控制点）；
  设施：dx、dz、rotation；沿路设施和站牌：t、side。原样总是先跑一次作对照，不计入 200 个。

每个变体的结论：过、要批准（会拆到管线等，须市长按清单批准）、不知道（桥没有这种预演、超时、要拆的清单或警告没列全，
或要等同一份里别的东西先建成、先拆掉、先买地）、不过。
环岛里的短段和路口控制要等环铺好、搬迁验收和拆完核对只看现场，这些没有预演，回执里单列。拆设施只看拆不拆得动、会不会连带别的，
线路占用、会不会断供由执行器施工时再核。
“过”只说明游戏现在让建，不代替方案校验、会诊、审批和 TIA。同一批的路互相看得见，别的都只对着现状预演：
还没建的东西之间撞不撞，预演看不出来。
--retain-access-evidence 为选中的港口、机场和接路保留单次原生回执，供离线核对；设施与接路仍分别清除。
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import itertools
import json
import math
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import city_plan  # noqa: E402
import definition_evidence  # noqa: E402
import plan_executor as pe  # noqa: E402
import plan_rework  # noqa: E402
import sim_hold  # noqa: E402
import work_order_lock  # noqa: E402
from _common import dist, identity_of, load_json, now_iso  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MAX_VARIANTS = 200
SHOWN, LINES_MAX, BYTES_MAX = 10, 20, 3000
NETWORK, CONNECT, DEMOLISH = "/build/preview/network", "/build/preview/road/connect", "/build/preview/demolish"
# 只许发这些。逐条列出，新路由要先查过桥源码再加：桥的 HandlePreview 给请求打上预演标记，各工具见到标记只走 Clear、不走
# Apply；没有真预演的路由和旧桥都回 404。正式路由带 dryRun 的一律不用：旧桥有的会忽略它直接改。
PREVIEWS = {
    "/build/road/connect": CONNECT,
    "/build/road/replace": "/build/preview/road/replace",
    "/build/net/replace": "/build/preview/net/replace",
    "/build/upgrade": "/build/preview/upgrade",
    "/build/junction": "/build/preview/junction",
    "/build/demolish": DEMOLISH,
    "/build/place": "/build/preview/place",
    "/build/place/shoreline": "/build/preview/place/shoreline",
    "/build/specialized-area": "/build/preview/specialized-area",
    "/build/zone": "/build/preview/zone",
    "/build/district": "/build/preview/district",
    "/transit/stops/place": "/build/preview/transit/stops/place",
    "/transit/lines/create": "/build/preview/transit/lines/create",
    "/transit/routes/create": "/build/preview/transit/routes/create",
}
PREVIEW_POSTS = frozenset({*PREVIEWS.values(), NETWORK})
SIM_POSTS = frozenset({"/sim/control"})  # 停下和恢复，只给短暂停用
KEEP_PAUSED = frozenset({"PREVIEW_LEFT_TRACE", "PREVIEW_CLEANUP_UNKNOWN", "TOOLS_BUSY", "GAME_RESUMED", "CITY_MISMATCH",
                        "CITY_NOT_READY", "SAVE_ROLLED_BACK", "PAUSE_SCENE_CHANGED", "STOP_LINE", "STOP_LINES_UNVERIFIED",
                        "PAUSE_OWNERSHIP_UNVERIFIED", "PREVIEW_BRIDGE_UNVERIFIED"})
LEGACY_BRIDGES = frozenset({"0.9.0", *(f"0.9.0-searoc.{number}" for number in range(2, 11))})
ACCESS_FACILITIES = frozenset({"airport", "harbor", "cargo_harbor", "cargo_port", "port"})
ACCESS_PLACE = frozenset({PREVIEWS["/build/place"], PREVIEWS["/build/place/shoreline"]})
ACCESS_MAX_CALLS, ACCESS_MAX_ITEMS, ACCESS_MAX_STRING, ACCESS_MAX_BYTES = 128, 120, 640, 128 * 1024

OK, ASK, UNKNOWN, FAIL = "过", "要批准", "不知道", "不过"
RANK = {OK: 0, ASK: 1, UNKNOWN: 2, FAIL: 3}
# 现场还没有这一步要改、要挂的东西，或现装桥做不了：说不上行不行。
NOT_YET = frozenset({"JUNCTION_INCOMPLETE", "APPROACH_NOT_FOUND", "LOT_ROAD_NOT_FOUND", "EXTRACTOR_NOT_FOUND", "UPGRADE_TARGET_NOT_FOUND",
                     "ROADWORK_TARGET_NOT_FOUND", "ROUTE_STOP_NOT_FOUND", "DEZONE_TARGET_NOT_FOUND", "BRIDGE_UNSUPPORTED",
                     "JUNCTION_UNSUPPORTED", "READBACK_INCOMPLETE"})
SOLID = frozenset({"net", "building", "extractor", "upgrade", *city_plan.ROADWORK_KINDS})  # 现场有相近但不一致的，执行器停工
NO_ACCESS = frozenset({"NoRoadAccess", "NoCarAccess", "NoPedestrianAccess"})
KINDS = {"growable": "自长建筑", "facility": "设施", "critical": "关键设施", "expressway": "快速路", "road": "路",
         "net": "管线或轨道", "other": "其他"}
WORDS = {"OverlapExisting": "和现有东西重叠", "InvalidShape": "线形不合格", "InWater": "在水里", "ShortDistance": "太短或离得太近",
         "SteepSlope": "太陡", "NotEnoughClearance": "净空不够", "TightCurve": "弯太急", "LowElevation": "离地太低", "NoWater": "取不到水",
         "NoGroundWater": "没有地下水", "NoRoadAccess": "接不上路", "ExceedsCityLimits": "超出已购地块", "WouldDemolishBuildings": "会拆到楼",
         "BlocksConnection": "挡住接口", "start_not_joined": "起点没接上", "end_not_joined": "终点没接上", "not_generated": "没有生成"}
LOT_REACH_M = 120.0  # 查不到地块大小的设施，这么近的新路都当成它要靠的
BUSY = re.compile(r"requires_pause|busy|is running|loading;|is loading|write slot|in progress|interrupted|became active|"
                  r"try again shortly|close it and retry|stopped waiting|changed before", re.I)
META = {"agent", "base_sha256", "notes", "schema_version", "proposal_id", "zone_fill", "mayor", "tia"}

Row = dict[str, Any]


def _allow(*scalars: str, **nested: Any) -> dict[str, Any]:
    return dict.fromkeys(scalars) | nested


_POSITION = _allow("x", "y", "z", "elev")
_ENTITY = _allow("index", "version", "prefab", "building", position=_POSITION)
_SNAPPED = _allow("kind", "index", "version", ids=[None])
_END = _allow("joined", position=_POSITION, snappedTo=_SNAPPED)
_ISSUE = (_allow("type", "previewPrefab", "id", "problem", "with", position=_POSITION, entity=_ENTITY), None)
_ACCESS_HINT = _allow("requiresRoad", "pipeConnection", "reachesRoad", "advice", frontCenter=_POSITION,
                      nearestRoad=_allow("index", "version", "edgeGapMeters"), suggestedRoad=_allow("x1", "z1", "x2", "z2"))
_ACCESS_PARAMS = _allow("prefab", "x", "y", "z", "rotation", "x1", "z1", "x2", "z2", "e1", "e2", "cx", "cz", "snap", "radius", "force")
_ACCESS_REQUEST = _allow(params=_ACCESS_PARAMS, body=_allow(segments=[_allow("id", "prefab", "snap", start=_POSITION, end=_POSITION,
                                                                           controls=[_POSITION])]))
_DEFINITION_STAMP = _allow(*definition_evidence.CLOCK, "count", "sha256", "definitionsSha256")
_BUILDING_MATERIAL_SAMPLE = _allow("flags", "flagsMask", "role", entity=_ENTITY, original=_ENTITY, owner=_ENTITY, prefab=_ENTITY)
_BUILDING_MATERIAL_DETAIL = _allow("issue", "nativeApplyMarkerCount", "role", marker=_ENTITY, target=_ENTITY, owner=_ENTITY)
_BUILDING_MATERIAL_REPORT = _allow(
    "schemaVersion", "status", "total", "nativeApplyMarkerCount", "source", "nativeReferenceCount", "nativeReferenceError",
    "authoredAreaCount", "attributedAreaCount", "displayBeforeCount", "displayBeforeComplete", "unknownCount", "unknownReferencesComplete",
    entrance=_ENTITY,
    groups=[_allow("count", Key=_allow("role", "flags", "existing", "deleted", "markerMask"))],
    groupsUnknown=[_allow("count", Key=_allow("Field", "Reason", "role"), first=_BUILDING_MATERIAL_SAMPLE,
                          firstDetail=_BUILDING_MATERIAL_DETAIL)],
    unknownReferences=[_allow("Field", "Reason", item=_BUILDING_MATERIAL_SAMPLE, detail=_BUILDING_MATERIAL_DETAIL)],
    localProjection=_allow("diagnosticOnly", "groupUnknownDetailsOmitted",
                           omittedRows=_allow("groups", "groupsUnknown", "unknownReferences")),
)
_FRONTAGE = _allow(edge=_ENTITY, start=_ENTITY, end=_ENTITY)
_FRONTAGE_ATTACHMENT = _allow(
    "schemaVersion", "status", "policy", "facilityRoadAttached", "topologyComplete", "bidirectionalVerified", "permanentVehiclePathVerified",
    "permanentPedestrianPathVerified", "entryAndExitVerified", root=_ENTITY, frontage=_FRONTAGE,
    frontageLot=_allow("halfWidth", "halfDepth"),
    originalConnections=[_allow("curvePosition", node=_ENTITY, edges=[_ENTITY])],
    addedConnections=[_allow("curvePosition", "parameterKind", node=_ENTITY, owner=_ENTITY, prefab=_ENTITY,
                             position=_POSITION, frontagePoint=_POSITION, requiredModes=[None], privateEdges=[_ENTITY])],
    vehicleLanes=[_ENTITY], pedestrianLanes=[_ENTITY],
    laneDiagnostics=_allow("source", "originalCount", "stagedCount", "appliedCount"),
)
_ACCESS_REPLY = _allow(
    "preview", "applied", "ok", "verdict", "operation", "error", "reason", "errorCount", "warningCount", "ignoreErrorsEnabled",
    "isolationVariant", "nativeToolHandoffVerified", "nativeDefaultContinuity",
    "willHide", "gameValidated", "dryRun", "note", position=_POSITION,
    windowProof=_allow("schemaVersion", "phase", "status", "field", "reason", "component"),
    nativeCause=_allow("phase", "field", "reason", "flags", "flagsMask", "role",
                       entity=_ENTITY, original=_ENTITY, owner=_ENTITY, prefab=_ENTITY, detail=_allow("issue", target=_ENTITY)),
    nativeMaterialReport=_BUILDING_MATERIAL_REPORT,
    constructionScope=_allow("schemaVersion", "status", "phase", "sceneSha256", "ownedCleanupVerified", "formalStatus",
                             actualImpact=_allow("complete", "temporaryMarkerCount", "nativeValidationPassed",
                                                 originals=[_allow("role", "effect", "reportedModified", entity=_ENTITY)],
                                                 removals=[_allow("effect", entity=_ENTITY,
                                                                  cover=_allow("status", "category", "unknownComponent", "boundaryBasis",
                                                                               entity=_ENTITY, prefab=_ENTITY, plantingPoint=_POSITION,
                                                                               bounds=_allow("minX", "minZ", "maxX", "maxZ")))],
                                                 growableDemolitionCandidates=[_ENTITY],
                                                 existingMarkers=[_allow("mask", "effect", entity=_ENTITY,
                                                                         cover=_allow("status", "category", "unknownComponent", "boundaryBasis",
                                                                                      entity=_ENTITY, prefab=_ENTITY,
                                                                                      plantingPoint=_POSITION,
                                                                                      bounds=_allow("minX", "minZ", "maxX", "maxZ")))]),
                             lotRect=[None], coverRect=[None],
                             frontage=_FRONTAGE, access=_FRONTAGE_ATTACHMENT, accessReadback=_FRONTAGE_ATTACHMENT,
                             roadTopology=_allow("complete", roads=[_allow(edge=_ENTITY, prefab=_ENTITY, start=_ENTITY, end=_ENTITY)]),
                             formalBlockers=[_allow("role", "reason", "field", entity=_ENTITY)]),
    buildingPreviewScope=_allow("schemaVersion", "status", "safeCleanup", "formalCreationEligible", "formalRefusal", "total",
                               "originalCount", "truncated", root=_ENTITY, samples=[_BUILDING_MATERIAL_SAMPLE],
                               regeneration=_allow("schemaVersion", "status", "sceneSha256", "reportedModified", "complete",
                                                   originals=[_allow("role", "reportedModified", entity=_ENTITY)],
                                                   frontage=_allow(edge=_ENTITY, start=_ENTITY, end=_ENTITY)),
                               counts=_allow("building", "edge", "node", "lane", "aggregate", "area", "zoneBlock", "object")),
    coverage=_allow("gameValidated", "scope", notChecked=[None]),
    input=_allow("prefab", "rotationDegrees", "length", "segments", "pieces", "junctions",
                 position=_POSITION, start=_POSITION, end=_POSITION, startSnappedTo=_SNAPPED, endSnappedTo=_SNAPPED,
                 existingBetweenEnds=[_ENTITY],
                 computed=_allow("rotationDegrees", "waterSurfaceHeight", "snapRadius", "shorelinePlacement", position=_POSITION,
                                 facesLandToward=_POSITION, roadAccess=_ACCESS_HINT)),
    unchanged=_allow("status", "moneyChecked", "touchedChecked", changed=[None],
                     residue=_allow("temp", "errorMarkers", "definitions")),
    definitionScope=_allow("schemaVersion", "status", "reason", "isolation", "isolationVariant", "baselineUnchanged", "activeUpdatedBefore",
                           "activeUpdatedAfter", "ownedRemaining", before=_DEFINITION_STAMP, after=_DEFINITION_STAMP),
    definitionRecovery=_allow("source", "retiredCount", before=_DEFINITION_STAMP, after=_DEFINITION_STAMP),
    result=_allow("modified", "createdCount", "createdTruncated", "deletedCount", "deletedTruncated", created=[_ENTITY], deleted=[_ENTITY]),
    willDemolish=_allow("count", "buildings", "truncated", items=[_ENTITY]),
    demolition=_allow("collateralCount", "collateralBuildings", "rebuiltRoadCount", "truncated", target=[_ENTITY],
                      collateral=[_ENTITY], rebuiltRoads=[_ENTITY]),
    segments=[_allow("id", "prefab", "generated", "pieces", "length", "errorCount", "willDemolishCount",
                     start=_END, end=_END, crosses=[None], problems=[_ISSUE], errors=[_ISSUE], willDemolish=[_ENTITY])],
    errors=[_ISSUE], warnings=[_ISSUE], batchErrors=[_ISSUE], problems=[_ISSUE],
)


def _access_projection(value: Any, schema: Any) -> tuple[Any, bool]:
    """白名单保留原生 JSON 形状；本地截断或形状无效另记，桥原有的缺项保持缺项。"""
    incomplete = False

    def take(given: Any, fields: Any) -> Any:
        nonlocal incomplete
        if given is None:
            return None
        if isinstance(fields, tuple):
            fields = fields[0] if isinstance(given, dict) else fields[1]
        if isinstance(fields, dict) and isinstance(given, dict):
            return {name: take(given[name], field) for name, field in fields.items() if name in given}
        if isinstance(fields, list) and isinstance(given, list):
            incomplete |= len(given) > ACCESS_MAX_ITEMS
            return [take(item, fields[0]) for item in given[:ACCESS_MAX_ITEMS]]
        if fields is None:
            if isinstance(given, str):
                incomplete |= len(given) > ACCESS_MAX_STRING
                return given[:ACCESS_MAX_STRING]
            if type(given) in (bool, int) or type(given) is float and math.isfinite(given):
                return given
        incomplete = True
        return None

    projected = take(value, schema)
    if len(json.dumps(projected).encode("ascii")) > ACCESS_MAX_BYTES:
        return None, True
    return projected, incomplete


def _pause_evidence(simulation: dict[str, Any], session: Any = None, city_name: Any = None) -> dict[str, Any]:
    session = session if isinstance(session, dict) else {}
    values = {key: simulation.get(key) for key in ("frameIndex", "paused", "selectedSpeed", "effectiveSpeed", "forcedPause")}
    values.update({key: session.get(key) for key in ("sessionGuid", "loadGeneration", "loadedFrameIndex", "editsSinceCheckpoint")})
    values.update(source="state_before_previews", cityName=city_name)
    return _access_projection(values, dict.fromkeys(values))[0]


def _access_handshake(bridge: _Gate) -> dict[str, Any] | None:
    try:
        ping = bridge.read("/ping")
    except (pe.Halt, bridge_guard.BridgeGuardError):
        return None  # 可选诊断的握手失败不阻断预演。
    capabilities = ping.get("capabilities")
    projected, incomplete = _access_projection({
        "ok": ping.get("ok"), "version": ping.get("version"), "capabilities": [
            capability for capability in definition_evidence.CAPABILITIES
            if isinstance(capabilities, list) and capability in capabilities],
    }, _allow("ok", "version", capabilities=[None]))
    return None if incomplete else projected


class Stop(Exception):
    """没法开始：原因和下一步。"""

    def __init__(self, code: str, why: str, then: str) -> None:
        super().__init__(why)
        self.code, self.why, self.then = code, why, then


# ------------------------------------------------------------------ 选哪些、怎么变（离线）

def _index(plan: dict[str, Any]) -> dict[str, tuple[str, dict[str, Any]]]:
    return {item["id"]: (name, item) for name in ("nodes", *sorted(city_plan.PHASED)) for item in plan.get(name) or []
            if isinstance(item, dict) and "id" in item}


def merge_draft(plan: dict[str, Any], draft: Any) -> tuple[dict[str, Any], set[str]]:
    """草稿盖到方案上，返回新方案和草稿里的编号。"""
    if not isinstance(draft, dict):
        raise Stop("BAD_DRAFT", "草稿须为 JSON 对象", "照方案条目的格式写")
    sections = {k: v for k, v in draft.items() if k not in META and k != "remove"} if "set" not in draft else draft["set"]
    removed = {i for ids in (draft.get("remove") or {}).values() for i in ids}
    known, last = {"nodes", *city_plan.PHASED}, len(plan["phases"])
    if not isinstance(sections, dict) or (unknown := set(sections) - known - {"prefabs"}):
        raise Stop("BAD_DRAFT", f"草稿里有认不得的集合：{'、'.join(sorted(unknown)) if isinstance(sections, dict) else 'set'}",
                   f"只能用 {'、'.join(sorted(known))} 和 prefabs")
    old, out, ids = _index(plan), dict(plan), set()
    for name in known:
        items = sections.get(name) or []
        if not isinstance(items, list) or not all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in items):
            raise Stop("BAD_DRAFT", f"草稿的 {name} 须为条目数组，每条都有 id", "照方案条目的格式写")
        fresh = {}
        for item in items:
            was = old.get(item["id"])
            if was and was[0] != name:
                raise Stop("BAD_DRAFT", f"编号 {item['id']} 在方案里是 {was[0]}，草稿写在 {name}", "换一个新编号")
            fresh[item["id"]] = item if name == "nodes" else {"phase": was[1]["phase"] if was else last, **item}
        kept = [fresh.pop(item["id"], item) for item in plan.get(name) or [] if item["id"] not in removed]
        out[name] = [*kept, *fresh.values()]
        ids |= {item["id"] for item in items}
    out["prefabs"] = {**plan.get("prefabs", {}), **(sections.get("prefabs") or {})}
    return out, ids


def with_links(plan: dict[str, Any], ids: set[str]) -> set[str]:
    """节点换成接在它上面的线，其余照旧。"""
    nodes = {n["id"] for n in plan.get("nodes") or []} & ids
    return ids - nodes | {link["id"] for link in plan.get("links") or [] if nodes & {link.get("from"), link.get("to")}}


def _numbers(where: str, field: str, given: Any) -> tuple[int, Callable[[], list[Any]]]:
    """(个数, 展开办法)。先数个数，超了就不展开。"""
    if field == "side":
        if isinstance(given, list) and given and set(map(str, given)) <= {"left", "right"}:
            return len(given), lambda: list(given)
        raise Stop("BAD_VARY", f"{where}.side 须为 left、right 的列表", "改正变体文件")
    if isinstance(given, dict) and set(given) == {"from", "to", "step"} and all(map(city_plan._is_num, given.values())):
        a, b, step = given["from"], given["to"], given["step"]
        if step > 0 and b >= a:
            count = math.floor((b - a) / step + 1e-9) + 1
            return count, lambda: [round(a + step * k, 4) for k in range(count)]
    elif isinstance(given, list) and given and all(map(city_plan._is_num, given)):
        return len(given), lambda: list(given)
    raise Stop("BAD_VARY", f"{where}.{field} 须为数字列表，或 {{\"from\", \"to\", \"step\"}} 三个数（step 大于 0）", "改正变体文件")


def _fields(name: str, item: dict[str, Any]) -> set[str]:
    if name == "nodes":
        return {"dx", "dz", "elev", "delev"}
    if name == "links" and (item.get("control") or item.get("controls")):
        return {"control_dx", "control_dz"}
    if name == "facilities":
        return {"t", "side"} if item.get("place") in ("roadside", "stop") else {"dx", "dz"} | (
            set() if item.get("place") == "shoreline" else {"rotation"})
    return set()


def read_vary(plan: dict[str, Any], given: Any) -> tuple[list[tuple[list[str], str, Callable[[], list[Any]]]], int, set[str]]:
    """返回 [(编号们, 字段, 展开办法)]、组合数、用到的编号。"""
    entries, index = given.get("vary") if isinstance(given, dict) else given, _index(plan)
    if not isinstance(entries, list) or not entries or not all(isinstance(e, dict) for e in entries):
        raise Stop("BAD_VARY", "变体文件须写成 {\"vary\": [{\"id\": …, 字段: 取值}]}", "用法见 plan_executor.py preview --help")
    axes, total, used = [], 1, set()
    for entry in entries:
        ids = entry.get("ids") or [entry.get("id")]
        if not isinstance(ids, list) or not all(isinstance(i, str) and i in index for i in ids):
            raise Stop("BAD_VARY", f"变体里的编号不在方案或草稿里：{ids}", "核对编号")
        fields = [key for key in entry if key not in ("id", "ids")]
        for i in ids:
            allowed = _fields(*index[i])
            if not fields or not set(fields) <= allowed:
                raise Stop("BAD_VARY", f"{i} 能变的是 {'、'.join(sorted(allowed)) or '（没有：直线没有控制点，其他类别不支持）'}，"
                                       f"写了 {'、'.join(fields) or '空'}", "改正变体文件")
        for field in fields:
            count, values = _numbers(ids[0], field, entry[field])
            axes.append((ids, field, values))
            total *= count
        used |= set(ids)
    if total > MAX_VARIANTS:
        raise Stop("TOO_MANY_VARIANTS", f"一共 {total} 个变体，上限 {MAX_VARIANTS} 个", "减少取值或加大 step，先粗后细分两次跑")
    return axes, total, used


def _shift(item: dict[str, Any], name: str, field: str, value: Any) -> None:
    if field in ("dx", "dz"):
        item[field[1]] = round(item[field[1]] + value, 3)
    elif field == "delev":
        item["elev"] = round((item.get("elev") or 0) + value, 3)
    elif field.startswith("control_"):
        axis = field.endswith("dz")
        points = copy.deepcopy(item.get("controls") or [item["control"]])
        for p in points:
            p[axis] = round(p[axis] + value, 3)
        item.update({"controls": points} if item.get("controls") else {"control": points[0]})
    else:
        item[field] = value


def vary_plan(plan: dict[str, Any], choice: list[tuple[list[str], str, Any]]) -> dict[str, Any]:
    """按一组取值改出新方案，只复制动到的条目。"""
    out, index, moved = dict(plan), _index(plan), {}
    for ids, field, value in choice:
        for i in ids:
            name, item = index[i]
            _shift(moved.setdefault(i, (name, dict(item)))[1], name, field, value)
    for name in {name for name, _ in moved.values()}:
        out[name] = [moved[item["id"]][1] if item["id"] in moved else item for item in plan[name]]
    # 写死的拆段比例只合原来的线形，挪过的线让程序重新拆。
    out["links"] = [{k: v for k, v in link.items() if k != "splits"}
                    if link.get("splits") and {link["id"], link["from"], link["to"]} & set(moved) else link for link in out.get("links") or []]
    return out


def label(choice: Iterable[tuple[list[str], str, Any]]) -> str:
    parts: dict[str, list[str]] = {}
    for ids, field, value in choice:
        name = ids[0] + (f"等{len(ids)}个" if len(ids) > 1 else "")
        parts.setdefault(name, []).append(f"{field}={value:g}" if not isinstance(value, str) else f"{field}={value}")
    return "；".join(f"{name} {' '.join(texts)}" for name, texts in parts.items()) or "原样"


def _reach(axes: list[tuple[list[str], str, Callable[[], list[Any]]]]) -> float:
    return sum(max(map(abs, values()), default=0) for _, field, values in axes if field.endswith(("dx", "dz")))


def nearby(plan: dict[str, Any], chosen: set[str], margin: float) -> dict[str, Any]:
    """只留所选条目和会影响它们怎么切段的路：整张路网展开一次要几秒，变体多了吃不消。

    切段看相碰的路，而那条路本身又会被碰到它的路切开，所以取两圈。
    """
    index = _index(plan)
    keep = {i: index[i] for i in chosen}
    facilities = {i: item for i, (name, item) in keep.items() if name == "facilities"}
    for name, item in keep.values():
        if name == "transit":
            facilities.update({i: index[i][1].get("to") or index[i][1] for i in [*item.get("stops", []), item.get("depot")] if i in index})
        elif name == "relocations":
            facilities[item["id"]] = item["to"]  # 新址，沿路的要带上它靠的那条路
    roads = {i for i, (name, _) in keep.items() if name in ("links", "grids")}
    for item in [*facilities.values(), *(item for _, item in keep.values())]:
        roads |= {str(ref).split("/")[0] for ref in [item.get("link"), *(item.get("links") or []), *(item.get("with") or [])] if ref}
    nodes, boxes = {n["id"]: n for n in plan.get("nodes") or []}, {}
    for link in plan.get("links") or []:
        ends = [(nodes[link[end]]["x"], nodes[link[end]]["z"]) for end in ("from", "to") if link.get(end) in nodes]
        points = [*ends, *map(tuple, link.get("controls") or ([link["control"]] if link.get("control") else []))]
        if points:
            boxes[link["id"]] = city_plan._bbox(points)
    for grid in plan.get("grids") or []:
        boxes[grid["id"]] = city_plan._bbox([p for _, _, a, b in city_plan._grid_edges(grid) for p in (a, b)])

    def touching(seeds: list[tuple[float, float, float, float]], by: float) -> set[str]:
        return {i for i, (x0, z0, x1, z1) in boxes.items()
                if any(x0 <= c + by and x1 >= a - by and z0 <= d + by and z1 >= b - by for a, b, c, d in seeds)}
    spots = [(*item["at"], *item["at"]) for name, item in keep.values() if name in ("junctions", "widens")]
    spots += [(x - r, z - r, x + r, z + r) for name, item in keep.values() if name == "roundabouts" for (x, z), r in [(item["at"], item["radius"])]]
    ring = touching([boxes[i] for i in roads if i in boxes] + spots, margin + 2 * city_plan.SNAP_M)
    roads |= ring | touching([boxes[i] for i in ring], 2 * city_plan.SNAP_M)
    out = {**plan, **{name: [i for i in plan.get(name) or [] if i["id"] in chosen] for name in city_plan.PHASED},
           "reserves": [], "resource_use": [], "category_use": [], "facilities": [f for f in plan.get("facilities") or [] if f["id"] in facilities],
           "relocations": [m for m in plan.get("relocations") or [] if m["id"] in facilities]}
    for name in ("links", "grids"):
        out[name] = [item for item in plan.get(name) or [] if item["id"] in roads]
    edges = [boxes[i] for i in roads if i in boxes]
    out["widens"] = [w for w in plan.get("widens") or [] if w["id"] in chosen or any(
        a - 8 <= w["at"][0] <= c + 8 and b - 8 <= w["at"][1] <= d + 8 for a, b, c, d in edges)]
    used = {link[end] for link in out["links"] for end in ("from", "to") if link.get(end)}
    out["nodes"] = [n for n in plan.get("nodes") or [] if n["id"] in used]
    return out


def steps_of(plan: dict[str, Any], chosen: set[str]) -> list[dict[str, Any]]:
    """所选条目的步骤，和正式编工单同一个展开办法、同一个次序；搬迁和环岛展开出来的都算原编号的。只看现场的核对也列出来。"""
    phases = {item["phase"] for name in city_plan.PHASED for item in plan.get(name) or [] if item["id"] in chosen}
    return [{**step, "phase": no} for no in sorted(phases) for step in pe._plan_steps(plan, no)
            if plan_rework.parent(step["source"]) in chosen
            and (step["route"] not in (None, "/sim/run") or step["expect"]["kind"] in plan_rework.GATES)]


def _dry(plan: dict[str, Any], step: dict[str, Any]) -> bool:
    """有没有预演可跑。环内短段和环上路口要等环铺好、把腿切开才有，现在预演只会误报对不上。"""
    rings = {item["id"] for item in plan.get("roundabouts") or []}
    return step["route"] in PREVIEWS and not (plan_rework.parent(step["source"]) in rings and step["expect"]["kind"] != "net")


# ------------------------------------------------------------------ 联机

class _Gate(pe._Bridge):
    """唯一出口：GET 照常走守卫的只读清单，POST 只放行给定的几条。停着的时候城市不变，同样的读数和预演不重发。"""

    def __init__(self, token: str, transport: Callable[..., Any] | None, posts: frozenset[str]) -> None:
        super().__init__(bridge_guard.WRITER_ROLE, token, transport)
        self.posts, self.seen = posts, {}
        self.from_cache = False

    def call(self, method: str, path: str, params: dict[str, Any], *, body: Any = None,
             timeout: float = pe.TIMEOUT_S) -> tuple[int, Any]:
        self.from_cache = False
        if method != "GET" and path not in self.posts:
            raise pe.Halt("NOT_A_PREVIEW", f"{path} 不是预演路由，没有发送")
        if path in ("/state", "/build/tools/status", "/city/vehicles", "/city/facts", "/city/notifications", "/entity/inspect",
                    "/ping", *SIM_POSTS):
            return super().call(method, path, params, body=body, timeout=timeout)
        key = json.dumps([method, path, params, body], sort_keys=True, default=str)
        if key not in self.seen:
            reply = super().call(method, path, params, body=body, timeout=timeout)
            if reply[0] != 200:
                return reply
            self.seen[key] = reply
        else:
            self.from_cache = True
        return self.seen[key]


class _Scene(pe._Site):
    """现场回读。改建一次只认一部分路段，认过的记在 passed 里，接着认下一批。"""

    passed: set[tuple[int, int]] = set()
    hidden: frozenset[int] = frozenset()  # 当成已经拆掉的路段，只在重认一步时用

    def graph(self, points: list[tuple[float, float]], **query: Any) -> dict[str, Any]:
        graph = super().graph(points, **query)
        return {**graph, "roads": [r for r in graph["roads"] if r["road"]["index"] not in self.hidden]} if self.hidden else graph

    def find(self, step: dict[str, Any]) -> str | None:
        if step.get("varied"):  # 挪过的不会恰好已经建成；压在旧路上由预演报
            return "missing"
        try:
            return super().find(step)
        except pe.Halt as halt:
            if halt.code == "BRIDGE_READ_FAILED":
                raise
            return None

    def _left(self, road: dict[str, Any]) -> bool:
        return (road["road"]["index"], road["road"]["version"]) not in self.passed

    def cover_roads(self, expect: dict[str, Any]) -> list[dict[str, Any]]:
        return [r for r in super().cover_roads(expect) if expect["kind"] == "upgrade" or self._left(r)]

    def upgrade_targets(self, step: dict[str, Any]) -> tuple[str, list[tuple[dict[str, Any], int]]]:
        state, todo = super().upgrade_targets(step)
        return state, [pair for pair in todo if self._left(pair[0])]


class _Look:
    """逐步预演并判断。只借执行器里认现场、认拆除清单的函数，发送、存工单、拆楼的一个都不借。"""

    batch_from, tools_idle = pe._Run.batch_from, pe._Run.tools_idle
    inspect_demolition, identify_building, identify_net = pe._Run.inspect_demolition, pe._Run.identify_building, pe._Run.identify_net
    auto_demolition, clearable, check_transit = pe._Run.auto_demolition, pe._Run.clearable, pe._Run.check_transit
    nearest = staticmethod(pe._Run.nearest)
    resolved, resolved_approach, resolved_junction = pe._Run.resolved, pe._Run.resolved_approach, pe._Run.resolved_junction
    resolved_roadwork, resolved_upgrade, check_erase = pe._Run.resolved_roadwork, pe._Run.resolved_upgrade, pe._Run.check_erase
    resolved_route, resolved_building, resolved_dezone = pe._Run.resolved_route, pe._Run.resolved_building, pe._Run.resolved_dezone

    summary = {"build_allowed": True}  # 红灯只管施工；预演照实判断，能不能开工由执行器管

    def __init__(self, bridge: _Gate, hold: sim_hold.Hold, deadline: float, *, access_calls: int = 0,
                 rehearsal: bool = False) -> None:
        self.bridge, self.hold, self.deadline, self.no_batch = bridge, hold, deadline, False
        self.frame = 0
        self.access_entry: dict[str, Any] | None = None
        self.access_handshake: dict[str, Any] | None = None
        self.access_handshake_read = False
        self.access_calls = access_calls
        self.observed_pause: dict[str, Any] | None = None
        self.did_preview = False
        self.cleanup_pending = False
        self.preview_handshake: dict[str, Any] | None = None
        self.rehearsal = rehearsal

    def use(self, plan: dict[str, Any], full_plan: dict[str, Any], order: dict[str, Any], rows: dict[str, Row],
            access_entry: dict[str, Any] | None = None) -> None:
        # 展开和取点仍用裁小的方案，连带拆除核对需要整份方案点名的旧址。
        self.geometry = plan_rework.expanded(plan)
        self.plan, self.order, self.rows = plan_rework.Plan(self.geometry), order, rows
        self.plan.raw = full_plan
        self.site, self.targets = _Scene(self.bridge, order), set()
        self.cleared, self.kept, self.junction_dry, self.laid = set(), {}, False, None
        self.access_entry = access_entry
        self.access_facilities = {f["id"] for f in self.geometry.get("facilities", []) if f.get("service") in ACCESS_FACILITIES} if access_entry is not None else set()

    # batch_from 要问的几件事
    def spent(self) -> bool:
        return time.monotonic() >= self.deadline

    def passed(self, step: dict[str, Any]) -> bool:
        return False

    def allow(self, step: dict[str, Any]) -> None:
        pass

    def done(self, step: dict[str, Any]) -> None:
        if step["expect"]["kind"] == "net" and (waits := self.changed_first(step)):
            self.put(step, UNKNOWN, f"现场已有，但 {_names(waits)} 会先动它，要等做完才准")
        else:
            self.put(step, OK, note="现场已建成")

    def put(self, step: dict[str, Any], state: str, why: str | None = None, note: str | None = None, **more: Any) -> Row:
        row = self.rows.setdefault(step["op_id"], {"op": step["op_id"], "state": OK, "why": [], "notes": []})
        if RANK[state] > RANK[row["state"]]:  # why 只留定结论的那些，轻一档的挪到 notes
            row.update(state=state, why=[], notes=[*row["notes"], *row["why"]])
        for key, text in (("why" if state == row["state"] else "notes", why), ("notes", note)):
            if text and text not in row[key]:
                row[key].append(text)
        row.update(more)
        step["state"] = "ok"
        return row

    def go(self) -> bool:
        """把没预演过的步骤做完；到时返回 False。"""
        for step in self.order["steps"]:
            while step["state"] != "ok":
                if self.spent():
                    return False
                self.breathe()
                batch = self.batch_from(step)
                unit = batch if len(batch) > 1 else [step]
                try:
                    if len(batch) > 1:
                        self.together(batch)
                    elif step["state"] != "ok":
                        self.alone(step)
                except BaseException:  # 判到一半断了，这几步下次重做
                    for s in unit:
                        self.rows.pop(s["op_id"], None)
                    raise
        return True

    def breathe(self) -> None:
        """停够一段就恢复原速度放一会儿再停，原来停着的不放。"""
        now, hold = time.monotonic(), self.hold
        if (not hold.was_running or hold.since is None or now - hold.since < pe.HOLD_S or now + pe.BREATH_S >= self.deadline):
            return
        try:
            self.check_handoff()
        except pe.Halt as halt:
            if halt.code == "PAUSE_OWNERSHIP_UNVERIFIED":
                return
            raise
        hold.restore()
        time.sleep(pe.BREATH_S)
        simulation = hold.pause()
        frame = simulation["frameIndex"]
        state = hold.paused_state or {}
        self.observed_pause = (_pause_evidence(simulation, state.get("session"), state.get("cityName"))
                               if self.access_entry is not None else None)
        self.bridge.seen.clear()
        if frame < self.frame:
            raise pe.Halt("SAVE_ROLLED_BACK", "游戏帧号变小了，说明中途读回了旧档")
        self.frame = frame

    def check_handoff(self) -> None:
        """新桥核对原生暂停现场；老桥仅沿用原已识别的协议。"""
        ping = self.bridge.read("/ping")
        version, caps = ping.get("version"), ping.get("capabilities")
        if isinstance(caps, list) and "hubJointPreview" in caps:
            pe._require_safe_pause_handoff(self.bridge, self.order, self.hold, self.frame,
                                           bridge_version=version if isinstance(version, str) else None)
            return
        if (not isinstance(version, str) or version not in LEGACY_BRIDGES) and not (self.rehearsal and version is None):
            raise pe.Halt("PREVIEW_BRIDGE_UNVERIFIED", "没有已识别的桥接版本或原生清场能力，保持暂停")
        if self.did_preview and not sim_hold.tools_clear(self.bridge.read("/build/tools/status"), require_hub_fields=False):
            raise pe.Halt("TOOLS_BUSY", "预演工具未确认清场，保持暂停")
        if self.hold.since is not None:
            current = pe._game_state(self.bridge, self.order)
            original = pe._loaded_identity(self.hold.first_state)
            sim = current["simulation"]
            if (sim.get("paused") is not True or sim.get("frameIndex") != self.frame or sim.get("forcedPause")
                    or original is not None and pe._loaded_identity(current) != original):
                raise pe.Halt("PAUSE_SCENE_CHANGED", "预演期间暂停、帧或载入已变化，保持原状")

    def keep_access(self, path: str, params: dict[str, Any], body: Any, batch: list[dict[str, Any]],
                    status: int, reply: Any, attempt: int) -> None:
        if self.access_entry is None or self.bridge.from_cache or not batch:
            return
        if path in ACCESS_PLACE:
            if batch[0]["source"] not in self.access_facilities:
                return
        elif path not in (CONNECT, NETWORK) or not any(s["work"] == "road" or s["params"].get("prefab") == "Medium Seaway" for s in batch):
            return
        if self.access_calls >= ACCESS_MAX_CALLS:
            self.access_entry["access_evidence_limit_reached"] = True
            return
        request, request_incomplete = _access_projection({"params": params, "body": body}, _ACCESS_REQUEST)
        projected_reply = reply if status else None
        material_report = projected_reply.get("nativeMaterialReport") if isinstance(projected_reply, dict) else None
        report_excerpt = isinstance(material_report, dict) and len(json.dumps(material_report).encode("ascii")) > 48 * 1024
        if report_excerpt:
            from order_scope import _material_report_excerpt

            projected_reply = {**projected_reply, "nativeMaterialReport": _material_report_excerpt(material_report, 48 * 1024)}
        packed_report = (projected_reply.get("nativeMaterialReport") if isinstance(material_report, dict)
                         and isinstance(material_report.get("referenceColumns"), list) else None)
        if packed_report is not None:
            projected_reply = {key: value for key, value in projected_reply.items() if key != "nativeMaterialReport"}
        captured, reply_incomplete = _access_projection(projected_reply, _ACCESS_REPLY)
        if isinstance(captured, dict) and packed_report is not None:
            with_report = {**captured, "nativeMaterialReport": packed_report}
            if len(json.dumps(with_report).encode("ascii")) <= ACCESS_MAX_BYTES:
                captured = with_report
            else:
                captured["nativeMaterialReportOmitted"] = True
                reply_incomplete = True
        reply_incomplete |= report_excerpt
        if (not self.access_handshake_read and isinstance(captured, dict)
                and ("definitionScope" in captured or "definitionRecovery" in captured)):
            self.access_handshake_read = True
            self.access_handshake = _access_handshake(self.bridge)
        missing = ["NATIVE_RESPONSE_IDENTITY", "NATIVE_RESPONSE_FRAME", "HUB_AND_ACCESS_SHARED_TEMPORARY_SCENE"]
        if path in ACCESS_PLACE:
            missing.extend(["NATIVE_FACILITY_ROAD_PORT", "NATIVE_BUILT_IN_TRACK_INTERSECTION"])
        if path == PREVIEWS["/build/place/shoreline"]:
            missing.append("NATIVE_FACILITY_WATER_SIDE_PORT")
        if path == CONNECT:
            missing.append("NATIVE_TEMPORARY_NETWORK_ENDPOINTS")
        self.access_entry.setdefault("access_evidence", []).append({
            "diagnostic_only": True, "scope": "single_native_request", "route": path, "http_status": status or None,
            "attempt": attempt, "op_ids": [step["op_id"] for step in batch], "request": request, "reply": captured,
            "projection_incomplete": request_incomplete or reply_incomplete, "missing_evidence": missing,
            "observed_pause": self.observed_pause, "native_identity": None, "native_frame": None,
            "bridge_handshake": self.access_handshake,
            "received_at": now_iso() if status else None,
            "audit_identity": {name: self.order[name] for name in ("save_id", "run_id", "revision", "synthetic")},
        })
        self.access_calls += 1

    def definition_sample(self) -> tuple[dict[str, Any], dict[str, Any]]:
        state = pe._game_state(self.bridge, self.order)
        scene = pe._paused_scene(state)
        if scene is None or scene[-2] != self.frame or pe._paused_scene(self.hold.paused_state, settled_speed=False) != scene:
            raise pe.Halt("PAUSE_SCENE_CHANGED", "预演的原生定义采样不在当前稳定暂停帧")
        tools = self.bridge.read("/build/tools/status", sample="cleanup")
        baseline = definition_evidence.tool_baseline(tools, state=state, handshake=self.preview_handshake)
        if baseline is None or pe._paused_scene(pe._game_state(self.bridge, self.order)) != scene:
            raise pe.Halt("TOOLS_BUSY", "预演缺同一暂停现场的原生定义基线或工具清场证据")
        return baseline, tools

    def dry_call(self, path: str, params: dict[str, Any], body: Any = None, *, batch: list[dict[str, Any]] | None = None) -> tuple[int, Any]:
        """完成后才允许放开游戏；请求超时或桥未确认清场时，保留暂停和已知结果。"""
        if self.preview_handshake is None:
            self.preview_handshake = self.bridge.read("/ping")
        ping = self.preview_handshake
        scoped_version = ping.get("version") in definition_evidence.UI_HANDOFF_BRIDGE_VERSIONS
        caps = ping.get("capabilities")
        if scoped_version or isinstance(caps, list) and any(cap in caps for cap in
                (definition_evidence.UI_HANDOFF_CAPABILITY, definition_evidence.NATIVE_WINDOW_CAPABILITY,
                 definition_evidence.BUILDING_PREVIEW_CAPABILITY, definition_evidence.BUILDING_REGENERATION_CAPABILITY,
                 definition_evidence.CONSTRUCTION_SCOPE_CAPABILITY)):
            if not definition_evidence.supports_ui_handoff(ping):
                raise pe.Halt("PREVIEW_BRIDGE_UNVERIFIED", "桥版本与原生工具交还能力声明不一致")
            route = path.replace("/build/preview", "" if path.startswith("/build/preview/transit/") else "/build", 1)
            has_scope = route in pe._DEFINITION_CORE_ROUTES or pe._DEFINITION_TOOL_GROUP.get(route) in caps
            baseline, before_tools = self.definition_sample()
            if not has_scope and (baseline["count"] != 0 or baseline.get("isolationVariant") is not None):
                raise pe.Halt("TOOLS_BUSY", "该原生预演入口未声明适用的定义隔离能力")
        for attempt in (1, 2):
            self.did_preview = self.cleanup_pending = True
            try:
                status, reply = self.bridge.call("POST", path, params, body=body, timeout=pe.BATCH_TIMEOUT_S if body else pe.TIMEOUT_S)
            except bridge_guard.BridgeTransportError as exc:
                status, reply = 0, {"error": f"没等到桥的回执：{exc}"}
            if batch is not None:
                self.keep_access(path, params, body, batch, status, reply, attempt)
            clean_refusal = False
            if (scoped_version and status == 409 and isinstance(reply, dict) and reply.get("applied") is False
                    and reply.get("nativeHandbackPending") is not True):
                unchanged = reply.get("unchanged")
                report = reply.get("constructionScope")
                cleanup_verified = reply.get("cleanupVerified") is True or (
                    definition_evidence.supports_construction_scope(ping) and isinstance(report, dict)
                    and report.get("status") == "CLEARED" and report.get("phase") == "preview" and report.get("ownedCleanupVerified") is True)
                clean_refusal = (cleanup_verified and isinstance(unchanged, dict) and unchanged.get("status") == "PASS"
                                 and unchanged.get("changed") == [])
                if clean_refusal:
                    break  # The same request has been refused. Only independently inspect its cleanup.
            busy = status == 409 and BUSY.search(str(reply.get("error") if isinstance(reply, dict) else reply))
            if not (status == 0 or busy):
                break
            if self.hold.simulation().get("paused") is not True:
                raise pe.Halt("GAME_RESUMED", "预演途中游戏被放开了")
            if not self.tools_idle():
                raise pe.Halt("TOOLS_BUSY", f"桥的工具一直没有空闲：{reply}")
            if status == 0:
                raise pe.Halt("PREVIEW_CLEANUP_UNKNOWN", {"path": path, "reply": reply})
            if scoped_version:
                raise pe.Halt("PREVIEW_CLEANUP_UNKNOWN", {"path": path, "reply": reply})
            self.cleanup_pending = False  # 忙拒绝且工具空闲，本次没有待清理的请求
            if attempt == 2:
                raise pe.Halt("BRIDGE_BUSY", f"桥一直在忙别的：{reply.get('error') if isinstance(reply, dict) else reply}")
            time.sleep(pe.TOOL_WAIT_S)
        info = reply if isinstance(reply, dict) else {}
        unchanged = info.get("unchanged")
        result = unchanged.get("status") if isinstance(unchanged, dict) else None
        if result in ("CHANGED", "RESIDUE"):
            raise pe.Halt("PREVIEW_LEFT_TRACE", {"path": path, "unchanged": info["unchanged"]})
        if (unchanged is not None and result != "PASS" or info.get("cleanupVerified") is False
                or status == 200 and info.get("verdict") not in ("pass", "blocked", "needs_approval", "failed") and result != "PASS"
                or (status >= 500 or not isinstance(reply, dict)) and result != "PASS"):
            raise pe.Halt("PREVIEW_CLEANUP_UNKNOWN", {"path": path, "status": status, "reply": reply})
        if scoped_version:
            after, after_tools = self.definition_sample()
            if (not definition_evidence.same_baseline(baseline, after)
                    or not definition_evidence.newer_sample(before_tools, after_tools)
                    or has_scope and status == 200 and definition_evidence.preview_scope(info, before=baseline) is None
                    or baseline.get("isolationVariant") is not None and status != 200 and not clean_refusal):
                raise pe.Halt("PREVIEW_CLEANUP_UNKNOWN", {"path": path, "status": status, "reply": reply})
            if status == 200 and definition_evidence.supports_construction_scope(ping):
                import order_scope

                operation = order_scope._SCOPED_BUILDING_OPERATIONS.get(route)
                if operation:
                    try:
                        order_scope._construction_scope(info, operation=operation)
                    except order_scope.ScopeRejected as exc:
                        self.cleanup_pending = False  # The independent baseline and native cleanup already passed above.
                        raise pe.Halt("PREVIEW_SCOPE_UNVERIFIED", {"path": path, "reason": exc.reason}) from exc
        self.cleanup_pending = False
        return status, reply

    # ---- 发

    def alone(self, step: dict[str, Any]) -> None:
        path, self.site.passed = PREVIEWS[step["route"]], set()
        found = self.site.find(step)
        if obstacle := self.site.facility_obstacle(step):
            self.put(step, UNKNOWN if obstacle.code == "FACILITY_UNVERIFIED" else FAIL,
                     _say(obstacle), facility_state=obstacle.reason, placement_preview_sent=False)
            return
        if found == "built":
            self.done(step)
            if state := self.site.facility_states.get(step["op_id"]):
                self.rows[step["op_id"]].update(facility_state=state, placement_preview_sent=False)
            return
        if found == "deviated" and step["expect"]["kind"] in SOLID:  # 执行器遇到就停，不往下预演
            if waits := self.changed_first(step):
                self.put(step, UNKNOWN, f"现场和方案对不上，要等 {_names(waits)} 先做完才准")
            else:
                self.put(step, FAIL, "现场的路对不上：是别的路、没有路，或已并进更长的一段；执行器会停工，须重新采集后改方案"
                         if step["expect"]["kind"] in ("upgrade", *city_plan.ROADWORK_KINDS) else
                         "现场已有相近但不一致的东西，执行器会停工；须先处理现场或改方案")
            return
        if found == "deviated":
            self.put(step, OK, note="现场这里已有相近但不一致的东西")
        if step["expect"]["kind"] == "transit_line" and (waits := self.waits(step)):  # 站没建好，桥会吸到别的站上
            self.put(step, UNKNOWN, f"要等 {'、'.join(waits)} 建成后才准")
            return
        while True:
            self.targets = set()
            try:
                params = {**step["params"], **(self.resolved(step) if step.get("resolve") else {})}
            except pe.Halt as halt:
                if self.site.passed and halt.code in ("ROADWORK_TARGET_NOT_FOUND", "UPGRADE_TARGET_NOT_FOUND"):
                    return  # 对应的路段都预演过了
                if halt.code == "BRIDGE_READ_FAILED":
                    raise
                self.put(step, UNKNOWN if halt.code in NOT_YET else FAIL, _say(halt))
                return
            status, body = self.dry_call(path, params, batch=[step])
            scope = body.get("constructionScope") if isinstance(body, dict) else None
            if isinstance(scope, dict) and definition_evidence.supports_construction_scope(self.preview_handshake):
                if scope.get("formalStatus") == "BLOCKED":
                    blockers = [row.get("reason") for row in scope["formalBlockers"]]
                    self.put(step, FAIL, "；".join(dict.fromkeys(blockers)) or "原生施工范围未获正式放行")
                    return
            if step["expect"]["kind"] == "removal":
                return self.tear(step, status, body)
            self.assess([step], status, body, {})
            if (step.get("resolve") or {}).get("kind") != "cover":
                return
            self.site.passed = self.site.passed | (self.targets or {(params.get("index"), params.get("version"))})

    def together(self, batch: list[dict[str, Any]]) -> None:
        status, body = self.dry_call(NETWORK, {}, {"segments": list(map(pe._segment, batch))}, batch=batch)
        if pe._no_preview(status, body):
            self.no_batch = True
            return
        pieces = pe._pieces(body, batch) if status == 200 else None
        if pieces is None and 400 <= status < 500:  # 整批的参数有问题，逐段才说得清是哪一段
            for step in batch:
                step["result"]["one_by_one"] = "成批预演被拒"
            return
        self.assess(batch, status, body, pieces or {})

    def complete(self, step: dict[str, Any], listed: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
        """桥每份清单最多列 20 个要拆的；超了就把这一段分成几截各自预演，尽量拼出全清单。不是道路、轨道的切不了，原样返回。"""
        if self.no_batch or step["route"] != "/build/road/connect" or step["work"] not in ("road", "track"):
            return listed
        path, p = pe._path(step), step["params"]
        found = {_key(i): i for i in listed}
        for parts in (3, 6):
            for k in range(parts):
                a, b = (city_plan._param(path, f / parts) for f in (k, k + 1))
                (x1, z1), control, (x2, z2) = city_plan._subpath(path, a, b)
                e1, e2 = (p.get("e1", 0) + (p.get("e2", 0) - p.get("e1", 0)) * f / parts for f in (k, k + 1))
                cut = {**step, "params": {"prefab": p["prefab"], "x1": x1, "z1": z1, "x2": x2, "z2": z2, "e1": e1, "e2": e2,
                                          **({"cx": control[0], "cz": control[1]} if control else {})}}
                status, body = self.dry_call(NETWORK, {}, {"segments": [pe._segment(cut)]})
                if pe._no_preview(status, body):
                    return listed
                part = (pe._pieces(body, [step]) or {}).get(step["op_id"], {}) if status == 200 else {}
                found.update({_key(i): i for i in part.get("willDemolish") or []})
            if len(found) >= count:
                break
        return list(found.values())

    def doomed(self, batch: list[dict[str, Any]], info: dict[str, Any],
               pieces: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """要拆的全部对象，和清单没列全的步骤各自的说法。

        哪份清单少列了执行器都会停工（pe._demolished），所以分段补全了也不算过，只是让人看得见拆什么。
        """
        planned, result, detail = info.get("willDemolish") or {}, info.get("result") or {}, info.get("demolition") or {}
        items, short = list(planned.get("items") or []), {}
        for step in batch:
            piece = pieces.get(step["op_id"]) or {}
            listed, count = (piece.get("willDemolish") or [], piece.get("willDemolishCount") or 0) if pieces else (items, planned.get("count") or 0)
            if count > len(listed):
                listed = self.complete(step, listed, count)
                left = count - len(listed)
                short[step["op_id"]] = f"要拆 {count} 项，只列出 {len(listed)} 项，" + (
                    f"还差 {left} 项不知道是什么" if left > 0 else "是分段补全的，执行器一次看不全会停工") + "；把这一步拆小再试"
            items = [*items, *listed]
        left = max((planned.get("count") or 0) - len({_key(i) for i in items}), *(
            (part.get(count) or 0) - len(part.get(name) or []) for part, name, count in (
                (result, "deleted", "deletedCount"), (detail, "collateral", "collateralCount"), (detail, "rebuiltRoads", "rebuiltRoadCount"))))
        if not short and (left > 0 or planned.get("truncated") or result.get("deletedTruncated") or detail.get("truncated")):
            short[batch[0]["op_id"]] = ("这一批" if len(batch) > 1 else "") + "要拆、要重建的清单桥没列全" + (
                f"，还差 {left} 项" if left > 0 else "") + "，执行器会停工；" + (
                "施工加 --no-batch 逐段修，或少选几段再试" if len(batch) > 1 else "把这一步拆小再试")
        return [i for i in [*items, *(result.get("deleted") or [])] if i is not None], short  # 合并产生的临时段是 null

    # ---- 判

    def assess(self, batch: list[dict[str, Any]], status: int, body: Any, pieces: dict[str, dict[str, Any]]) -> None:
        info, first = body if isinstance(body, dict) else {}, batch[0]
        for step in batch:
            self.put(step, OK)
        if pe._no_preview(status, body):
            self.put(first, UNKNOWN, "现装桥没有这一类的真预演")
            return
        if first["expect"]["kind"] == "upgrade" and pe._unchanged(status, body):
            self.put(first, OK, note="现场已经是这样")
            return
        verdict = info.get("verdict") if status == 200 else None
        if verdict not in ("pass", "needs_approval", "blocked") or len(batch) > 1 and not pieces:
            waits = self.waits(first)
            for step in batch:
                if verdict == "nothing_generated":
                    self.put(step, FAIL, "没有生成任何东西")
                elif 400 <= status < 500 and not waits:
                    self.put(step, FAIL, f"桥不收：{str(info.get('error') or body)[:160]}")
                else:
                    self.put(step, UNKNOWN, f"要等 {'、'.join(waits)} 建成后才准" if waits else
                             f"没跑出结果（状态 {status}，结论 {verdict}）：{str(info.get('error') or body)[:120]}")
            return
        by_step = {s["op_id"]: [*(p.get("errors") or []), *(p.get("batchErrors") or []), *(p.get("problems") or [])]
                   for s in batch for p in [pieces.get(s["op_id"], info)]}
        if verdict == "blocked" and not any(by_step.values()):
            by_step = {op: [*(info.get("errors") or []), *(info.get("batchErrors") or [])] or ["游戏不让建，没有给原因"] for op in by_step}
        torn = self.clearable(info, batch, pieces.values()) if verdict == "blocked" else []
        for step in batch:
            errors = by_step[step["op_id"]]
            more = {"warnings": [w.get("type") if isinstance(w, dict) else w for w in pieces.get(step["op_id"], info).get("warnings") or []],
                    **({"cost": info["cost"].get("total")} if step is first and isinstance(info.get("cost"), dict) else {})}
            if errors and not torn:
                self.put(step, OK, None, errors=errors, **more)
                for error in errors:
                    waits = self.excused(step, error)
                    self.put(step, UNKNOWN if waits else FAIL, _error(error) + (f"，要等 {_names(waits)} 先做完才准" if waits else ""))
            else:
                self.put(step, OK, None, **more)
        if torn:
            self.put(first, OK, note=f"有 {len(torn)} 栋自长建筑挡着，施工时先拆，拆完执行器会再预演一次")
        elif why := self.kept.get(tuple(s["op_id"] for s in batch)):
            self.put(first, FAIL, note=why)
        items, short = self.doomed(batch, info, pieces)
        records = self.demolition(batch, items)
        if verdict == "needs_approval":
            painting = first["expect"]["kind"] == "zone"
            if painting and (taken := pe._only_occupied(info)):
                self.put(first, OK, note=f"有 {taken} 格已长楼，改分区后游戏会清掉不符的自长建筑")
            elif not self.auto_demolition(info, records):
                hit = [s for s in batch if (pieces.get(s["op_id"]) or {}).get("willDemolish")] or batch
                for step in hit:
                    self.put(step, ASK, "会拆到管线等东西，或占着有楼的分区格，须市长按清单批准")
        for step in batch:
            if step["op_id"] in short:
                self.put(step, UNKNOWN, short[step["op_id"]])
        self.warned(batch, info)
        self.checks(first, info, verdict)
        for i, step in enumerate(batch):
            if step["expect"]["kind"] == "net":
                self.ends(step, batch, pieces.get(step["op_id"]), info)

    def tear(self, step: dict[str, Any], status: int, body: Any) -> None:
        """拆设施、树、站牌：拆不拆得动，会不会连带批准里没有的东西。"""
        expect, info = step["expect"], body if isinstance(body, dict) else {}
        verdict, why = info.get("verdict") if status == 200 else None, str(info.get("error") or body)
        self.put(step, OK)
        if pe._no_preview(status, body) or status == 400 and "refusing to delete" in why:
            self.put(step, UNKNOWN, "这一步没有预演：现装桥的拆除接口不收它")
            return
        if verdict not in ("pass", "needs_approval"):
            refused = verdict == "blocked" or 400 <= status < 500
            self.put(step, FAIL if refused else UNKNOWN, f"{'游戏不让拆' if refused else '没跑出结果'}：{'、'.join(map(_error, info.get('errors') or [])) or why[:120]}")
            return
        building, prefab = expect["what"] == "building", expect["prefab"]
        if city_plan.is_protected(prefab) and (
                not building or prefab.casefold().startswith(city_plan.PROTECTED_PREFIXES) or not expect.get("player_built")):
            self.put(step, FAIL, f"{prefab} 是受保护的遗迹或地标，执行器不拆")
        try:
            others = [i for i in pe._demolished(body)[0] if (i.get("index"), i.get("version")) not in self.targets]
        except pe.Halt as halt:
            self.put(step, FAIL, _say(halt))
            return
        if more := [r["prefab"] for r in self.demolition([step], others) if r["kind"] != "growable"]:
            self.put(step, FAIL, f"会连带拆掉批准里没有的 {'、'.join(more[:3])}，执行器不拆")
        kind = "other" if not building else "growable" if not expect.get("named") else "critical" if pe._is_critical(prefab) else "facility"
        note = f"要等 {step['source']} 的新址验收过才拆" if expect.get("relocation") and not expect.get("first") else "批准时要点名" if expect.get("named") else None
        self.put(step, OK, note=note, demolish=[*self.rows[step["op_id"]].get("demolish", []), {"kind": kind, "prefab": prefab, "at": expect["at"]}])

    def waits(self, step: dict[str, Any]) -> list[str]:
        """这一步靠着的、同一份里还没建成的东西。"""
        item = next((i for name in ("facilities", "transit", "extractions") for i in self.plan.get(name) or [] if i["id"] == step["source"]), {})
        refs = [str(item["link"]).split("/")[0]] if item.get("link") else []
        refs += [ref for ref in [*(item.get("stops") or []), item.get("depot")] if ref]
        return [ref for ref in dict.fromkeys(refs) if any(s["source"] == ref and self.unbuilt(s) for s in self.order["steps"])]

    def unbuilt(self, step: dict[str, Any]) -> bool:
        return "现场已建成" not in self.rows.get(step["op_id"], {}).get("notes", [])

    def earlier(self, step: dict[str, Any]) -> list[dict[str, Any]]:
        """同一份里排在前面、现场还没做的步骤：轮到这一步施工时，它们已经做完了。"""
        return [s for s in itertools.takewhile(lambda s: s is not step, self.order["steps"]) if self.unbuilt(s)]

    def no_access(self, step: dict[str, Any]) -> list[str]:
        """报接不上路时要等的：写明要靠的路，和前面要修、近得挨着地块的路。岸边设施会顺着岸线挪，多留一段。"""
        found, at = self.waits(step), step["expect"].get("at")
        if at:
            lot = ((self.plan.get("prefabs", {}).get(step["expect"].get("prefab")) or {}).get("building") or {}).get("lotMeters")
            reach = (math.hypot(lot["width"], lot["depth"]) / 2 if lot else LOT_REACH_M) + city_plan.ROAD_ACCESS_M + (
                step["expect"].get("tolerance_m") or 0)
            found += [s["source"] for s in self.earlier(step) if s["route"] == "/build/road/connect" and s["work"] == "road" and city_plan._nearest(
                city_plan._polyline(pe._path(s)), tuple(at))[0] <= reach + city_plan._half_width(self.plan, s["params"]["prefab"])]
        return list(dict.fromkeys(found))

    def buys_first(self, step: dict[str, Any], error: Any) -> list[str]:
        """报超出已购地块时要等的买地条目。这一步还占着同一份里没打算买的地块，或报错在地图外，买完也不行，返回空。"""
        name, target = _index({**self.plan, "relocations": []})[step["source"]]  # 搬迁的新址按展开出来的设施看
        buys = [item for item in self.plan.get("tiles") or [] if item["phase"] <= target["phase"]]
        if not buys:
            return []
        self.laid = self.laid or city_plan.layout(self.geometry)
        body, pieces, sites = self.site.unowned([])[0], [p for p in self.laid[0] if p.source == step["source"]], self.laid[3]
        alone = {**self.plan, **{key: [] for key in city_plan.PHASED}, name: [target]}

        def short(items: list[dict[str, Any]]) -> bool:
            """只买这些，这一步还占不占没买的地；和方案校验同一个算法。"""
            report = city_plan._Report()
            city_plan._check_tiles({**alone, "tiles": items}, pieces, sites, {"map_tiles": body}, None, report)
            return bool(report.errors)
        if short(buys):
            return []
        waits = {item["id"] for item in buys if short([i for i in buys if i is not item])}
        if at := isinstance(error, dict) and error.get("position"):  # 路宽、净空会伸到线形以外，再按报错的位置认一次
            x, z = pe._xz(at)
            here = [t for t in body["tiles"] if t["bounds"]["minX"] <= x <= t["bounds"]["maxX"] and t["bounds"]["minZ"] <= z <= t["bounds"]["maxZ"]]
            if not any(t["owned"] for t in here):
                mine = {item["id"] for item in buys if any(city_plan.tile_at(here, tuple(p)) for p in item["tiles"])}
                if not mine:
                    return []
                waits |= mine
        return [item["id"] for item in buys if item["id"] in waits]

    def torn_first(self, step: dict[str, Any]) -> tuple[dict[int, str], dict[int, str]]:
        """前面的步骤要拆或要换的现有路段，和只接着这些路段的路口：编号 → 哪一条改建。"""
        found, near = {}, {}
        for s in self.earlier(step):
            if s["expect"]["kind"] in city_plan.ROADWORK_KINDS:
                try:  # 不用 _Scene 的：它滤掉了已经预演过的路段
                    roads = pe._Site.cover_roads(self.site, s["expect"])
                except pe.Halt as halt:
                    if halt.code == "BRIDGE_READ_FAILED":
                        raise
                    continue
                near.update({road["road"]["index"]: road for road in roads})
                found.update({road["road"]["index"]: s["source"] for road, _ in city_plan.roadwork_state(s["expect"], roads)[2]})
        kept = {road.get(end) for i, road in near.items() if i not in found for end in ("startNode", "endNode")}
        return found, {near[i][end]: source for i, source in found.items() for end in ("startNode", "endNode") if near[i].get(end) not in kept}

    def excused(self, step: dict[str, Any], error: Any) -> list[str]:
        """这条报错是不是因为同一份里前面的东西还没做；是就返回要等哪几条。"""
        kind = error.get("type") if isinstance(error, dict) else error
        if kind == plan_rework.ALREADY_THERE and step.get("late"):  # 全城只能放一座：旧的拆了才放得下
            return [f"{step['source']}#old"]
        if kind in NO_ACCESS:
            return self.no_access(step)
        if kind == "ExceedsCityLimits":
            return self.buys_first(step, error)
        hit = (error.get("entity") or {}).get("index") if kind == "OverlapExisting" and isinstance(error, dict) else None
        return [torn[hit] for torn in self.torn_first(step) if hit in torn][:1] if hit is not None else []

    def changed_first(self, step: dict[str, Any]) -> list[str]:
        """现场认出来的东西，前面的步骤会不会先改掉：新路看去掉要拆的路段后还认不认得出，改建和升级看线上有没有前面的步骤。"""
        kind = step["expect"]["kind"]
        if kind == "net":
            if not (torn := self.torn_first(step)[0]):
                return []
            self.site.hidden = frozenset(torn)
            try:
                return list(dict.fromkeys(torn.values())) if self.site.find(step) == "missing" else []
            finally:
                self.site.hidden = frozenset()
        if kind not in ("upgrade", *city_plan.ROADWORK_KINDS):
            return []
        line, found = _line_of(step), []
        for s in self.earlier(step):
            other = _line_of(s) if s["source"] != step["source"] else None
            if other and (city_plan.runs_into(line, other) or city_plan.runs_into(other, line)):
                found.append(s["source"])
        return list(dict.fromkeys(found))

    def warned(self, batch: list[dict[str, Any]], info: dict[str, Any]) -> None:
        listed = info.get("warnings") or []
        if (hidden := (info.get("warningCount") or 0) - len(listed)) > 0:
            self.put(batch[0], UNKNOWN, f"还有 {hidden} 条警告没列出来，可能有接不上路的，执行器会停工；{'少选几段' if len(batch) > 1 else '拆小'}再试")
        for warning in listed:
            if not isinstance(warning, dict) or warning.get("type") not in pe.BLOCKING_WARNINGS:
                continue
            at, op = warning.get("position"), batch[0]["op_id"]
            if len(batch) > 1 and at:
                op = self.nearest(batch, pe._xz(at))
            step = next(s for s in batch if s["op_id"] == op)
            waits = self.excused(step, warning)
            self.put(step, UNKNOWN if waits else FAIL, f"接不接得上路，要等 {_names(waits)} 建成后才准" if waits else _error(warning))

    def checks(self, step: dict[str, Any], info: dict[str, Any], verdict: str) -> None:
        """游戏让建，但做不出效果或落点不对的。"""
        expect, given = step["expect"], info.get("input") or {}
        if verdict == "blocked":
            return
        if expect["kind"] == "upgrade" and (given.get("changes") or {}).get("effective") is False:
            self.put(step, FAIL, "这种路上做不出效果")
        if expect["kind"] == "extractor":
            at = info.get("position") or given.get("position")
            if not at:
                self.put(step, UNKNOWN, "回执没给落点")
            elif dist(pe._xz(at), tuple(expect["at"])) > city_plan.EXTRACTOR_TOLERANCE_M:
                self.put(step, FAIL, f"落点离方案 {dist(pe._xz(at), tuple(expect['at'])):.0f} m")
        try:
            self.check_transit(step, info)
        except pe.Halt as halt:
            waits = self.waits(step)
            self.put(step, UNKNOWN if waits else FAIL, f"要等 {'、'.join(waits)} 建成后才准" if waits else _say(halt))

    def demolition(self, batch: list[dict[str, Any]], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """认出连带要拆的每一样，记到离它最近的步骤上。"""
        found: dict[Any, dict[str, Any]] = {}
        for item in items:
            found.setdefault(_key(item), item)
        if not found:
            return []
        objects = list(found.values())
        try:
            records = self.inspect_demolition({"willDemolish": {"items": objects, "count": len(objects)}}, batch)
        except pe.Halt as halt:
            if halt.code == "BRIDGE_READ_FAILED":
                raise
            if halt.code == "RELOCATION_PENDING":
                by_op = {s["op_id"]: s for s in batch}
                for move in halt.reason["moves"]:
                    step = by_op[move["op"]]
                    name, phase = move["relocation"], move["phase"]
                    source = plan_rework.parent(step["source"])
                    row = self.rows.get(step["op_id"], {})
                    records = [*row.get("demolish", []), {k: move[k] for k in ("kind", "prefab", "at")}]
                    if step["phase"] > phase:
                        self.put(step, UNKNOWN, f"要等第 {phase} 期的 {name} 搬完、旧址拆掉后再预演", demolish=records)
                    else:
                        self.put(step, FAIL, f"会先拆掉第 {phase} 期 {name} 要搬的旧址；把 {source} 排到更晚的分期再复批", demolish=records)
                return []
            op = halt.reason.get("op") if isinstance(halt.reason, dict) else None
            self.put(next((s for s in batch if s["op_id"] == op), batch[0]), FAIL, _say(halt), demolish=[
                {"kind": "other", "prefab": i.get("prefab"), "at": i.get("position")} for i in objects])
            return []
        if batch[0]["expect"].get("net", "road") != "road":  # 点名要拆、要换的管线和轨道，执行器记账时一律写成路
            records = [{**r, "kind": "net"} if r["kind"] == "road" else r for r in records]
        for step in batch:
            if mine := [{k: r[k] for k in ("kind", "prefab", "at", "households") if k in r} for r in records if r["op"] == step["op_id"]]:
                row = self.rows[step["op_id"]]
                self.put(step, OK, demolish=[*row.get("demolish", []), *mine])
        return records

    def ends(self, step: dict[str, Any], batch: list[dict[str, Any]], piece: dict[str, Any] | None, info: dict[str, Any]) -> None:
        """两端接到了哪个节点；旁边有同类的路却没接上，算不过。"""
        ends = pe._piece_ends(piece) if piece else [
            {"snappedTo": hit, "joined": bool(hit)} for hit in ((info.get("input") or {}).get(k) for k in ("startSnappedTo", "endSnappedTo"))]
        path, joins, ops = pe._path(step), [], {s["op_id"] for s in batch}
        for i, end in enumerate(ends):
            at, snapped = path[2 * i], end.get("snappedTo") or {}
            joins.append({"at": [round(v, 1) for v in at], "joined": bool(end.get("joined")), **snapped})
            mates = [op for op in pe._mates(step, i, batch) if op in ops]
            if end.get("joined") and (not mates or pe._joined(end, mates, ops) or snapped.get("kind") != "batch"):
                continue
            here = f"端点 ({at[0]:.0f}, {at[1]:.0f}) "
            if mates:
                self.put(step, FAIL, f"{here}没接上同批的 {'、'.join(mates[:3])}")
            elif step["work"] not in ("road", "track"):
                joins[-1]["note"] = "没接上东西"
            elif not self.beside(step, at):
                later = [op for op in (step.get("joins_to") or [[], []])[i] if op != "existing"]
                joins[-1]["note"] = f"要接的 {'、'.join(later[:3])} 还没建" if later else "旁边没有路，是断头"
            elif piece and step["work"] == "road" and self.snaps_alone(step, i):
                self.put(step, OK, note=here + "成片接不上，逐段施工能接上；核对两边标高")
            else:
                self.put(step, FAIL, here + "旁边有路却没接上，多半是标高差")
        self.put(step, OK, joins=joins)

    def beside(self, step: dict[str, Any], at: city_plan.Point) -> bool:
        track = step["work"] == "track"
        kind = city_plan._net_kind(self.plan, "track", step["params"]["prefab"])
        same = [r for r in self.site.graph([at])["roads"] if (
            "track" in str(r.get("prefab")).lower() and city_plan._net_kind(self.plan, "track", str(r["prefab"])) == kind if track
            else r.get("flowPercent") is not None)]
        return pe._road_lines(same).gap(at) < step["params"].get("snap", city_plan.SNAP_M)

    def snaps_alone(self, step: dict[str, Any], i: int) -> bool:
        status, body = self.dry_call(CONNECT, step["params"])
        return status == 200 and bool(((body or {}).get("input") or {}).get(("startSnappedTo", "endSnappedTo")[i]))


def _key(item: dict[str, Any] | None) -> Any:
    return (item["index"], item.get("version")) if item and "index" in item else json.dumps(item, sort_keys=True)


def _names(ids: list[str]) -> str:
    return "、".join(ids[:3]) + (f" 等 {len(ids)} 条" if len(ids) > 3 else "")


def _line_of(step: dict[str, Any]) -> list[city_plan.Point] | None:
    """新路、改建、升级的线形；别的步骤没有。"""
    if step["expect"]["kind"] == "net":
        return city_plan._polyline(pe._path(step))
    return city_plan._polyline(city_plan.points_path(step["expect"]["path"])) if step["expect"]["kind"] in (
        "upgrade", *city_plan.ROADWORK_KINDS) else None


def _error(error: Any) -> str:
    """报错写成一句：是什么、在哪、撞到什么。"""
    if not isinstance(error, dict):
        return WORDS.get(str(error), str(error)[:80])
    kind, at, hit = str(error.get("type")), error.get("position") or {}, (error.get("entity") or {}).get("prefab")
    spot = f"（{at['x']:.0f}, {at['z']:.0f}）" if city_plan._is_num(at.get("x")) and city_plan._is_num(at.get("z")) else ""
    return f"{WORDS.get(kind, kind)}{spot}{f' {hit}' if hit else ''}"


def _say(halt: pe.Halt) -> str:
    reason = halt.reason
    if isinstance(reason, dict):
        reason = f"{reason.get('message') or json.dumps(reason, ensure_ascii=False)}{' ' + reason['prefab'] if reason.get('prefab') else ''}"
    return str(reason)[:200]


# ------------------------------------------------------------------ 汇总和输出

def settle(entry: dict[str, Any]) -> None:
    """一个变体的结论：取最差的一步。"""
    rows = list(entry["rows"].values())
    entry["state"] = max((r["state"] for r in rows), key=RANK.get, default=OK)
    entry["demolish"] = dict(Counter(d["kind"] for r in rows for d in r.get("demolish", [])))
    entry["cost"] = sum(r.get("cost") or 0 for r in rows) if any(r.get("cost") is not None for r in rows) else None


def _order(entry: dict[str, Any]) -> tuple[Any, ...]:
    d, rows = entry["demolish"], entry["rows"].values()
    return (RANK[entry["state"]], sum(r["state"] == FAIL for r in rows), sum(d.get(k, 0) for k in ("critical", "facility", "expressway", "net", "other")),
            d.get("road", 0), d.get("growable", 0), sum(len(r["notes"]) for r in rows), entry["cost"] or 0, entry["no"])


def _joined(rows: Iterable[Row]) -> str:
    ends = [end for row in rows for end in row.get("joins", [])]
    hits = [f"{'路口' if end['kind'] == 'junction' else '路段'}{end['index']}" for end in ends
            if end["joined"] and end.get("index") is not None and end.get("kind") in ("junction", "segment (split)")]
    return f"接上 {sum(end['joined'] for end in ends)}/{len(ends)} 端{'：' + '、'.join(dict.fromkeys(hits[:3])) if hits else ''}" if ends else ""


def _torn(kinds: dict[str, int]) -> str:
    return "拆" + "、".join(f"{KINDS[k]}{kinds[k]}" for k in KINDS if kinds.get(k)) if kinds else ""


def _line(head: str, rows: list[Row], kinds: dict[str, int], cost: Any) -> str:
    bad = next((f"{r['op']} {why}" for want in (FAIL, UNKNOWN, ASK) for r in rows if r["state"] == want for why in r["why"]), "")
    note = next((n for r in rows for n in r["notes"] if n != "现场已建成"), "") if not bad else ""
    return "｜".join(filter(None, [head, bad, _torn(kinds), _joined(rows), f"造价 {cost:g}" if cost else "", note]))


def report(record: dict[str, Any], out: Path, stop: dict[str, str] | None, held: str) -> str:
    done = [e for e in record["variants"] if e.get("finished")]
    left = len(record["variants"]) - len(done)
    head = [f"来源：现场预演，没有落地｜方案 {record['proposal_id']}｜revision {record['revision']}｜游戏时刻 {record['game_time'] or '不知道'}"]
    counts = Counter(e["state"] for e in done)
    single = len(record["variants"]) == 1
    entry = record["variants"][0]
    rows = list(entry["rows"].values())
    if single:
        counts, left = Counter(r["state"] for r in rows), len(entry["steps"]) - len(rows)
    head.append(f"共 {len(entry['steps']) if single else len(record['variants'])} {'步' if single else '个变体（含原样）'}："
                + "，".join(f"{state} {counts[state]}" for state in RANK if counts[state] or state == OK)
                + (f"，还有 {left} {'步' if single else '个'}没跑" if left else "") + f"｜{held}")
    if stop:
        head.append(f"中途停下 {stop['code']}：{stop['why'][:160]}")
    tail = []
    if single:
        listed = sorted((r for r in rows if r["state"] != OK or r.get("demolish") or any(n != "现场已建成" for n in r["notes"])),
                        key=lambda r: -RANK[r["state"]])
        body = [_line(f"{r['state']} {r['op']}", [r], Counter(d["kind"] for d in r.get("demolish", [])), r.get("cost")).replace(f"｜{r['op']} ", "｜")
                for r in listed]
        if rows and (joined := _joined(rows)):
            tail.append(joined)
    else:
        body = [_line(f"{e['state']} #{e['no']} {e['label']}", list(e["rows"].values()), e["demolish"], e["cost"]) for e in sorted(done, key=_order)]
    reasons = Counter(re.split(r"（|端点|：|\d", why)[0].strip() or "端点没接上" for e in record["variants"]
                      for why in {w for r in e["rows"].values() if r["state"] == FAIL for w in r["why"]})
    if reasons:
        tail.append("不过的原因：" + "，".join(f"{why[:24]} {n}" for why, n in reasons.most_common(6)))
    if record["no_preview"]:
        tail.append(f"另有 {len(record['no_preview'])} 步没有预演可跑（买地、改界、设置，环岛拆短段和路口控制，搬迁验收等），"
                    f"没算进来：{'、'.join(record['no_preview'][:6])}{' 等' if len(record['no_preview']) > 6 else ''}")
    tail.append(f"明细：{out}")
    best = min(done, key=_order, default=None)
    then = (stop or {}).get("then") or ("用同一条命令再跑一次，会接着做" if left else
            "把选中的取值写回分块，走 plan_parts.py check 和合版" if best and best["state"] in (OK, ASK) else
            "照“不知道”那几行写的办：要拆小的拆小；要等前面先做的方案不用改，建到那一步再预演" if best and best["state"] == UNKNOWN else
            "看明细里的 errors 和 joins，改草稿或变体取值再试")
    tail.append(f"下一步：{then}")
    more = len(body) - SHOWN
    body = [line if len(line) <= 90 else line[:89] + "…" for line in body[:SHOWN]]
    if more > 0:
        body.append(f"……还有 {more} {'步' if single else '个'}见明细")
    while len("\n".join([*head, *body, *tail]).encode("utf-8")) > BYTES_MAX and len(body) > 1:
        body.pop(-2 if more > 0 and len(body) > 2 else -1)
    return "\n".join([*head, *body, *tail][:LINES_MAX])


# ------------------------------------------------------------------ 一次运行

def identity(plan: dict[str, Any]) -> dict[str, Any]:
    """锁要的身份取本轮体检摘要：红灯不拦，身份缺了、对不上就不开始。"""
    path = Path(work_order_lock.DEFAULT_AUDIT_SUMMARY)
    try:
        summary = load_json(str(path))
        who = identity_of(summary)
    except (OSError, ValueError) as exc:
        raise Stop("NO_IDENTITY", f"读不到体检摘要 {path.name}：{exc}", "先采集并跑 full 体检") from exc
    if not (who["save_id"] and who["run_id"] and type(who["synthetic"]) is bool and str(who["revision"]).isdecimal()):
        raise Stop("NO_IDENTITY", "体检摘要里缺 save_id、run_id、revision 或 synthetic", "重新采集并跑 full 体检")
    mine = identity_of(plan)
    if (mine["save_id"], mine["synthetic"]) != (who["save_id"], who["synthetic"]):
        raise Stop("WRONG_SAVE", f"方案属于存档 {mine['save_id']}，现在的体检是 {who['save_id']}", "换成这个存档的方案，或重新采集")
    city = None
    try:  # 城市名只在快照里；读不到就不核对名字
        shot = load_json(str(ROOT / str(summary.get("input"))))
        if identity_of(shot)["revision"] == who["revision"] and identity_of(shot)["save_id"] == who["save_id"]:
            city = (shot.get("state") or {}).get("cityName")
    except (OSError, ValueError, AttributeError):
        pass
    return {**{k: who[k] for k in ("save_id", "run_id", "synthetic")}, "revision": int(who["revision"]), "city_name": city}


def prepare(plan_path: Path, *, phase: int | None, ids: list[str] | None, draft: Any,
            vary: Any) -> tuple[dict[str, Any], list[dict[str, Any]], list[str], set[str]]:
    """返回合入草稿的全案、各变体的预演步骤、没有预演的步骤、所选编号。"""
    try:
        plan = city_plan.load_plan(plan_path)
    except (OSError, ValueError) as exc:
        raise Stop("BAD_PLAN", str(exc), "核对 --plan") from exc
    if draft is not None:
        plan, chosen = merge_draft(plan, draft)
        chosen = {i for i in with_links(plan, chosen) if i in _index(plan)}
    elif ids:
        chosen = {i.split("#")[0].split("/")[0] for i in ids}
        if missing := sorted(chosen - set(_index(plan))):
            raise Stop("UNKNOWN_ID", f"方案里没有这些编号：{'、'.join(missing[:6])}", "核对编号；新画的东西用 --draft")
        chosen = with_links(plan, chosen)
    else:
        chosen = {i for i, (name, item) in _index(plan).items() if item.get("phase") == phase and name != "nodes"}
    axes: list[Any] = []
    if vary is not None:
        axes, _, used = read_vary(plan, vary)
        chosen |= with_links(plan, used)
    if not chosen:
        raise Stop("NOTHING_CHOSEN", "没有选到可以预演的条目", "核对分期或编号")
    try:
        small = nearby(plan, chosen, _reach(axes))
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise Stop("BAD_PLAN", f"条目格式不对：{exc!r}", "照方案条目的格式改；plan_parts.py check 会指出是哪条") from exc
    choices = [[]] + [[(ids_, field, value) for (ids_, field, _), value in zip(axes, values)]
                      for values in itertools.product(*(expand() for _, _, expand in axes))] if axes else [[]]
    variants, base, skipped = [], {}, []
    for choice in choices:
        moved = vary_plan(small, choice) if choice else small
        if choice and moved == small:  # 取值里自带的“原样”不重复跑
            continue
        entry: dict[str, Any] = {"no": len(variants), "label": label(choice), "plan": moved, "steps": []}
        try:
            steps = steps_of(moved, chosen)
        except city_plan.DataMissing as exc:
            entry["error"] = f"缺预制件资料：{exc}；用 prefab_info.py 查出来，放进草稿的 prefabs"
        except ValueError as exc:
            entry["error"] = str(exc)
        else:
            if not choice:
                skipped = [s["op_id"] for s in steps if not _dry(moved, s)]
                base = {s["op_id"]: s["params"] for s in steps}
            entry["steps"] = [{**s, "varied": base.get(s["op_id"]) != s["params"], "state": "pending", "attempts": 0, "result": {}}
                              for s in steps if _dry(moved, s)]
        variants.append(entry)
    if "error" in variants[0] and len(variants) == 1:
        raise Stop("BAD_PLAN", variants[0]["error"][:300], "先改好条目，再预演")
    if not any(v["steps"] for v in variants):
        raise Stop("NOTHING_CHOSEN", f"所选条目没有一步能预演（{'、'.join(skipped[:4]) or '没有步骤'}）", "买地、改界、设置这类没有预演")
    return plan, variants, skipped, chosen


def _resume(out: Path, fingerprint: str) -> dict[str, Any] | None:
    if not out.exists():
        return None
    try:
        old = load_json(str(out))
    except (OSError, ValueError):
        old = None
    if not isinstance(old, dict) or old.get("kind") != "plan_preview":
        raise Stop("OUT_IN_USE", f"{out} 已有别的内容，没有覆盖", "--out 换一个文件名")
    return old if old["fingerprint"] == fingerprint and not all(e.get("finished") for e in old["variants"]) else None


def preview(plan_path: str | Path, out_path: str | Path, *, phase: int | None = None, ids: list[str] | None = None, draft: Any = None,
            vary: Any = None, max_seconds: float = 90.0, retain_access_evidence: bool = False,
            transport: Callable[..., Any] | None = None) -> tuple[bool, str]:
    """返回 (跑完没有, 要打印的几行)。没法开始抛 Stop。"""
    started, plan_file, out = time.monotonic(), Path(plan_path).resolve(), Path(out_path).resolve()
    full_plan, variants, skipped, chosen = prepare(plan_file, phase=phase, ids=ids, draft=draft, vary=vary)
    who = identity(full_plan)
    if who["synthetic"] and transport is None:
        raise Stop("SYNTHETIC", "演练存档的方案不能对着真实游戏预演", "换成真实存档的方案")
    proposal = variants[0]["plan"]["proposal_id"]
    try:
        demolition = plan_rework.torn_buildings(full_plan)
    except (KeyError, TypeError, ValueError) as exc:
        raise Stop("BAD_PLAN", f"拆除或搬迁条目格式不对：{exc!r}", "先改好条目，再预演") from exc
    fingerprint = hashlib.sha256(json.dumps([
        [[v["label"], v.get("error"), [[s["op_id"], s["phase"], s["route"], s["params"]] for s in v["steps"]]] for v in variants],
        demolition, who["save_id"], who["revision"], *(["access_evidence_v1", who["run_id"]] if retain_access_evidence else [])],
        ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    record = _resume(out, fingerprint) or {
        "kind": "plan_preview", "fingerprint": fingerprint, "proposal_id": proposal, "plan": str(plan_file), **who, "started_at": now_iso(),
        "game_time": None, "chosen": sorted(chosen), "no_preview": skipped,
        "variants": [{"no": v["no"], "label": v["label"], "steps": [s["op_id"] for s in v["steps"]],
                      "params": {s["op_id"]: s["params"] for s in v["steps"] if s["varied"] or not v["no"]}, "rows": {}} for v in variants]}
    for v, entry in zip(variants, record["variants"]):
        if retain_access_evidence:
            entry.setdefault("access_evidence", [])
        if "error" in v and not entry["rows"]:
            entry.update(rows={"方案": {"op": "方案", "state": FAIL, "why": [v["error"][:300]], "notes": []}}, finished=True)
            settle(entry)
    stop, held = None, "没有停过游戏"
    lock = work_order_lock.WorkOrderLock(save_id=who["save_id"], run_id=who["run_id"], wo_id=f"{proposal}-preview", synthetic=who["synthetic"],
                                         revision=who["revision"], lock_path=bridge_guard.DEFAULT_LOCK_PATH)
    try:
        lock.acquire()
    except work_order_lock.LockBusyError as exc:
        raise Stop("LOCK_BUSY", f"工单锁正被占着：{exc}", "等那张工单收工、锁释放后再跑；不要抢锁") from exc
    except work_order_lock.LockError as exc:
        raise Stop("LOCK_REFUSED", str(exc), "回滚后要用新的 revision：重新采集并跑体检") from exc
    with_lock = {"save_id": who["save_id"], "run_id": who["run_id"], "synthetic": who["synthetic"], "revision": who["revision"], "city_name": who["city_name"],
                 "wo_id": f"{proposal}-preview", "proposal_id": proposal, "plan": str(plan_file), "neighbours": []}
    try:
        hold = sim_hold.Hold(_Gate(lock.token, transport, SIM_POSTS).call)
        bridge = _Gate(lock.token, transport, PREVIEW_POSTS)
        # 变体多时离线展开要半分钟，也算在额度里；但至少留出一段真去预演，否则永远跑不到。
        kept = sum(len(entry.get("access_evidence", [])) for entry in record["variants"]) if retain_access_evidence else 0
        look = _Look(bridge, hold, max(started + max_seconds, time.monotonic() + min(max_seconds, 30.0)), access_calls=kept,
                     rehearsal=who["synthetic"] and transport is not None)
        look.order = with_lock
        try:
            pe._game_state(bridge, with_lock)
            hold.pause()
            state = pe._game_state(bridge, with_lock)
            look.frame = state["simulation"]["frameIndex"]
            if retain_access_evidence:
                look.observed_pause = _pause_evidence(state["simulation"], state.get("session"), state.get("cityName"))
            record["game_time"] = _game_time(bridge)
            for v, entry in zip(variants, record["variants"]):
                if entry.get("finished"):
                    continue
                for step in v["steps"]:
                    if step["op_id"] in entry["rows"]:
                        step["state"] = "ok"
                phase_no = max(i["phase"] for name in city_plan.PHASED for i in v["plan"].get(name) or [] if i["id"] in chosen)
                look.use(v["plan"], full_plan, {**with_lock, "phase": phase_no, "steps": v["steps"]}, entry["rows"],
                         entry if retain_access_evidence else None)
                if not look.go():
                    break
                entry["finished"] = True
                settle(entry)
        except pe.Halt as halt:
            stop = {"code": halt.code, "why": _say(halt), "then": THEN.get(halt.code, "处理好以后用同一条命令再跑，会接着做")}
        except sim_hold.HoldError as exc:
            stop = {"code": exc.code, "why": str(exc.reason), "then": "请市长在游戏里看一眼，再用同一条命令接着跑"}
        except bridge_guard.BridgeGuardError as exc:
            stop = {"code": exc.code, "why": str(exc), "then": "按提示处理后用同一条命令再跑"}
        finally:
            handoff_verified, handoff = False, None
            if hold.was_running and not look.cleanup_pending and (stop is None or stop["code"] not in KEEP_PAUSED):
                try:
                    look.check_handoff()
                    handoff_verified = True
                except (pe.Halt, bridge_guard.BridgeGuardError) as exc:
                    guard_code = exc.code if isinstance(exc, pe.Halt) else "PREVIEW_BRIDGE_UNVERIFIED"
                    handoff = {"code": guard_code, "why": _say(exc) if isinstance(exc, pe.Halt) else str(exc),
                               "then": THEN.get(guard_code, "确认现场和停手线后再办")}
                    if stop is None and guard_code in ("STOP_LINE", "TOOLS_BUSY"):
                        stop = handoff
            pause_observation = hold.pause_observation
            held = _give_back(hold, handoff or stop, cleanup_pending=look.cleanup_pending, verified=handoff_verified)
            if handoff and handoff is not stop:
                held += f"；{handoff['why']}"
            record.update(updated_at=now_iso(), stop=stop, simulation=held, simulation_pause_origin=hold.origin, simulation_handoff=handoff)
            if pause_observation is not None:
                record["simulation_pause_observation"] = pause_observation
            else:
                record.pop("simulation_pause_observation", None)
            pe._save(out, record)
    finally:
        lock.release()
    return stop is None and all(e.get("finished") for e in record["variants"]), report(record, out, stop, held)


THEN = {"PREVIEW_LEFT_TRACE": "游戏保持暂停：不要存档，请市长看一眼现场，再用 rollback_slots.py 读回基准档，并把明细报给开发会话",
        "TOOLS_BUSY": "保留暂停，核对工具是否空闲、有无临时对象；清场后再办",
        "PREVIEW_CLEANUP_UNKNOWN": "保留暂停，核对有无临时对象；只有确认清场后才可恢复",
        "CITY_NOT_READY": "请市长打开这个存档", "CITY_MISMATCH": "请市长打开这个存档，或重新采集",
        "BRIDGE_BUSY": "等一会儿用同一条命令接着跑；方案不用改",
        "GAME_RESUMED": "请市长预演期间不要手动放开，再用同一条命令接着跑",
        "SAVE_ROLLED_BACK": "revision 加一、重新采集体检后再跑"}


def _game_time(bridge: _Gate) -> str | None:
    try:
        return bridge.read("/city/overview").get("gameDateTime")
    except pe.Halt:
        return None


def _give_back(hold: sim_hold.Hold, stop: dict[str, str] | None, *, cleanup_pending: bool = False, verified: bool = False) -> str:
    """只有预演已清场才交还运行态，接单前已暂停的保持原样。"""
    if stop and stop["code"] == "PREVIEW_LEFT_TRACE":
        return "游戏保持暂停"
    if cleanup_pending or stop and stop["code"] in ("TOOLS_BUSY", "PREVIEW_CLEANUP_UNKNOWN"):
        return "预演工具未确认清场，游戏保持暂停"
    if stop and stop["code"] in KEEP_PAUSED:
        return "保留现场模拟状态，未发恢复指令"
    if hold.was_running and not verified:
        return "恢复条件未确认，未发恢复指令"
    if hold.since is None and not hold.was_running:
        return "没有停过游戏"
    look = f"原来是 {hold.speed:g} 倍速，请到游戏里看一眼"
    try:
        back = hold.restore()
    except (pe.Halt, sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
        return f"停了 {hold.seconds()} 秒，恢复没有确认（{exc}），{look}"
    return f"停了 {hold.seconds()} 秒，" + (back.get("note") or (f"发了恢复，游戏仍停着，{look}" if back["paused"] else "已恢复原速度"))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="plan_executor.py preview", description="只预演、不落地，一次可以试多个变体",
                                     epilog=__doc__.split("\n\n", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan", required=True)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--phase", type=int, help="整期")
    what.add_argument("--ids", nargs="+", metavar="编号")
    what.add_argument("--draft", help="草稿 JSON，和方案条目同格式")
    parser.add_argument("--vary", default=None, help="变体 JSON，只写取值")
    parser.add_argument("--out", required=True, help="明细写到这个文件；没跑完时用同一个文件接着做")
    parser.add_argument("--max-seconds", type=float, default=90.0)
    parser.add_argument("--retain-access-evidence", action="store_true", help="保留机场、港口及所选接路的单次原生诊断回执")
    args = parser.parse_args(argv)
    try:
        read = {}
        for name in ("draft", "vary"):
            path = getattr(args, name)
            try:
                read[name] = load_json(path) if path else None
            except (OSError, ValueError) as exc:
                raise Stop("BAD_INPUT", f"--{name} 读不出来：{exc}", "核对路径，文件须为 JSON") from exc
        finished, text = preview(args.plan, args.out, phase=args.phase, ids=args.ids, max_seconds=args.max_seconds,
                                 retain_access_evidence=args.retain_access_evidence, **read)
    except Stop as stop:
        finished, text = False, f"没有预演 {stop.code}：{stop.why}\n下一步：{stop.then}"
    print(text)
    return 0 if finished else 2


if __name__ == "__main__":
    raise SystemExit("请用 plan_executor.py preview")
