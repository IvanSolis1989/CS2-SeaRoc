#!/usr/bin/env python3
"""decor.py — 整批放置小品和铺面。施工席和主会话只用这条命令，不写脚本。

用法
  decor.py styles                                            离线：风格、配色和参数
  decor.py layout --area A.json --out F.json [--obstacles O.json]   离线：多边形 + 风格 → 装饰文件
  decor.py draw   --file F.json --out P.png                  离线：平面图，给市长看
  decor.py scan   --area A.json --out O.json [--token T]     只读：现场小品、铺面、树
  decor.py preview --file F.json --token T                   原生预演，放不下的件剔除后再预演
  decor.py place  --file F.json --token T                    放置
  decor.py remove --file F.json --token T [--ops a,b]        撤除本文件放过的
  decor.py status --file F.json [--token T]                  现场核对

Placemaker（首选：让它自己设计；上面的 layout/draw/place 留给补几件）
  decor.py pm-styles  [--recipe park] --token T              能用的类型、风格、参数（只读）
  decor.py pm-preview --area A.json --token T [--shot P.png] 设计并停在预览，游戏保持暂停；截图后先 pm-cancel 再请示
  decor.py pm-build   --area A.json --token T                重新设计，和上次预览一致才建
  decor.py pm-cancel  --token T                              丢弃停着的预览，按原状态恢复
  decor.py pm-remove  --area A.json --token T                整组撤除账本里的那一组
  decor.py pm-status  [--area A.json] --token T              现场核对
pm-build、pm-remove 同样要正式施工锁和 approval；账本在同一个 <id>.json 的 placemaker 段，
预览结果在 <id>.pm.json，停着的预览记在 pm-pending.json。

place、remove 要正式施工锁和文件里非空的 approval（市长原话或委托文件名）。逐件记在 logs/decor/<id>.json，
每次运行的完整结果在 <id>.last.json，剔除清单在 <id>.dropped.json。没有回音的件记 unknown，下次运行只读回、不重发。
账本同内容另存 <id>.json.bak，主文件读不了时自动改用并在回执里写 ledger_note。
现场本来就有的同型同位件直接认账（adopted），remove 不撤它，除非 --ops 点名。
place、remove 动手前核对游戏里打开的城市和锁、回滚台账、装饰账本一致。

退出码：0 办完；2 没办成或停了一部分，看 code 和 halted；3 结果未定，游戏保持暂停，核对后再跑一次。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_guard  # noqa: E402
import sim_hold  # noqa: E402
import work_order_lock  # noqa: E402
from _common import REPO_ROOT, dump_json, load_json, now_iso  # noqa: E402

LOG_DIR = REPO_ROOT / "logs" / "decor"
CAPABILITY = "decorBatchV1"
BATCH = 200             # 每批件数
DROP_ROUNDS = 6         # 一批最多预演几轮
BOX_MAX = 1600.0        # /city/decor 的框每边上限
SCAN_PAD_M = 16.0       # scan 在区域外多读一圈，框外的树和小品也会挡边上的件
MATCH_M, MATCH_DEG, NODE_M = 0.5, 2.0, 0.1     # 文件里的件对现场
MINE_M, MINE_DEG = 0.05, 0.5                   # 账本有精确读回的件对现场
MIN_BOX = 25.0          # 读现场截断时把框四分，到这个边长还截断才停
TREE_NAME = re.compile(r"tree|bushwild", re.I)  # 带树组件的预制件，读现场时要另外要 trees
HIDES = re.compile(r"hide|hidden|overrid", re.I)  # 预演里“现有对象会被隐藏”的条目类型
LEFT_PAUSED = "上次有结果未定的请求，本命令把游戏停住后没有放开；核对清楚后由施工席确认现场再放开"
READ_TRIES, RETRY_S = 5, 1.0
IDLE_TRIES, IDLE_S = 20, 0.5
TIMEOUT_S = 120.0

PM_CAPABILITY = "placemakerV1"
PM_POLLS, PM_POLL_S, PM_CANCEL_POLLS = 360, 1.0, 30
PM_CANCELLABLE = ("designing", "previewed")   # 还没动城市、可以取消的作业状态
PM_PENDING = "pm-pending.json"
PM_NOT_STOPPED = "PLACEMAKER_NOT_STOPPED"
PM_STUCK_CODES = (PM_NOT_STOPPED, "PLACEMAKER_PLAYER_BUILDING")  # 桥放开别的写入后还守着时的码
PM_STUCK_NEXT = "Placemaker 还没停下，可能仍会建成：等它停下后原样再跑一次；一直不停就重新载入存档再跑"
PM_UNKNOWN_EXIT = "一直说不清就跑 pm-status --area 看同地候选组，市长确认后用 --adopt <组号> 认领或 --forget 放弃"
PM_SAME_M = 10.0        # 组中心对账本、对地块范围的容差
CAMERA_SETTLE_S = 1.5
PM_AREA_KEYS = {"recipe", "preset", "values", "features", "seed", "allowClear"}
PM_SUMMARY = ("job", "fingerprint", "verdict", "refusals", "recipe", "preset", "ring", "clippedAway", "area",
              "requestedArea", "counts", "assets", "cost", "upkeep", "willClear", "willClearCount", "willClearComplete",
              "truncated", "removeNets", "pathJoins", "permanent", "warnings", "errors", "primary", "ghost",
              "existingInside")


class Stop(Exception):
    def __init__(self, code: str, reason: Any, exit_code: int = 2) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason, self.exit_code = code, reason, exit_code


# ---------------------------------------------------------------- 文件
def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _point(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 2 and all(map(_number, value))


def load_doc(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    """装饰文件 → (原文, 逐件, 指纹)。几何和预制件由桥判，这里只挡读不懂的内容。"""
    raw = Path(path).read_bytes()
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except ValueError as exc:
        raise Stop("FILE_INVALID", f"{path} 不是 UTF-8 JSON：{exc}") from exc
    if (not isinstance(doc, dict) or doc.get("schema") != 1 or not isinstance(doc.get("id"), str)
            or not re.fullmatch(r"[a-z0-9-]{3,48}", doc["id"])):
        raise Stop("FILE_INVALID", "需要 schema=1，id 为 3–48 位小写字母、数字或连字符")
    items: list[dict[str, Any]] = []
    for kind, key in (("surface", "surfaces"), ("prop", "props")):
        rows = doc.get(key, [])
        if not isinstance(rows, list):
            raise Stop("FILE_INVALID", f"{key} 必须是数组")
        for row in rows:
            op, prefab = (row.get("op"), row.get("prefab")) if isinstance(row, dict) else (None, None)
            if not isinstance(op, str) or not 1 <= len(op) <= 64 or not isinstance(prefab, str) or not prefab:
                raise Stop("FILE_INVALID", f"{key} 里有一件缺 op（1–64 字符）或 prefab：{row!r}")
            if kind == "prop":
                item = {"op": op, "prefab": prefab, "x": row.get("x"), "z": row.get("z"), "rotation": row.get("rotation", 0)}
                valid = all(_number(item[name]) for name in ("x", "z", "rotation"))
            else:
                item = {"op": op, "prefab": prefab, "nodes": row.get("nodes")}
                valid = isinstance(item["nodes"], list) and len(item["nodes"]) >= 3 and all(map(_point, item["nodes"]))
            if not valid:
                raise Stop("FILE_INVALID", f"{op} 的坐标读不懂")
            items.append({"kind": kind, **item})
    if not items or len({item["op"] for item in items}) != len(items):
        raise Stop("FILE_INVALID", "至少一件，且 op 不能重复（小品和铺面共用编号）")
    return doc, items, hashlib.sha256(raw).hexdigest()


def body_for(items: list[dict[str, Any]]) -> dict[str, Any]:
    """放置正文的规范写法，只由装饰文件的内容生成。"""
    body = {key: [{k: v for k, v in item.items() if k != "kind"} for item in items if item["kind"] == kind]
            for kind, key in (("prop", "props"), ("surface", "surfaces"))}
    return {key: rows for key, rows in body.items() if rows}


def _points(items: list[dict[str, Any]]) -> list[list[float]]:
    return [point for item in items for point in (item["nodes"] if item["kind"] == "surface" else [[item["x"], item["z"]]])]


def _chunks(rows: list[Any]) -> list[list[Any]]:
    return [rows[i:i + BATCH] for i in range(0, len(rows), BATCH)]


# ---------------------------------------------------------------- 现场配对
def _id(entity: dict[str, Any]) -> tuple[int, int]:
    return entity["entity"]["index"], entity["entity"]["version"]


def same_ring(a: list[Any], b: list[Any], within: float = NODE_M) -> bool:
    """两圈节点是不是同一块：起点和绕向可以不同。"""
    n = len(a)
    return n == len(b) and any(
        all(math.dist(a[i], ring[(i + shift) % n]) <= within for i in range(n))
        for ring in (b, b[::-1]) for shift in range(n))


def _gap(ref: dict[str, Any], entity: dict[str, Any]) -> float | None:
    if str(entity.get("prefab", "")).casefold() != ref["prefab"].casefold():
        return None
    mine = ref.get("exact")
    if ref["kind"] == "surface":
        return 0.0 if same_ring(ref["nodes"], entity["nodes"], MINE_M if mine else NODE_M) else None
    gap = math.hypot(entity["x"] - ref["x"], entity["z"] - ref["z"])
    # 树的读回没有朝向
    turn = abs((entity["rotation"] - ref["rotation"] + 180) % 360 - 180) if "rotation" in entity else 0
    return gap if gap <= (MINE_M if mine else MATCH_M) and turn <= (MINE_DEG if mine else MATCH_DEG) else None


def match(refs: dict[str, dict[str, Any]], field: dict[str, Any], taken: set[tuple[int, int]]) -> dict[str, dict[str, Any]]:
    """一件现场只配一件，近的先配；配上的记进 taken。"""
    pools: dict[tuple[bool, str], list[dict[str, Any]]] = {}
    for surface, entities in ((True, field["surfaces"]), (False, field["props"] + field["trees"])):
        for entity in entities:
            pools.setdefault((surface, str(entity.get("prefab", "")).casefold()), []).append(entity)
    pairs = []
    for order, (key, ref) in enumerate(refs.items()):
        for entity in pools.get((ref["kind"] == "surface", ref["prefab"].casefold()), ()):
            gap = _gap(ref, entity)
            if gap is not None:
                pairs.append((gap, order, _id(entity), key, entity))
    found: dict[str, dict[str, Any]] = {}
    for _, _, ident, key, entity in sorted(pairs, key=lambda pair: pair[:3]):
        if key not in found and ident not in taken:
            found[key] = entity
            taken.add(ident)
    return found


def _seen(entity: dict[str, Any]) -> dict[str, Any]:
    return {key: entity[key] for key in ("x", "y", "z", "rotation", "nodes", "overridden") if key in entity}


def _ref(row: dict[str, Any]) -> dict[str, Any]:
    """账本里的件在现场该是什么样：有读回用读回，并按精确容差认。"""
    seen = {k: v for k, v in (row.get("readback") or {}).items() if k in ("x", "z", "rotation", "nodes")}
    return {**row["item"], **seen, **({"exact": True} if seen else {}), **({"tree": True} if row.get("tree") else {})}


def _trees(refs: list[dict[str, Any]]) -> bool:
    return any(ref["kind"] == "prop" and (ref.get("tree") or TREE_NAME.search(ref["prefab"])) for ref in refs)


def _placed(rows: dict[str, Any], field: dict[str, Any], taken: set[tuple[int, int]]) -> dict[str, dict[str, Any]]:
    return match({key: _ref(row) for key, row in rows.items() if row["state"] == "placed"}, field, taken)


def _row(item: dict[str, Any], state: str, **extra: Any) -> dict[str, Any]:
    return {"op": item["op"], "item": item, "state": state, "at": now_iso(), **extra}


def _found(item: dict[str, Any], entity: dict[str, Any], adopted: bool) -> dict[str, Any]:
    tree = {"tree": True} if item["kind"] == "prop" and "rotation" not in entity else {}  # 树的读回没有朝向
    return _row(item, "placed", entity=entity["entity"], readback=_seen(entity), adopted=adopted, **tree)


def _retire(rows: dict[str, Any], item: dict[str, Any], held: dict[str, Any]) -> None:
    """文件里同一个 op 改过内容、旧件还在现场：换个键留着，remove 才撤得到。"""
    row = rows.get(item["op"])
    if row and item["op"] in held and row["item"] != item:
        tag = hashlib.sha256(json.dumps(row["item"], sort_keys=True).encode("utf-8")).hexdigest()[:8]
        rows[f"{item['op'][:55]}@{tag}"] = rows.pop(item["op"])


def _refused(status: int, body: Any) -> bool:
    """桥明确回绝、现场没动。409 多半说不清，只认游戏校验没过且写明什么都没改的这一句。"""
    if status == 409:
        if isinstance(body, dict) and body.get("code") == "DECOR_NOT_APPLIED":  # 桥在应用前停下、临时对象已清
            return True
        error = body.get("error") if isinstance(body, dict) else None
        return isinstance(error, str) and (error.endswith("; nothing was changed")
                                           or error.startswith("another build operation is in progress"))
    return 400 <= status < 500 and status not in (408, 425, 429, 499)


def _demolishes(body: dict[str, Any]) -> bool:
    doomed, sorted_out = body.get("willDemolish") or {}, body.get("demolition") or {}
    return bool(doomed.get("count") or doomed.get("items") or doomed.get("truncated") or sorted_out.get("collateralCount"))


def _broke(body: dict[str, Any]) -> bool:
    """资金不足：放在 unattributed 里，也认逐件错误里的。不是件放不下，不剔件。"""
    found = list(body.get("unattributed") or [])
    for row in body.get("ops") or []:
        found += row.get("errors") or []
    return any(error.get("type") == "NotEnoughMoney" for error in found if isinstance(error, dict))


def _clean(body: dict[str, Any]) -> bool:
    unchanged = body.get("unchanged")
    return body.get("applied") is False and isinstance(unchanged, dict) and unchanged.get("status") == "PASS"


# ---------------------------------------------------------------- Placemaker
def load_area(path: Path) -> tuple[dict[str, Any], dict[str, Any], str]:
    """区域文件 → (原文, 预览正文, 正文指纹)。边界和参数由桥判，这里只挡读不懂的和会被悄悄丢掉的。"""
    try:
        area = json.loads(Path(path).read_bytes().decode("utf-8-sig"))
    except ValueError as exc:
        raise Stop("FILE_INVALID", f"{path} 不是 UTF-8 JSON：{exc}") from exc
    spec = area.get("placemaker") if isinstance(area, dict) else None
    polygon = area.get("polygon") if isinstance(area, dict) else None
    if (not isinstance(spec, dict) or not isinstance(area.get("id"), str) or not re.fullmatch(r"[a-z0-9-]{3,48}", area["id"])
            or not isinstance(polygon, list) or len(polygon) < 3 or not all(map(_point, polygon))):
        raise Stop("FILE_INVALID", "区域文件需要 id（3–48 位小写字母、数字或连字符）、至少三个点的 polygon 和 placemaker 段")
    if unknown := sorted(spec.keys() - PM_AREA_KEYS):
        raise Stop("FILE_INVALID", f"placemaker 段里有不认识的键：{unknown}")
    values, features = spec.get("values", {}), spec.get("features", {})
    seed, clear = spec.get("seed", 1), spec.get("allowClear", False)
    if (not all(isinstance(spec.get(key), str) and spec[key] for key in ("recipe", "preset"))
            or not isinstance(values, dict) or not isinstance(features, dict)
            or type(seed) is not int or seed < 0 or type(clear) is not bool):
        raise Stop("FILE_INVALID", "placemaker 段需要 recipe、preset；values、features 是对象，seed 是非负整数，allowClear 是布尔")
    body = {"id": area["id"], "recipe": spec["recipe"], "preset": spec["preset"], "polygon": polygon, "values": values,
            "features": features, "seed": seed, "allowTerraform": False, "allowClear": clear}
    return area, body, hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _listed(value: Any) -> list[Any]:
    return (value.get("items") if isinstance(value, dict) else value) or []


def _rounded(value: Any) -> Any:
    if isinstance(value, float):
        return round(value)
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    return {key: _rounded(item) for key, item in value.items()} if isinstance(value, dict) else value


def _dirty(info: Any) -> bool:
    """桥自己说收尾没证实干净（开关没还原、临时对象没清掉、工具没关）。"""
    cleanup = info.get("cleanup") if isinstance(info, dict) else None
    return isinstance(cleanup, dict) and cleanup.get("ok") is False


def _ours(job: dict[str, Any], pending: dict[str, Any]) -> bool:
    return job["job"] == pending.get("job") or job.get("id") == pending.get("id")


def _stuck(body: dict[str, Any]) -> dict[str, Any] | None:
    """status 说上一件还没停下、可能仍会建成（守着，或市长点的建造还没完）：返回作业号和起因；否则 None。"""
    job = body.get("job") if isinstance(body.get("job"), dict) else {}
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    code = result.get("code")
    mayor = job.get("state") == "player_building"
    # 停着的预览、撤除这些正常进行中 stillRunning 也是 true，照 active、state 走；作业收了还 true 才算
    running = any(row.get("stillRunning") is True for row in (body, job, result)) and not job.get("active")
    if not (body.get("guard") or code in PM_STUCK_CODES or mayor or running):
        return None
    cause = result.get("cause") or (None if code in PM_STUCK_CODES else code)
    return {"job": job.get("job"), "cause": "BUILT_BY_PLAYER" if mayor else cause}


def _design(result: dict[str, Any]) -> dict[str, Any]:
    """批的是哪份设计：件数、素材、会清掉的东西、裁剪。实体号会变，按型号和位置比。"""
    doomed = sorted([str(row.get("prefab")), _rounded(row.get("x")), _rounded(row.get("z"))]
                    for row in _listed(result.get("willClear")))
    return {"counts": result.get("counts"), "assets": result.get("assets"), "willClear": doomed,
            "willClearCount": result.get("willClearCount"),
            **{key: _rounded(result.get(key)) for key in ("ring", "clippedAway")}}


def _center(group: dict[str, Any]) -> list[float] | None:
    center = group.get("center")
    if isinstance(center, dict):
        center = [center.get("x"), center.get("z")]
    return center if _point(center) else None


def _group_facts(group: dict[str, Any]) -> dict[str, Any]:
    return {"center": _center(group), "members": group.get("memberCount"),
            **{key: group.get(key) for key in ("group", "name", "upkeep")}}


def _near(rec: dict[str, Any], group: dict[str, Any]) -> bool:
    here, there = _center(group), rec.get("center")
    return not here or not there or math.dist(here, there) <= PM_SAME_M


def _same_group(rec: dict[str, Any], groups: list[dict[str, Any]]) -> dict[str, Any] | None:
    """账本里那一组还在不在：组名（=文件 id）、类型、位置都对上才算。撤掉的组号会给别人、读档后组号会变，号只在重名时挑。"""
    found = [group for group in groups if rec.get("name") and group.get("name") == rec["name"]
             and group.get("recipe") == rec.get("recipe") and _near(rec, group)]
    return next((group for group in found if group.get("group") == rec.get("group")), found[0] if found else None)


def _look_alike(rec: dict[str, Any], groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """号或位置对得上、组名不是本文件的同型组：本组被改过名，或市长另建的。分不清，不认作自己的。"""
    return [group for group in groups
            if group.get("recipe") == rec.get("recipe") and group.get("name") != rec.get("name") and _near(rec, group)
            and (group.get("group") == rec.get("group") or _center(group) and rec.get("center"))]


def _by_player(job: dict[str, Any] | None) -> dict[str, Any] | None:
    """预览停着时市长在面板点了建造：桥不取消，做完记 BUILT_BY_PLAYER。现场可能变了才返回回执。"""
    result = job.get("result") if job else None
    if not isinstance(result, dict) or result.get("code") != "BUILT_BY_PLAYER":
        return None
    return result if result.get("group") or result.get("applied") is not False or result.get("cleared") else None


def _changes(info: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """现场跟着变了的东西：清掉的、被新件压住隐藏的、撤组后留下的节点。返回 (回执里的件数, 明细)。"""
    counts: dict[str, Any] = {}
    detail: dict[str, Any] = {}
    for key in ("cleared", "newlyHidden", "leftBehind"):
        rows = info.get(key) if isinstance(info, dict) else None
        if rows is None or key != "newlyHidden" and not rows:
            continue
        detail[key] = rows
        counts[key] = info.get(f"{key}Count", len(rows) if isinstance(rows, list) else rows)
    return counts, detail


def _existing(result: dict[str, Any]) -> dict[str, Any]:
    """实际边界内现有的无主树和小品：不论清不清都报数。"""
    inside = result.get("existingInside")
    if not isinstance(inside, dict):
        return {"existingInside": None, "existingInside_note": "桥没有给出边界内现有的树和小品，别当作没有"}
    count = inside.get("count")
    shown = {"count": count, "trees": len(inside.get("trees") or []), "props": len(inside.get("props") or []),
             "truncated": bool(inside.get("truncated"))}
    return {"existingInside": shown,
            **({"existingInside_note": f"边界内现有无主树和小品 {count} 件，可能被压住或隐藏"} if count else {})}


def _new_groups(rec: dict[str, Any], groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """confirm 之后多出来的、同类型、落在这块地里（或桥没给中心）的组。"""
    xs, zs = [p[0] for p in rec["polygon"]], [p[1] for p in rec["polygon"]]
    found = []
    for group in groups:
        here = _center(group)
        if (group.get("group") not in rec["before"] and group.get("recipe") == rec["recipe"]
                and (not here or min(xs) - PM_SAME_M <= here[0] <= max(xs) + PM_SAME_M
                     and min(zs) - PM_SAME_M <= here[1] <= max(zs) + PM_SAME_M)):
            found.append(group)
    return found


def _write(path: Path, text: str) -> None:
    """先写临时文件再原子替换。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


# ---------------------------------------------------------------- 账本
def _read_book(path: Path) -> dict[str, Any]:
    """读账本并查缺键；读不了抛 ValueError。"""
    book = load_json(str(path))
    if not isinstance(book, dict) or not isinstance(book.get("saves"), dict):
        raise ValueError("缺 saves")
    for save_id, city in book["saves"].items():
        if not isinstance(city, dict) or not isinstance(city.get("ops"), dict):
            raise ValueError(f"saves.{save_id} 缺 ops")
        for key, row in city["ops"].items():
            item = row.get("item") if isinstance(row, dict) else None
            if not isinstance(item, dict) or not {"op", "state"} <= row.keys():
                raise ValueError(f"{key} 缺 op、item 或 state")
            need = {"kind", "prefab", "op", *(("nodes",) if item.get("kind") == "surface" else ("x", "z", "rotation"))}
            if not need <= item.keys():
                raise ValueError(f"{key} 的 item 缺 {sorted(need - item.keys())}")
    return book


# ---------------------------------------------------------------- 存档
def _save_baseline(token: str) -> dict[str, Any]:
    done = subprocess.run(
        [sys.executable, "-X", "utf8", str(Path(__file__).resolve().parent / "rollback_slots.py"), "save", "--lock-token", token],
        cwd=REPO_ROOT, capture_output=True, encoding="utf-8", check=False)
    try:
        result = json.loads(done.stdout)
    except json.JSONDecodeError:
        result = None
    if not isinstance(result, dict):
        return {"code": "BASELINE_NO_RECEIPT", "exit_code": done.returncode or 3}
    if result.get("code") == "SAVED" and (done.returncode or not result.get("slot")):
        return {"code": "BASELINE_NOT_CONFIRMED", "exit_code": done.returncode or 3}
    return result


class Decor:
    def __init__(self, token: str | None = None, *, lock_path: Path | None = None, log_dir: Path = LOG_DIR,
                 transport: Callable[..., Any] | None = None,
                 save_baseline: Callable[[str], dict[str, Any]] = _save_baseline) -> None:
        self.token, self.lock_path, self.log_dir, self.transport = token, lock_path, Path(log_dir), transport
        self.save_baseline = save_baseline
        self.lock: dict[str, Any] = {}
        self.uncertain = False          # 有结果说不清的请求：游戏保持暂停
        self.game: Any = None
        self.ledger_note: str | None = None
        self.stale: list[str] = []      # 文件里改过或删掉、现场还在的旧件

    # ------------------------------------------------------------ 读写桥
    def call(self, method: str, path: str, params: dict[str, Any], body: Any = None) -> tuple[int, Any]:
        """写请求只发一次；只读的断线或桥一时不应就重读。装饰路由的放行绑定在这里按正文生成。"""
        target = f"{path}?{urlencode(params)}" if params else path
        bound = (bridge_guard._decor_request(self.lock, self.token, target, body)
                 if path in bridge_guard.DECOR_PATHS and self.lock else None)
        tries = READ_TRIES if method == "GET" else 1
        for attempt in range(1, tries + 1):
            try:
                reply = bridge_guard.guarded_request(
                    method, target, role=bridge_guard.WRITER_ROLE if self.token else "snapshot-analyst",
                    lock_token=self.token, lock_path=self.lock_path, body=body, transport=self.transport,
                    timeout=TIMEOUT_S if bound else 15.0, return_http_error=True, decor=bound)
                if reply["status"] < 500 or attempt == tries:
                    break
            except bridge_guard.BridgeTransportError:
                if attempt == tries:
                    raise
            time.sleep(RETRY_S)
        answer = reply.get("body")
        try:
            answer = json.loads(answer)
        except (TypeError, ValueError):
            pass  # 不是 JSON 就原样留给人看
        return reply["status"], answer

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        status, body = self.call("GET", path, params or {})
        if status != 200 or not isinstance(body, dict):
            raise Stop("READ_FAILED", {"path": path, "status": status, "body": body})
        return body

    def require_bridge(self) -> None:
        capabilities = self.get("/ping").get("capabilities")
        if not isinstance(capabilities, list) or CAPABILITY not in capabilities:
            raise Stop("BRIDGE_NO_DECOR", f"现装的桥没有 {CAPABILITY} 能力，放不了也读不了小品和铺面；换上带它的桥再跑。没有发任何写请求")

    def read_field(self, points: list[list[float]], pad: float = 4.0, trees: bool = False) -> dict[str, Any]:
        """读包住这些点的现场；超过单框上限就分格读，截断就四分再读。读不全就停，不拿半份现场做判断。"""
        xs, zs = [p[0] for p in points], [p[1] for p in points]
        x0, z0, x1, z1 = min(xs) - pad, min(zs) - pad, max(xs) + pad, max(zs) + pad
        nx, nz = math.ceil((x1 - x0) / BOX_MAX), math.ceil((z1 - z0) / BOX_MAX)
        merged: dict[str, dict[tuple[int, int], Any]] = {"props": {}, "surfaces": {}, "trees": {}}
        wanted = ("props", "surfaces", "trees") if trees else ("props", "surfaces")
        scene: list[Any] = []
        frame = None
        boxes = [(x0 + (x1 - x0) * i / nx, z0 + (z1 - z0) * j / nz,
                  x0 + (x1 - x0) * (i + 1) / nx, z0 + (z1 - z0) * (j + 1) / nz) for i in range(nx) for j in range(nz)]
        while boxes:
            left, top, right, bottom = boxes.pop(0)
            box = {"x0": left, "z0": top, "x1": right, "z1": bottom}
            body = self.get("/city/decor", {**{k: round(v, 3) for k, v in box.items()},
                                            **({"trees": "true"} if trees else {})})
            if body.get("truncated") is True and max(right - left, bottom - top) > MIN_BOX:
                x, z = (left + right) / 2, (top + bottom) / 2
                boxes += [(left, top, x, z), (x, top, right, z), (left, z, x, bottom), (x, z, right, bottom)]
                continue
            if (body.get("complete") is not True or body.get("truncated") is not False
                    or any(not isinstance(body.get(kind), list) for kind in wanted)):
                raise Stop("FIELD_INCOMPLETE", {"box": box, "why": "现场读回不全或超过上限，缩到最小框仍读不全"})
            scene.append(body.get("scene"))
            frame = body.get("frame")
            for kind in wanted:
                merged[kind].update({_id(entity): entity for entity in body[kind]})
        if any(s != scene[0] for s in scene):
            raise Stop("CITY_CHANGED", "分格读取途中换了载入的城市")
        return {"scene": scene[0], "frame": frame, "complete": True, "truncated": False,
                **{kind: list(rows.values()) for kind, rows in merged.items()}}

    def survey(self, refs: list[dict[str, Any]], must_see: bool = False) -> dict[str, Any]:
        """按要找的件读现场。must_see：小品有没见着的，带上树再读一次，免得把名字认不出的树当成没放下。"""
        trees = _trees(refs)
        field = self.read_field(_points(refs), trees=trees)
        props = {str(i): ref for i, ref in enumerate(refs) if ref["kind"] == "prop"}
        if must_see and not trees and len(match(props, field, set())) < len(props):
            field = self.read_field(_points(refs), trees=True)
        return field

    def idle(self) -> bool:
        for attempt in range(IDLE_TRIES):
            if attempt:
                time.sleep(IDLE_S)
            tools = self.get("/build/tools/status").get("tools")
            if isinstance(tools, list) and tools and all(tool.get("stage") == "Idle" for tool in tools):
                return True
        return False

    # ------------------------------------------------------------ 锁和账本
    def take_lock(self, formal: bool) -> None:
        self.lock = bridge_guard.validate_work_order_lock(self.token, lock_path=self.lock_path)
        if formal and (self.lock["synthetic"] or self.lock.get("traffic_test")):
            raise Stop("LOCK_NOT_FORMAL", "要用主城的正式施工锁")

    def read_input(self, load: Callable[[Path], tuple[Any, ...]], path: Path) -> tuple[Any, ...]:
        """装饰文件、区域文件不能放在账本的路径上：会被当成坏账本，记账时还会盖掉它。"""
        loaded = load(path)
        if Path(path).resolve().parent == self.log_dir.resolve() and Path(path).name.lower() in {
                f"{loaded[0]['id']}{end}" for end in (".json", ".json.bak", ".pm.json", ".last.json", ".pm.last.json", ".dropped.json")}:
            raise Stop("FILE_INVALID", f"{path} 是账本的位置：换个文件名（如 {loaded[0]['id']}.area.json）再跑，什么都没发")
        return loaded

    def load_book(self, ident: str) -> dict[str, Any] | None:
        """主账本读不了就用 .bak 并写明；两份都没有是新账本，有而都读不了就停。"""
        path = self.log_dir / f"{ident}.json"
        faults: list[str] = []
        for candidate in (path, path.with_name(f"{path.name}.bak")):
            if not candidate.exists():
                faults.append(f"{candidate}：不存在")
                continue
            try:
                book = _read_book(candidate)
            except (OSError, ValueError) as exc:
                faults.append(f"{candidate}：{exc}")
                continue
            if candidate != path:
                self.ledger_note = f"主账本读不了，改用备份：{faults[0]}"
            return {**book, "id": ident}
        if any(not fault.endswith("：不存在") for fault in faults):
            raise Stop("LEDGER_BROKEN", "；".join(faults))
        return None

    def ledger(self, ident: str, fingerprint: str) -> tuple[dict[str, Any], dict[str, Any]]:
        book = self.load_book(ident) or {"id": ident, "saves": {}}
        city = book["saves"].setdefault(self.lock["save_id"], {"ops": {}})
        city["fingerprint"] = fingerprint
        return book, city["ops"]

    def check_city(self, book: dict[str, Any]) -> dict[str, Any]:
        """游戏里打开的城市要和锁对得上：比对回滚台账和装饰账本记的城市血统号。返回读到的状态。"""
        state = self.get("/state")
        session = state.get("session") if isinstance(state.get("session"), dict) else {}
        guid, name = session.get("sessionGuid"), state.get("cityName")
        if not str(guid or "").strip("0-"):
            raise Stop("SESSION_UNKNOWN", "桥没有给出城市血统号，核对不了打开的是不是锁里那座城")
        save_id = self.lock["save_id"]
        city = book["saves"][save_id]
        try:
            slots = work_order_lock.read_ledger(work_order_lock.ledger_path(self.lock_path)) or {}
        except work_order_lock.LockError as exc:
            raise Stop("CITY_UNVERIFIED", f"回滚台账读不了：{exc}") from exc
        bound = (slots.get("cities") or {}).get(work_order_lock.city_key(save_id, self.lock["synthetic"])) or {}
        for where, known in (("回滚台账", bound), ("装饰账本", city)):
            if known.get("session_guid") and known["session_guid"] != guid:
                raise Stop("CITY_MISMATCH", f"save_id {save_id} 在{where}里是「{known.get('city_name')}」（{known['session_guid']}），"
                                            f"游戏里打开的是「{name}」（{guid}）。什么都没动；换回那座城再跑")
        city.update(session_guid=guid, city_name=name)
        return state

    def keep(self, book: dict[str, Any]) -> None:
        """先写临时文件再原子替换。备份和主文件是同一份最新内容：旧一版会丢掉刚记下的 sent，拿来恢复会重发。"""
        path = self.log_dir / f"{book['id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(book, ensure_ascii=False, separators=(",", ":")) + "\n"
        for target in (path.with_name(f"{path.name}.bak"), path):
            _write(target, text)

    def report(self, ident: str, receipt: dict[str, Any], detail: dict[str, Any]) -> dict[str, Any]:
        """剔除清单和完整结果落盘；回执只带计数和路径。"""
        last = self.log_dir / f"{ident}.last.json"
        if self.ledger_note:
            receipt = {**receipt, "ledger_note": self.ledger_note}
        if "dropped" in detail:
            path = self.log_dir / f"{ident}.dropped.json"
            dump_json({"id": ident, "at": now_iso(), "dropped": detail["dropped"]}, str(path))
            receipt = {**receipt, "dropped": len(detail["dropped"]), "dropped_file": str(path)}
        dump_json({"at": now_iso(), **receipt, **detail}, str(last))
        return {**receipt, "last": str(last)}

    # ------------------------------------------------------------ 暂停
    def paused(self, work: Callable[[], Any], book: dict[str, Any] | None = None) -> Any:
        """短暂停里做完。原本停着的不替人放开；有结果说不清的请求就保持暂停，记进账本。"""
        hold = sim_hold.Hold(self.call)
        try:
            hold.pause()
        except (sim_hold.HoldError, bridge_guard.BridgeGuardError):
            self.game = {"paused": None, "note": "没能确认暂停；暂停指令可能已经生效，看一眼游戏停没停"}
            raise
        city = book["saves"][self.lock["save_id"]] if book else {}
        left = city.get("left_paused")
        try:
            return work()
        finally:
            if self.uncertain:
                self.game = {"paused": True, "note": "有结果未定的请求，游戏保持暂停"}
                city["left_paused"] = True
            elif not hold.was_running:
                self.game = {"paused": True, "note": LEFT_PAUSED if left else "开始前游戏就停着，保持暂停"}
            else:
                city.pop("left_paused", None)
                try:
                    self.game = hold.release()
                except (sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
                    self.game = {"paused": None, "note": f"交还时没有得到确认，看一眼游戏停没停：{exc}"}
            if book and city.get("left_paused") != left:
                self.keep(book)

    def attempt(self, work: Callable[[], Any], book: dict[str, Any]) -> dict[str, Any] | None:
        """中途出错不往外抛：返回出错原因，让回执和 last.json 照实记下已办的件。"""
        try:
            self.paused(work, book)
        except (Stop, sim_hold.HoldError, bridge_guard.BridgeGuardError, OSError, ValueError) as exc:
            return {"code": getattr(exc, "code", "FILE_ERROR"), "reason": getattr(exc, "reason", str(exc))}
        return None

    def outcome(self, done: str, rows: dict[str, Any], counts: dict[str, int], halted: list[Any],
                failure: dict[str, Any] | None) -> dict[str, Any]:
        unknown = sum(row["state"] in ("sent", "unknown") for row in rows.values())
        code = (failure["code"] if failure else "RESULT_UNKNOWN" if unknown else "HALTED" if halted else done)
        receipt = {"ok": code == done and done != "NOTHING_PLACED", "code": code, **counts, "unknown": unknown,
                   "halted": [h["code"] for h in halted], "game": self.game}
        if failure:
            receipt["reason"] = failure["reason"]
        if self.uncertain and not unknown:
            receipt["next"] = "账本没有未定件，再跑一次不是只读回，会照常预演和放置；先等工具空闲、看清现场"
        return receipt

    def baseline(self) -> None:
        result = self.save_baseline(self.token)
        if result.get("code") != "SAVED":
            exit_code = result.get("exit_code")
            self.uncertain = type(exit_code) is not int or exit_code >= 3
            raise Stop("BASELINE_FAILED", result, 3 if self.uncertain else 2)

    # ------------------------------------------------------------ 结果未定的件
    def reconcile(self, book: dict[str, Any], rows: dict[str, Any], live: dict[str, Any]) -> dict[str, Any] | None:
        """账本里有发出过、没结果的件时，这次只读回记账，一个写请求也不发。"""
        open_rows = {key: row for key, row in rows.items() if row["state"] in ("sent", "unknown")}
        if not open_rows:
            return None
        idle = self.idle()
        field = self.survey([_ref(row) for row in open_rows.values()], must_see=True)
        taken: set[tuple[int, int]] = set()
        _placed(rows, field, taken)
        found = match({key: _ref(row) for key, row in open_rows.items()}, field, taken)
        counts = {"placed": 0, "removed": 0, "dropped": 0, "unknown": 0}
        for key, row in open_rows.items():
            entity, removing = found.get(key), row.get("action") == "remove"
            if entity and (idle or not removing):
                state = "placed"
                row.update(entity=entity["entity"], readback=_seen(entity), adopted=row.get("adopted", False))
                if row["item"]["kind"] == "prop" and "rotation" not in entity:
                    row["tree"] = True
            elif idle and not entity:
                state = "removed" if removing else "dropped"
                if not removing:
                    row["reason"] = "发出后读回现场没有"
            else:
                state = "unknown"
            row.update(state=state, at=now_iso())
            counts[state] += 1
        game = {}
        if book["saves"][self.lock["save_id"]].get("left_paused") and not counts["unknown"]:
            if (live.get("simulation") or {}).get("paused") is True:
                game = {"game": {"paused": True, "note": LEFT_PAUSED}}
        self.keep(book)
        return {"ok": False, "code": "RECONCILED", **counts, **game,
                "note": "这次只读回上次没有结果的件，没有发任何写请求；" + (
                    "还有说不清的，工具空闲后再跑一次" if counts["unknown"] else "核对清楚了，再跑一次继续办")}

    # ------------------------------------------------------------ 预演
    def dry_run(self, path: str, body: dict[str, Any]) -> tuple[int, Any]:
        self.uncertain = True   # 没回音的预演可能还在跑
        try:
            status, reply = self.call("POST", path, {}, body=body)
        except bridge_guard.BridgeTransportError:
            raise
        except bridge_guard.BridgeGuardError:
            self.uncertain = False  # 守卫没有放行，请求没有发出
            raise
        self.uncertain = status >= 500
        return status, reply

    def preview_batch(self, items: list[dict[str, Any]], dropped: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Any]:
        """返回 (能放的件, 停下原因或 None)。放不下的逐轮剔除。"""
        for _ in range(DROP_ROUNDS):
            if not items:
                return [], None
            ops = {item["op"]: item for item in items}
            status, body = self.dry_run(bridge_guard.DECOR_PLACE_PREVIEW_PATH, body_for(items))
            info = body if isinstance(body, dict) else {}
            if status == 400 and info.get("code") == "DECOR_INVALID" and info.get("rejected"):
                bad = {row.get("op"): [{"type": row.get("reason"), "detail": row.get("detail")}] for row in info["rejected"]}
            elif status == 200:
                if not _clean(info):
                    self.uncertain = True
                    raise Stop("PREVIEW_RESIDUE", {"why": "预演没有确认现场复原", "unchanged": info.get("unchanged")}, 3)
                result = info.get("result") or {}
                if _demolishes(info) or result.get("deleted") or result.get("deletedCount") or result.get("deletedTruncated"):
                    return [], {"code": "PREVIEW_DEMOLITION", "willDemolish": info.get("willDemolish"), "ops": list(ops)}
                if _broke(info):
                    return [], {"code": "NOT_ENOUGH_MONEY", "why": "资金不足，整批没放，一件也没剔", "cost": info.get("cost"),
                                "ops": list(ops)}
                loose = info.get("unattributed") or []
                hidden = [e for e in loose if HIDES.search(str(e.get("type")))]
                # 隐藏条目都指得出是本批哪一件就剔掉它；指不出就整批停
                if loose and not (len(hidden) == len(loose) and all(e.get("op") in ops for e in hidden)):
                    return [], {"code": "PREVIEW_HIDES" if hidden and len(hidden) == len(loose) else "PREVIEW_UNATTRIBUTED",
                                "errors": loose, "ops": list(ops)}
                # 桥指得出是谁压的就记在那件的错误里，走下面逐件剔除；一条都指不出才按总数停
                attributed = any(HIDES.search(str(e.get("type"))) for row in info.get("ops") or [] for e in row.get("errors") or [])
                if info.get("willHide") and not hidden and not attributed:
                    return [], {"code": "PREVIEW_HIDES", "willHide": info.get("willHide"), "ops": list(ops)}
                rows = {row.get("op"): row for row in info.get("ops") or []}
                if rows.keys() != ops.keys():
                    return [], {"code": "PREVIEW_INCOMPLETE", "ops": list(ops)}
                bad = {op: row.get("errors") or [] for op, row in rows.items() if row.get("ok") is not True}
                for e in hidden:
                    bad.setdefault(e["op"], []).append({"type": e["type"], "detail": e.get("entity")})
                if not bad:
                    if info.get("verdict") == "pass":
                        return items, None
                    return [], {"code": "PREVIEW_NOT_PASS", "verdict": info.get("verdict"), "ops": list(ops)}
            else:
                return [], {"code": "PREVIEW_FAILED", "status": status, "body": body}
            if not bad.keys() <= ops.keys():
                return [], {"code": "PREVIEW_UNMATCHED", "body": body}
            gone: set[str] = set()
            for op in (item["op"] for item in items):
                errors = bad.get(op)
                # 只和本轮已剔掉的件相碰的先留下，下一轮再看
                if errors is None or errors and all(error.get("withOp") in gone for error in errors):
                    continue
                gone.add(op)
                dropped.append({"op": op, "kind": ops[op]["kind"], "prefab": ops[op]["prefab"], "errors": errors})
            items = [item for item in items if item["op"] not in gone]
        return [], {"code": "PREVIEW_NOT_CLEAN", "why": f"预演 {DROP_ROUNDS} 轮还有放不下的件",
                    "ops": [item["op"] for item in items]}

    # ------------------------------------------------------------ 发送
    def send(self, book: dict[str, Any], rows: dict[str, Any], items: list[dict[str, Any]], held: dict[str, Any],
             dropped: list[dict[str, Any]], done: set[str]) -> Any:
        """先落盘 sent 再发，发一次。返回停下原因或 None。"""
        for item in items:
            _retire(rows, item, held)
        before = {item["op"]: rows.get(item["op"]) for item in items}
        for item in items:
            rows[item["op"]] = _row(item, "sent", action="place")
        self.keep(book)

        def undo() -> None:
            for op, row in before.items():
                if row is None:
                    rows.pop(op, None)
                else:
                    rows[op] = row

        def lost(why: Any, ops: Any = None) -> dict[str, Any]:
            for item in items:
                if ops is None or item["op"] in ops:
                    rows[item["op"]]["state"] = "unknown"
            self.uncertain = True
            self.keep(book)
            return {"code": "RESULT_UNKNOWN", "why": why, "next": "不要重发；工具空闲后再跑一次，本命令只读回核对"}

        self.uncertain = True  # 发出到核对清楚之间被中断（含 Ctrl-C）也保持暂停
        try:
            status, body = self.call("POST", bridge_guard.DECOR_PLACE_PATH, {}, body=body_for(items))
        except bridge_guard.BridgeTransportError as exc:
            return lost(str(exc))
        except bridge_guard.BridgeGuardError:
            self.uncertain = False
            undo()  # 守卫没有放行，请求没有发出
            self.keep(book)
            raise
        info = body if isinstance(body, dict) else {}
        if status != 200 or info.get("placed") is not True:
            if not _refused(status, info):
                return lost({"status": status, "body": body})
            self.uncertain = False
            undo()
            if _broke(info):
                self.keep(book)
                return {"code": "NOT_ENOUGH_MONEY", "why": "资金不足，整批没放", "status": status, "error": info.get("error"),
                        "ops": [item["op"] for item in items]}
            errors = {row.get("op"): row.get("errors") for row in info.get("ops") or [] if row.get("ok") is False}
            errors.update({row.get("op"): [{"type": row.get("reason")}] for row in info.get("rejected") or []})
            for item in items:
                if item["op"] in errors:
                    rows[item["op"]] = _row(item, "dropped", reason="正式放置被拒", errors=errors[item["op"]])
                    dropped.append({"op": item["op"], "kind": item["kind"], "prefab": item["prefab"], "errors": errors[item["op"]]})
            self.keep(book)
            return {"code": "PLACE_REFUSED", "status": status, "error": info.get("error"), "ops": [item["op"] for item in items]}
        receipts = {row.get("op"): row for row in info.get("ops") or []}
        confirmed = [item for item in items if receipts.get(item["op"], {}).get("present") is True]
        try:
            field = self.survey([_ref(row) for row in rows.values() if row["state"] == "placed"] + items, must_see=True)
        except (Stop, bridge_guard.BridgeGuardError) as exc:
            return lost(f"发出后没读到现场：{exc}")
        taken: set[tuple[int, int]] = set()
        _placed(rows, field, taken)
        found = match({item["op"]: item for item in confirmed}, field, taken)
        done.update(found)
        for item in items:
            if item["op"] in found:
                rows[item["op"]] = _found(item, found[item["op"]], adopted=False)
        missing = {item["op"] for item in items} - found.keys()
        if missing:
            return lost("桥回了成功，现场对不上这几件", missing)
        self.uncertain = False
        self.keep(book)
        return None

    def _missing(self, rows: dict[str, Any], items: list[dict[str, Any]],
                 field: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any], int]:
        """读现场分出缺的件；已有的认账。返回 (缺件, 账本里还在现场的, 本次没放、现场已有的件数)。"""
        taken: set[tuple[int, int]] = set()
        held = _placed(rows, field, taken)
        by_op = {item["op"]: item for item in items}
        self.stale = sorted({rows[key]["op"] for key in held
                             if not rows[key].get("adopted") and by_op.get(rows[key]["op"]) != rows[key]["item"]})
        present = set()
        for key, entity in held.items():
            row = rows[key]
            row.update(entity=entity["entity"], readback=_seen(entity))
            if by_op.get(row["op"]) == row["item"]:
                present.add(row["op"])
        found = match({item["op"]: item for item in items if item["op"] not in present}, field, taken)
        for op, entity in found.items():
            _retire(rows, by_op[op], held)
            # 本文件发过的（读回时没见着、撤过后读了旧档）仍算自己的，其余才是认账
            old = rows.get(op) or {}
            ours = (old.get("item") == by_op[op] and (old.get("adopted") is False or old.get("action") == "place")
                    and _gap(_ref(old), entity) is not None)  # 有读回的要精确对上，旁边的同型件不算
            rows[op] = _found(by_op[op], entity, adopted=not ours)
        return [item for item in items if item["op"] not in present and item["op"] not in found], held, len(present) + len(found)

    def _look(self, rows: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
        """读文件里的件和账本里在场的件（旧位置可能在文件范围外）。"""
        return self.survey(items + [_ref(row) for row in rows.values() if row["state"] == "placed"])

    # ------------------------------------------------------------ 命令
    def preview(self, path: Path) -> dict[str, Any]:
        doc, items, fingerprint = self.read_input(load_doc, path)
        self.take_lock(formal=False)
        self.require_bridge()
        _, rows = self.ledger(doc["id"], fingerprint)  # 只读不写
        dropped: list[dict[str, Any]] = []
        halted: list[Any] = []

        def work() -> tuple[int, int]:
            field = self._look(rows, items)
            missing, _, present = self._missing(json.loads(json.dumps(rows)), items, field)
            passed = 0
            for chunk in _chunks(missing):
                keep, halt = self.preview_batch(chunk, dropped)
                passed += len(keep)
                if halt:
                    halted.append(halt)
                    if self.uncertain:
                        break
            return passed, present

        passed, present = self.paused(work)
        return self.report(doc["id"], {"ok": not halted, "code": "PREVIEW_HALTED" if halted else "PREVIEWED", "passed": passed,
                                       "existing": present, "halted": [h["code"] for h in halted], "game": self.game},
                           {"dropped": dropped, "halts": halted})

    def _approved(self, doc: dict[str, Any]) -> None:
        if not isinstance(doc.get("approval"), str) or not doc["approval"].strip():
            raise Stop("APPROVAL_MISSING", "装饰文件的 approval 是空的：写上市长批准原话或委托文件名")

    def place(self, path: Path) -> dict[str, Any]:
        doc, items, fingerprint = self.read_input(load_doc, path)
        self._approved(doc)
        self.take_lock(formal=True)
        self.require_bridge()
        book, rows = self.ledger(doc["id"], fingerprint)
        state = self.check_city(book)
        if settled := self.reconcile(book, rows, state):
            return self.report(doc["id"], settled, {})
        dropped: list[dict[str, Any]] = []
        halted: list[Any] = []
        done: set[str] = set()
        counts = {"placed": 0, "existing": 0}
        wanted = 0

        def work() -> None:
            nonlocal wanted
            field = self._look(rows, items)
            missing, held, counts["existing"] = self._missing(rows, items, field)
            wanted = len(missing)
            self.keep(book)
            saved = False
            for chunk in _chunks(missing):
                start = len(dropped)
                keep, halt = self.preview_batch(chunk, dropped)
                for row in dropped[start:]:
                    item = next(item for item in chunk if item["op"] == row["op"])
                    _retire(rows, item, held)
                    rows[row["op"]] = _row(item, "dropped", reason="预演没过", errors=row["errors"])
                self.keep(book)
                if not halt and keep:
                    if not saved:  # 有东西要发才存基准
                        self.baseline()
                        saved = True
                    halt = self.send(book, rows, keep, held, dropped, done)
                if halt:
                    halted.append(halt)
                    if self.uncertain:
                        break

        failure = self.attempt(work, book)
        counts["placed"] = len(done)
        finished = "NOTHING_PLACED" if wanted and not done else "PLACED"
        receipt = self.outcome(finished, rows, counts, halted, failure)
        if self.stale:
            receipt["old_left"] = len(self.stale)
        return self.report(doc["id"], receipt, {"dropped": dropped, "halts": halted, "old_ops": self.stale})

    def remove(self, path: Path, only: list[str] | None = None) -> dict[str, Any]:
        if only is not None and not only:
            raise Stop("OPS_EMPTY", "--ops 是空的，什么都没撤；要撤本文件全部件就不带 --ops")
        doc, _, fingerprint = self.read_input(load_doc, path)
        self._approved(doc)
        self.take_lock(formal=True)
        self.require_bridge()
        book, rows = self.ledger(doc["id"], fingerprint)
        state = self.check_city(book)
        if settled := self.reconcile(book, rows, state):
            return self.report(doc["id"], settled, {})
        if only and (unknown_ops := set(only) - {row["op"] for row in rows.values()}):
            raise Stop("OP_UNKNOWN", f"账本里没有这些 op：{sorted(unknown_ops)}")
        # 已记撤除、有读回的也查一遍：读了旧档，件会原样回来
        mine = {key: row for key, row in rows.items()
                if (row["state"] == "placed" or row["state"] == "removed" and row.get("readback"))
                and (row["op"] in only if only else not row.get("adopted"))}
        chosen = dict(sorted(mine.items(), key=lambda pair: pair[1]["state"] != "placed"))
        spared = 0 if only else sum(row["state"] == "placed" and bool(row.get("adopted")) for row in rows.values())
        counts = {"removed": 0, "already_gone": 0, "kept_existing": spared}
        halted: list[Any] = []
        sent: list[str] = []
        saved = False

        def ready() -> None:
            nonlocal saved
            if not saved:  # 预演过了、真要撤才存基准
                self.baseline()
                saved = True

        def work() -> None:
            field = self.survey([_ref(row) for row in chosen.values()])
            taken: set[tuple[int, int]] = set()
            # 不撤的件先认走自己那一件，免得同位的被一起撤掉
            _placed({key: row for key, row in rows.items() if key not in chosen}, field, taken)
            found = match({key: _ref(row) for key, row in chosen.items()}, field, taken)
            for key, row in chosen.items():
                if key not in found and row["state"] == "placed":
                    row.update(state="removed", at=now_iso(), reason="现场已经没有")
                    counts["already_gone"] += 1
            self.keep(book)
            for chunk in _chunks(list(found.items())):
                if halt := self.remove_batch(book, rows, chunk, ready, sent):
                    halted.append(halt)
                    if self.uncertain:
                        break

        failure = self.attempt(work, book) if chosen else None
        counts["removed"] = sum(rows[key]["state"] == "removed" for key in sent)
        return self.report(doc["id"], self.outcome("REMOVED", rows, counts, halted, failure), {"halts": halted})

    def remove_batch(self, book: dict[str, Any], rows: dict[str, Any], chunk: list[tuple[str, dict[str, Any]]],
                     ready: Callable[[], None], sent: list[str]) -> Any:
        body = {"items": [{"op": key, **entity["entity"], "prefab": entity["prefab"], "x": entity["x"], "z": entity["z"]}
                          for key, entity in chunk]}
        status, reply = self.dry_run(bridge_guard.DECOR_REMOVE_PREVIEW_PATH, body)
        info = reply if isinstance(reply, dict) else {}
        if status == 200 and not _clean(info):
            self.uncertain = True
            raise Stop("PREVIEW_RESIDUE", {"why": "预演没有确认现场复原", "unchanged": info.get("unchanged")}, 3)
        if (status != 200 or info.get("verdict") != "pass" or _demolishes(info) or info.get("unattributed")
                or info.get("willHide")):
            return {"code": "REMOVE_PREVIEW_REFUSED", "status": status, "body": reply}
        ready()
        before = {key: rows[key]["state"] for key, _ in chunk}
        for key, _ in chunk:
            rows[key].update(state="sent", action="remove", at=now_iso())
        self.keep(book)
        sent.extend(before)

        def undo() -> None:
            for key, state in before.items():
                rows[key]["state"] = state
            self.keep(book)

        def lost(why: Any, keys: list[str]) -> dict[str, Any]:
            for key in keys:
                rows[key].update(state="unknown")
            self.uncertain = True
            self.keep(book)
            return {"code": "RESULT_UNKNOWN", "why": why, "next": "不要重发；工具空闲后再跑一次，本命令只读回核对"}

        keys = [key for key, _ in chunk]
        self.uncertain = True  # 发出到核对清楚之间被中断（含 Ctrl-C）也保持暂停
        try:
            status, reply = self.call("POST", bridge_guard.DECOR_REMOVE_PATH, {}, body=body)
        except bridge_guard.BridgeTransportError as exc:
            return lost(str(exc), keys)
        except bridge_guard.BridgeGuardError:
            self.uncertain = False
            undo()
            raise
        info = reply if isinstance(reply, dict) else {}
        if status != 200 or info.get("removed") is not True:
            if not _refused(status, info):
                return lost({"status": status, "body": reply}, keys)
            self.uncertain = False
            undo()
            return {"code": "REMOVE_REFUSED", "status": status, "body": reply}
        try:
            field = self.survey([_ref(rows[key]) for key in keys])
        except (Stop, bridge_guard.BridgeGuardError) as exc:
            return lost(f"发出后没读到现场：{exc}", keys)
        left = {_id(entity) for kind in ("props", "surfaces", "trees") for entity in field[kind]}
        gone = {row.get("op") for row in info.get("ops") or [] if row.get("gone") is True}
        stay = []
        for key, entity in chunk:
            if key in gone and _id(entity) not in left:
                rows[key].update(state="removed", at=now_iso())
            else:
                stay.append(key)
        if stay:
            return lost("桥回了成功，现场还在", stay)
        self.uncertain = False
        self.keep(book)
        return None

    def status(self, path: Path) -> dict[str, Any]:
        doc, items, fingerprint = self.read_input(load_doc, path)
        if self.token:
            self.take_lock(formal=False)
        self.require_bridge()
        saves = (self.load_book(doc["id"]) or {"saves": {}})["saves"]
        # 没给锁时不知道打开的是哪座城：账本里只有一座就按它核对
        cities = [self.lock["save_id"]] if self.lock else list(saves)
        city = saves.get(cities[0], {}) if len(cities) == 1 else {}
        rows = city.get("ops", {})
        states: dict[str, int] = {}
        for row in rows.values():
            states[row["state"]] = states.get(row["state"], 0) + 1
        field = self._look(rows, items)
        missing, _, present = self._missing(json.loads(json.dumps(rows)), items, field)
        return self.report(doc["id"], {"ok": True, "code": "STATUS", "items": len(items), "present": present,
                                       "missing": len(missing), "ledger": states,
                                       "file_changed": bool(city) and city.get("fingerprint") != fingerprint},
                           {"missing_ops": [item["op"] for item in missing]})

    def scan(self, area_path: Path, out: Path) -> dict[str, Any]:
        area = load_json(str(area_path))
        polygon = area.get("polygon") if isinstance(area, dict) else None
        if not isinstance(polygon, list) or len(polygon) < 3 or not all(map(_point, polygon)):
            raise Stop("FILE_INVALID", "区域文件需要至少三个点的 polygon")
        if self.token:
            self.take_lock(formal=False)
        self.require_bridge()
        field = self.read_field(polygon, SCAN_PAD_M, trees=True)
        dump_json(field, str(out))
        return {"ok": True, "code": "SCANNED", **{k: len(field[k]) for k in ("props", "surfaces", "trees")}, "file": str(out)}

    # ------------------------------------------------------------ Placemaker：读
    def pm_open(self, formal: bool) -> None:
        self.take_lock(formal=formal)
        capabilities = self.get("/ping").get("capabilities")
        if not isinstance(capabilities, list) or PM_CAPABILITY not in capabilities:
            status, body = self.call("GET", "/placemaker/status", {})
            missing = body.get("missing") if isinstance(body, dict) else None
            raise Stop("BRIDGE_NO_PLACEMAKER", f"现装的桥没有 {PM_CAPABILITY} 能力（没换桥、没装 Placemaker 或它的版本对不上）"
                                               + (f"，缺成员：{missing}" if missing else "") + "。没有发任何写请求")

    def pm_job(self, job_id: str | None = None) -> dict[str, Any] | None:
        body = self.get("/placemaker/status", {"job": job_id} if job_id else None)
        job = body.get("job")
        job = job if isinstance(job, dict) and job.get("job") else None
        if stuck := _stuck(body):
            return {**(job or {"job": None}), "stuck": stuck}
        return job

    def pm_require_stopped(self) -> None:
        """上一件还没停下：一个写请求也不发，停着的预览记录和账本原样留着，不放开游戏。"""
        job = self.pm_job()
        stuck = job.get("stuck") if job else None
        if not stuck:
            return
        self.uncertain = True
        self.game = {"note": "本命令没有发任何写请求，也没有放开游戏"}
        mayor = stuck["cause"] == "BUILT_BY_PLAYER"
        raise Stop("BUILT_BY_PLAYER" if mayor else PM_NOT_STOPPED, {
            "stillRunning": True, **stuck, "next": PM_STUCK_NEXT,
            **({"why": "是市长在面板点的建造，本命令不再建；停下后下一条命令按市长代建记账"} if mayor else {})}, 3)

    def pm_wait(self, job_id: str, kind: str) -> tuple[int, dict[str, Any]] | None:
        """轮询到出结果：预览停住看 preview，其余看作业结束后的 status、result。桥认不得这个 job 返回 None。"""
        for turn in range(PM_POLLS):
            if turn:
                time.sleep(PM_POLL_S)
            job = self.pm_job(job_id)
            if job is None or job["job"] != job_id:
                return None
            if kind == "preview" and job.get("state") == "previewed" and isinstance(job.get("preview"), dict):
                return 200, job["preview"]
            if not job.get("active"):
                result = job.get("result")
                return (job.get("status") or 200, result) if isinstance(result, dict) else None
        self.uncertain = True
        raise Stop("JOB_TIMEOUT", f"桥上的作业 {job_id} 一直没完，核对后再跑", 3)

    def pm_post(self, path: str, body: dict[str, Any], kind: str) -> tuple[int, dict[str, Any]]:
        """写请求只发一次；202 按 job 轮询。状态 0 = 没等到结果，调用方去查现场，不重发。"""
        try:
            status, reply = self.call("POST", path, {}, body=body)
            info = reply if isinstance(reply, dict) else {"body": reply}
            if status != 202:
                return status, info
            done = self.pm_wait(info["job"], kind) if info.get("job") else None
            return done or (0, info)
        except bridge_guard.BridgeTransportError as exc:
            return 0, {"error": str(exc)}

    def pm_groups(self) -> list[dict[str, Any]]:
        body = self.get("/placemaker/groups")
        groups = body.get("groups")
        if not isinstance(groups, list) or body.get("truncated"):
            raise Stop("GROUPS_INCOMPLETE", "读不全已建的组，不能据此判断建没建、撤没撤")
        return groups

    # ------------------------------------------------------------ Placemaker：停着的预览和暂停
    def pending(self) -> dict[str, Any] | None:
        """停着的预览和它之前游戏在不在走；跨命令保存。"""
        path = self.log_dir / PM_PENDING
        return load_json(str(path)) if path.exists() else None

    def set_pending(self, row: dict[str, Any] | None) -> None:
        path = self.log_dir / PM_PENDING
        if row is None:
            path.unlink(missing_ok=True)
        else:
            _write(path, json.dumps(row, ensure_ascii=False) + "\n")

    def pm_pause(self, old: dict[str, Any] | None) -> dict[str, Any]:
        """停住游戏。上一个停着的预览让它停着的，沿用那时记下的原状态。"""
        hold = sim_hold.Hold(self.call)
        try:
            sim = hold.pause()
        except (sim_hold.HoldError, bridge_guard.BridgeGuardError):
            self.game = {"paused": None, "note": "没能确认暂停；暂停指令可能已经生效，看一眼游戏停没停"}
            raise
        info = {"scene": list(hold._scene(hold.state)), "frame": sim["frameIndex"],
                "was_running": hold.was_running, "speed": hold.speed}
        if not hold.was_running and old and old.get("scene") == info["scene"] and old.get("frame") == info["frame"]:
            info.update(was_running=old.get("was_running", False), speed=old.get("speed", 1.0))
        return info

    def pm_resume(self, info: dict[str, Any]) -> None:
        """按原状态恢复，语义同 Hold.release：换了城、换了帧、被弹窗按住都不放开。"""
        if self.uncertain:
            self.game = {"paused": True, "note": "有结果未定的请求，游戏保持暂停"}
            # 原本在走的记下来，核对清楚后 pm-cancel 或下一条命令还认得
            if info.get("was_running") and not self.pending():
                self.set_pending({"job": None, "at": now_iso(), **info})
        elif not info.get("was_running"):
            self.game = {"paused": True, "note": "开始前游戏就停着，保持暂停"}
        else:
            hold = sim_hold.Hold(self.call)
            # 暂停是上一步（或上一条命令）自己停的，把当时的场景和帧交回 Hold 让它照常核对
            hold._paused_scene, hold._paused_frame = tuple(info["scene"]), info["frame"]
            hold.speed, hold.since = info["speed"], time.monotonic()
            try:
                self.game = hold.release()
            except (sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
                self.game = {"paused": None, "note": f"交还时没有得到确认，看一眼游戏停没停：{exc}"}

    def pm_discard(self, job_id: str) -> bool:
        """取消停着的预览，以 status 为准确认桥已经收掉；清场没证实的照样算结果未定。"""
        try:
            self.call("POST", bridge_guard.PLACEMAKER_CANCEL_PATH, {}, body={"job": job_id})
        except bridge_guard.BridgeTransportError:
            pass  # 下面读状态定
        for turn in range(PM_CANCEL_POLLS):
            if turn:
                time.sleep(PM_POLL_S)
            job = self.pm_job(job_id)
            if job is None or job["job"] != job_id or not job.get("active"):
                if job and (job.get("stuck") or job["job"] == job_id and _dirty(job.get("result"))):
                    self.uncertain = True
                return True
        self.uncertain = True
        return False

    def pm_clear_pending(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """本命令停着的预览先收掉（预览不改城市）。返回 (它记下的原状态, 市长已点建造时要交的回执)。"""
        old = self.pending()
        if not old:
            return None, None
        job = self.pm_job()
        if taken := self.pm_taken_over(old, job):
            return old, taken
        if job and job.get("active"):
            if job.get("state") not in PM_CANCELLABLE or not _ours(job, old):
                raise Stop("PLACEMAKER_BUSY", {"why": "桥上停着别的 Placemaker 作业", "job": job["job"]})
            if not self.pm_discard(job["job"]):
                raise Stop("CANCEL_UNCONFIRMED", "取消上一个预览没有得到确认；游戏保持暂停，过一会跑 pm-cancel", 3)
            if taken := self.pm_taken_over(old, self.pm_job()):  # 取消到之前市长点了建造
                return old, taken
            if self.uncertain:
                raise Stop("CLEANUP_UNCONFIRMED", "上一个预览收掉了，但桥没证实现场清干净；游戏保持暂停", 3)
        return old, None

    def pm_abort(self, info: dict[str, Any]) -> None:
        """没有东西要停在屏幕上了：收掉预览，按原状态恢复。收不掉就留着记录给 pm-cancel。"""
        try:
            pending = self.pending()
            job = self.pm_job()
            if job and job.get("stuck"):
                self.uncertain = True                        # 可能仍会建成：记录留着，不放开
            elif pending and not self.uncertain:
                ours = bool(job and _ours(job, pending))
                if ours and job.get("active"):
                    if job.get("state") not in PM_CANCELLABLE:  # 市长正在面板里建：留着记录，等它做完再认
                        self.game = {"paused": True, "note": "桥上正在建，游戏保持暂停；做完后跑 pm-cancel"}
                        return
                    self.pm_discard(job["job"])
                    job = self.pm_job()                     # 取消到之前市长可能点了建造
                if ours and _by_player(job):
                    return self.pm_resume(info)             # 记录留给下一条命令记账
                if not self.uncertain:
                    self.set_pending(None)
        except (Stop, bridge_guard.BridgeGuardError, OSError, ValueError):
            self.uncertain = True
        self.pm_resume(info)

    # ------------------------------------------------------------ Placemaker：设计
    def pm_design(self, body: dict[str, Any], info: dict[str, Any]) -> dict[str, Any]:
        """预览一次。先记下停着的预览再发；没回音按 status 认，认不到就算没发生。"""
        row = {"id": body["id"], "job": None, "at": now_iso(), **info}
        try:    # 记下预览前地块附近的同型组，桥忘了这次作业时还认得出市长代建；读不全就不记
            row.update(save_id=self.lock["save_id"], recipe=body["recipe"], polygon=body["polygon"],
                       before=[{"name": group.get("name"), "center": _center(group)}
                               for group in self.pm_groups() if group.get("recipe") == body["recipe"]])
        except Stop:
            pass
        self.set_pending(row)
        self.uncertain = True  # 发出到认清之间被中断也保持暂停
        try:
            status, result = self.pm_post(bridge_guard.PLACEMAKER_PREVIEW_PATH, body, "preview")
        except bridge_guard.BridgeGuardError:
            self.uncertain = False  # 守卫没有放行，请求没有发出
            raise
        if status == 0:
            job = self.pm_job()
            # 只认还占着工具的同一块地：结束了的旧预览不算这次的
            if job and job.get("active") and job.get("id") == body["id"] and job.get("state") in PM_CANCELLABLE:
                status, result = self.pm_wait(job["job"], "preview") or (0, result)
        self.uncertain = _dirty(result)  # 预览不改城市，清场证实了就不算结果未定
        verdict = result.get("verdict")
        # 桥不开工具就拒的（如整地未开放）job 是空的，照样是一份拒绝
        if status != 200 or verdict not in ("pass", "refused") or verdict == "pass" and not result.get("job"):
            code = result.get("code") if status else "PREVIEW_LOST"
            raise Stop(code or "PREVIEW_FAILED", {"status": status, "body": result})
        self.set_pending({**row, "job": result.get("job")})
        return result

    def shoot(self, polygon: list[Any], out: Path) -> dict[str, Any]:
        """镜头对准地块，拍两张：带界面的和不带界面的（*-clean.png）。截不到不影响预览，照实写。"""
        xs, zs = [p[0] for p in polygon], [p[1] for p in polygon]
        # 面板占住画面下半截：镜头拉高，看向地块南边，让地块落在上半截
        zoom = max(80.0, 1.2 * (max(xs) - min(xs)), 3.2 * (max(zs) - min(zs)))
        files: dict[str, str] = {}
        try:
            status, _ = self.call("POST", "/camera/set", {"x": round((min(xs) + max(xs)) / 2, 1),
                                                          "z": round((min(zs) + max(zs)) / 2 - 0.17 * zoom, 1),
                                                          "angleX": 0, "angleY": 70, "zoom": round(zoom)})
            if status != 200:
                return {"ok": False, "why": f"镜头没有对准（HTTP {status}）"}
            time.sleep(CAMERA_SETTLE_S)
            out.parent.mkdir(parents=True, exist_ok=True)
            for key, path, query in (("file", out, ""), ("clean", out.with_name(f"{out.stem}-clean{out.suffix}"), "&clean=true")):
                reply = bridge_guard.guarded_request(
                    "GET", f"/screenshot?width=1600{query}", role=bridge_guard.WRITER_ROLE, lock_token=self.token,
                    lock_path=self.lock_path, transport=self.transport, timeout=30.0, return_http_error=True, binary=True)
                raw = reply.get("raw")
                if reply["status"] != 200 or not isinstance(raw, bytes) or not raw.startswith(b"\x89PNG"):
                    return {"ok": bool(files), **files, "why": f"{path.name} 没有拿到 PNG（HTTP {reply['status']}）"}
                path.write_bytes(raw)
                files[key] = str(path.resolve())
        except (bridge_guard.BridgeGuardError, OSError) as exc:
            return {"ok": bool(files), **files, "why": str(exc)}
        return {"ok": True, **files}

    # ------------------------------------------------------------ Placemaker：账本和结果
    def pm_book(self, ident: str) -> tuple[dict[str, Any], dict[str, Any]]:
        book = self.load_book(ident) or {"id": ident, "saves": {}}
        return book, book["saves"].setdefault(self.lock["save_id"], {"ops": {}})

    def pm_owned(self, rec: dict[str, Any], groups: list[dict[str, Any]]) -> dict[str, Any] | None:
        """本文件那一组。账本记着建成、现场只有名字对不上的同型组时停下回报，不撤也不重建。"""
        found = _same_group(rec, groups)
        if not found and rec.get("state") == "placed" and (other := _look_alike(rec, groups)):
            raise Stop("GROUP_NAME_MISMATCH", {
                "why": f"现场同型组的名字不是账本记的「{rec.get('name')}」：改过名或市长另建的，分不清，什么都没动",
                "groups": [_group_facts(group) for group in other]})
        return found

    def pm_player_built(self, book: dict[str, Any], city: dict[str, Any], result: dict[str, Any],
                        previous: dict[str, Any] | None) -> dict[str, Any]:
        """市长在面板点的建造：照实记账，本命令不再建；他建的组不由 pm-remove 撤。"""
        group = result.get("group")
        groups = self.pm_groups()
        found = next((g for g in groups if group and g.get("group") == group), None)
        counts, detail = _changes(result)
        # 说了建出组却读不到，或既没说没建、也没列出清掉了什么：结果未定
        self.uncertain = _dirty(result) or bool(not found and (result.get("built", False) is None
                                                or result.get("applied") is not False and not result.get("cleared")))
        rec = city.get("placemaker")
        if previous and previous.get("state") == "placed" and _same_group(previous, groups):
            city["placemaker"] = previous       # 本文件原来那组还在，不覆盖
        elif found:
            city["placemaker"] = {"state": "placed", "by": "player", "action": "build", "job": result.get("job"),
                                  "recipe": found.get("recipe"), "at": now_iso(), **_group_facts(found), **detail}
        elif rec:
            rec.update(state="unknown" if self.uncertain else "dropped", at=now_iso(), **detail)
        if not self.uncertain:
            city.pop("left_paused", None)
        self.keep(book)
        return {"ok": False, "code": "BUILT_BY_PLAYER", "group": group, **counts, "detail": detail,
                **({"unknown": 1} if self.uncertain else {}),
                "note": "市长在面板点了建造，本命令没有再建" + ("；要撤请在面板撤" if found else "；现场请核对")}

    def pm_taken_over(self, pending: dict[str, Any] | None, job: dict[str, Any] | None) -> dict[str, Any] | None:
        """停着的预览被市长点了建造：记账、按原状态恢复、停下回报。不是这种情况返回 None。"""
        if not pending or job and job.get("active"):
            return None
        ours = bool(job) and _ours(job, pending)
        if not (result := _by_player(job) if ours else self.pm_left_behind(pending)):
            return None
        book, city = self.pm_book(pending["id"])
        self.check_city(book)
        receipt = self.pm_player_built(book, city, result, city.get("placemaker"))
        if not ours:
            receipt["note"] = ("桥已认不得停着的那次预览，这块地在它之后多出了同型组，按市长代建记账，本命令没有建；"
                               "要撤请在面板撤")
        detail = receipt.pop("detail")
        if not self.uncertain:
            self.set_pending(None)
        self.pm_resume(pending)
        return self.report(f"{pending['id']}.pm", {**receipt, "game": self.game}, detail)

    def pm_reconcile(self, book: dict[str, Any], city: dict[str, Any], live: dict[str, Any]) -> dict[str, Any] | None:
        """发出过 confirm 或 remove 却没结果：这次只读回记账，一个写请求也不发。"""
        rec = city.get("placemaker")
        if not rec or rec.get("state") not in ("sent", "unknown"):
            return None
        job = self.pm_job(rec.get("job"))
        busy = bool(job and job.get("active") and (not rec.get("job") or job["job"] == rec["job"]))
        same = bool(job and not job.get("active") and job["job"] == rec.get("job"))
        build = rec.get("action") != "remove"
        if same and build and (result := _by_player(job)):
            return self.pm_player_built(book, city, result, None)
        counts, detail = _changes(job.get("result")) if same else ({}, {})
        groups = self.pm_groups()
        others: list[dict[str, Any]] = []
        if not build:
            found = _same_group(rec, groups)
            state = "unknown" if busy else "placed" if found else "removed"
        else:
            new = _new_groups(rec, groups)
            found = [group for group in new if group.get("name") == rec.get("name")]
            others = [_group_facts(group) for group in new if group not in found]
            # 不止一组认不出是哪个、或多出的组名字对不上：记成没建会再建一遍
            state = "unknown" if busy or len(found) > 1 or others and not found else "placed" if found else "dropped"
            if state == "placed":
                rec.update(_group_facts(found[0]))
        rec.update(state=state, at=now_iso(), **detail)
        game = {}
        if state != "unknown" and city.pop("left_paused", None) and (live.get("simulation") or {}).get("paused") is True:
            pending = self.pending()
            game = {"game": {"paused": True, "note": "开始前游戏在走；核对现场后跑 pm-cancel 按原状态放开"
                             if pending and pending.get("was_running") else LEFT_PAUSED}}
        self.keep(book)
        return {"ok": False, "code": "RECONCILED", "state": state, "group": rec.get("group"), **game, **counts,
                "detail": detail, **({"others": others} if others else {}),
                **({"unknown": 1} if state == "unknown" else {}),
                "note": "这次只读回上次没有结果的请求，没有发任何写请求；" + (
                    f"还说不清：桥上的作业收掉后再跑一次（停着预览就先 pm-cancel）；{PM_UNKNOWN_EXIT}" if state == "unknown"
                    else "核对清楚了，要继续办就再跑一次")}

    def pm_left_behind(self, pending: dict[str, Any]) -> dict[str, Any] | None:
        """桥认不得停着的那次预览了（读档、换城、被别的作业顶掉）：按地块上预览之后多出的同型组认市长代建。"""
        before = pending.get("before")
        if before is None or pending.get("save_id") != self.lock["save_id"]:
            return None
        # 读档后组号会变，按组名和位置认旧组
        new = [group for group in _new_groups({**pending, "before": []}, self.pm_groups())
               if not any(group.get("name") == old["name"] and _near(old, group) for old in before)]
        return {"code": "BUILT_BY_PLAYER", "group": new[0].get("group"), "applied": True, "built": True} if new else None

    def pm_confirm(self, book: dict[str, Any], city: dict[str, Any], design: dict[str, Any], body: dict[str, Any],
                   digest: str) -> dict[str, Any]:
        """先落盘 sent 再 confirm，发一次。"""
        job_id, previous = design["job"], city.get("placemaker")
        rec = {"state": "sent", "action": "build", "job": job_id, "group": None, "recipe": body["recipe"],
               "preset": body["preset"], "cost": design.get("cost"), "area_hash": digest, "polygon": body["polygon"],
               "name": body["id"],
               "before": [group.get("group") for group in self.pm_groups()], "fingerprint": design.get("fingerprint"),
               "at": now_iso()}
        city.update(placemaker=rec, left_paused=True)
        self.keep(book)
        self.set_pending(None)

        def undo(state: str, reason: Any) -> None:
            city.pop("left_paused", None)
            if previous and previous.get("group"):
                city["placemaker"] = previous
            else:
                rec.update(state=state, reason=reason)
            self.keep(book)

        def lost(why: Any, reply: Any = None,
                 then: str = "不要重发；桥上的作业收掉后再跑 pm-build，本命令只读回核对") -> dict[str, Any]:
            self.uncertain = True
            counts, detail = _changes(reply)
            rec.update(state="unknown", at=now_iso(), **detail)
            self.keep(book)
            return {"ok": False, "code": "RESULT_UNKNOWN", "unknown": 1, "why": why, **counts, "detail": detail,
                    "next": then}

        self.uncertain = True  # 发出到核对清楚之间被中断（含 Ctrl-C）也保持暂停
        try:
            status, info = self.pm_post(bridge_guard.PLACEMAKER_CONFIRM_PATH,
                                        {"job": job_id, "fingerprint": design.get("fingerprint")}, "confirm")
            # 还停在预览上说明不知道 confirm 到没到，不在这里等它超时
            if status == 0 and (job := self.pm_job(job_id)) and job["job"] == job_id and job.get("state") != "previewed":
                status, info = self.pm_wait(job_id, "confirm") or (0, info)
            job = self.pm_job(job_id)
            if status != 200 and job and job["job"] == job_id and job.get("active") and job.get("state") in ("building", "player_building"):
                self.pm_wait(job_id, "confirm")  # 这次没成、作业却在建：可能是市长点的，等它做完再认
                job = self.pm_job(job_id)
            if info.get("code") in PM_STUCK_CODES or job and job.get("stuck"):
                return lost({"status": status, "body": info}, info, PM_STUCK_NEXT)
            if job and job["job"] == job_id and (result := _by_player(job)):
                return self.pm_player_built(book, city, result, previous)
            if status and (info.get("applied") is False or status != 200 and _refused(status, info)):
                self.uncertain = _dirty(info)
                undo("dropped", info)
                job = self.pm_job(job_id)  # 指纹不对一类的拒绝，预览还停着
                if job and job["job"] == job_id and job.get("active") and job.get("state") in PM_CANCELLABLE:
                    self.pm_discard(job_id)
                counts, detail = _changes(info)
                return {"ok": False, "code": "CLEANUP_UNCONFIRMED" if self.uncertain else "BUILD_REFUSED",
                        "status": status, "reason": info, **counts, "detail": detail}
            job = self.pm_job(job_id)
            groups = self.pm_groups()
        except bridge_guard.BridgeTransportError as exc:
            return lost(f"发出后没读到现场：{exc}")
        except bridge_guard.BridgeGuardError:
            self.uncertain = False
            undo("dropped", "守卫没有放行，请求没有发出")
            raise
        except Stop as exc:
            return lost(f"{exc.code}：{exc.reason}")
        busy = bool(job and job["job"] == job_id and job.get("active"))
        if status == 200 and info.get("built") is True:
            found = next((g for g in groups if g.get("group") == info.get("group") and g.get("group") not in rec["before"]),
                         None)
        else:
            new = [] if busy else [g for g in _new_groups(rec, groups) if g.get("name") == rec["name"]]
            found = new[0] if len(new) == 1 else None
        counts, detail = _changes(info)
        if not found and not busy and info.get("cleared") and info.get("built", False) is False:
            # 没建成、清单里的件却没了：现场读得清，不是结果未定
            rec.update(state="dropped", at=now_iso(), **detail)
            self.uncertain = _dirty(info)
            if not self.uncertain:
                city.pop("left_paused", None)
            self.keep(book)
            return {"ok": False, "code": "CLEANUP_UNCONFIRMED" if self.uncertain else "CLEARED_NOT_BUILT",
                    "reason": info.get("code"), **counts, "detail": detail,
                    "note": "没有建成，但清单里的树或小品已经从现场消失，撤不回"}
        if not found:
            return lost({"status": status, "body": info}, info)
        loss, cleanup = info.get("unexpectedLoss") or [], info.get("cleanup")
        lost_count, clean = info.get("unexpectedLossCount", len(loss)), not _dirty(info)
        rec.update(state="placed", at=now_iso(), unexpectedLoss=loss, cleanup=cleanup, **_group_facts(found), **detail)
        self.uncertain = not clean  # 清场没证实就不放开
        if clean:
            city.pop("left_paused", None)
        self.keep(book)
        # 组在现场但桥没回过完整的成功（建到一半出错、对照没做完、回执丢了）照实标出来
        code = ("CLEANUP_UNCONFIRMED" if not clean else "UNEXPECTED_LOSS" if lost_count else
                "BUILD_UNVERIFIED" if status != 200 or info.get("complete") is not True else "BUILT")
        return {"ok": code == "BUILT", "code": code, "group": rec["group"], "members": rec.get("members"),
                "cost": rec.get("cost"), "upkeep": rec.get("upkeep"), **counts, "detail": detail,
                **({"lost": lost_count, "lost_first": loss[:5], "note": "建成后现场少了这些，没有自动撤"} if lost_count else {}),
                **({"reason": info, "note": "组已经建出来，但没有拿到完整的前后对照，请现场看一眼"}
                   if code == "BUILD_UNVERIFIED" else {})}

    # ------------------------------------------------------------ Placemaker：命令
    def pm_styles(self, recipe: str | None = None) -> dict[str, Any]:
        self.pm_open(formal=False)
        body = self.get("/placemaker/recipes", {"recipe": recipe} if recipe else None)
        path = self.log_dir / "pm-styles.json"
        dump_json(body, str(path))
        rows = [row for row in body.get("recipes") or [] if isinstance(row, dict)]
        if recipe:
            return {"ok": True, "code": "STYLES", "recipes": rows, "file": str(path)}
        usable = [{"id": row.get("id"), "name": row.get("name"),
                   "styles": [style.get("id") for style in row.get("styles") or []]}
                  for row in rows if row.get("allowed") is True]
        return {"ok": True, "code": "STYLES", "usable": usable, "blocked": len(rows) - len(usable), "file": str(path)}

    def pm_preview(self, path: Path, shot: Path | None = None) -> dict[str, Any]:
        area, body, digest = self.read_input(load_area, path)
        ident = body["id"]
        self.pm_open(formal=False)
        self.pm_require_stopped()
        old, taken = self.pm_clear_pending()
        if taken:
            return taken
        info = {**self.pm_pause(old), "id": ident}
        held = False
        try:
            result = self.pm_design(body, info)
            summary = {"id": ident, "at": now_iso(), "area_hash": digest, "design": _design(result),
                       **{key: result.get(key) for key in PM_SUMMARY}}
            if shot:
                summary["shot"] = self.shoot(body["polygon"], shot)
            dump_json(summary, str(self.log_dir / f"{ident}.pm.json"))
            held = result["verdict"] == "pass"
        finally:
            if held:
                self.game = {"paused": True, "note": "预览停着，游戏保持暂停；看完截图先 pm-cancel 放开再请示，批了再 pm-build"}
            else:
                self.pm_abort(info)
        doomed = _listed(result.get("willClear"))
        receipt = {"ok": held, "code": "PREVIEWED" if held else "PREVIEW_REFUSED", "job": result.get("job"),
                   "verdict": result["verdict"], "counts": result.get("counts"), "cost": result.get("cost"),
                   "upkeep": result.get("upkeep"), "willClear": result.get("willClearCount", len(doomed)),
                   "willClearComplete": result.get("willClearComplete"), "ghost": result.get("ghost"),
                   **({"willClear_note": "清除清单不完整（虚影没出来或它没给全），willClear 的数不能当作全部"}
                      if result.get("willClearComplete") is False or result.get("ghost") is False else {}),
                   **_existing(result), "permanent": result.get("permanent") or [],
                   "area": result.get("area"),
                   "refusals": result.get("refusals") or [], "file": str(self.log_dir / f"{ident}.pm.json"),
                   **({"shot": summary["shot"]} if shot else {})}
        return receipt

    def pm_build(self, path: Path) -> dict[str, Any]:
        area, body, digest = self.read_input(load_area, path)
        ident = body["id"]
        self._approved(area)
        self.pm_open(formal=True)
        self.pm_require_stopped()
        book, city = self.pm_book(ident)
        state = self.check_city(book)
        if settled := self.pm_reconcile(book, city, state):
            return self.report(f"{ident}.pm", settled, settled.pop("detail", {}))
        rec = city.get("placemaker")
        if rec and rec.get("group") and (found := self.pm_owned(rec, self.pm_groups())):
            rec.update(state="placed", group=found["group"])
            self.keep(book)
            raise Stop("ALREADY_BUILT", f"本文件已经建过，组 {rec['group']} 还在；" + (
                "是市长在面板点的，要撤在面板撤" if rec.get("by") == "player" else "要重做先 pm-remove，另建一块换个 id"))
        shown = self.log_dir / f"{ident}.pm.json"
        if not shown.exists():
            raise Stop("NO_PREVIEW", "没有预览记录：先跑 pm-preview，按它的结果批")
        summary = load_json(str(shown))
        if summary.get("area_hash") != digest:
            raise Stop("DESIGN_CHANGED", "区域文件在上次预览之后改过；重跑 pm-preview")
        if summary.get("verdict") != "pass":
            raise Stop("PREVIEW_NOT_PASS", {"why": "上次预览没过", "refusals": summary.get("refusals")})
        old, taken = self.pm_clear_pending()
        if taken:
            return taken
        info = {**self.pm_pause(old), "id": ident}
        design: dict[str, Any] = {}
        try:
            self.baseline()
            design = self.pm_design(body, info)
            seen, now = summary.get("design") or {}, _design(design)
            changed = [key for key in now if now[key] != seen.get(key)]
            if design["verdict"] != "pass":
                receipt = {"ok": False, "code": "PREVIEW_REFUSED", "refusals": design.get("refusals") or []}
            elif changed:
                receipt = {"ok": False, "code": "DESIGN_CHANGED", "changed": changed, "now": now, "shown": seen,
                           "next": "什么都没建；重跑 pm-preview 看新设计"}
            else:
                receipt = self.pm_confirm(book, city, design, body, digest)
            receipt = {**receipt, **_existing(design)}
            # 件数和清单一致但逐件位置变了：照实写，不加拦
            if all((design.get("fingerprint"), summary.get("fingerprint"))) and design["fingerprint"] != summary["fingerprint"]:
                receipt["layout_changed"] = True
        finally:
            self.pm_abort(info)
        detail = receipt.pop("detail", {})
        return self.report(f"{ident}.pm", {**receipt, "game": self.game}, detail)

    def pm_remove(self, path: Path) -> dict[str, Any]:
        area, body, _ = self.read_input(load_area, path)
        ident = body["id"]
        self._approved(area)
        self.pm_open(formal=True)
        self.pm_require_stopped()
        book, city = self.pm_book(ident)
        state = self.check_city(book)
        if settled := self.pm_reconcile(book, city, state):
            return self.report(f"{ident}.pm", settled, settled.pop("detail", {}))
        rec = city.get("placemaker")
        if not rec or not rec.get("group"):
            raise Stop("NOT_BUILT", "账本里没有本文件在这座城建过的组，什么都没撤")
        if rec.get("by") == "player" and rec.get("state") == "placed":
            raise Stop("BUILT_BY_PLAYER", f"组 {rec['group']} 是市长在面板点的建造，本命令不撤；要撤在面板撤")
        found = self.pm_owned(rec, self.pm_groups())
        if not found:
            rec.update(state="removed", at=now_iso(), reason="现场已经没有")
            self.keep(book)
            return self.report(f"{ident}.pm", {"ok": True, "code": "ALREADY_GONE", "group": rec["group"]}, {})
        old, taken = self.pm_clear_pending()
        if taken:
            return taken
        info = {**self.pm_pause(old), "id": ident}
        try:
            self.baseline()
            previous = rec["state"]
            rec.update(state="sent", action="remove", job=None, group=found["group"], at=now_iso())
            city["left_paused"] = True
            self.keep(book)
            receipt = self.pm_send_remove(book, city, rec, previous)
        finally:
            self.pm_abort(info)
        detail = receipt.pop("detail", {})
        return self.report(f"{ident}.pm", {**receipt, "game": self.game}, detail)

    def pm_send_remove(self, book: dict[str, Any], city: dict[str, Any], rec: dict[str, Any],
                       previous: str) -> dict[str, Any]:
        def settle(state: str) -> None:
            rec.update(state=state, at=now_iso())
            city.pop("left_paused", None)
            self.uncertain = False
            self.keep(book)

        def lost(why: Any) -> dict[str, Any]:
            self.uncertain = True
            rec.update(state="unknown", at=now_iso())
            self.keep(book)
            return {"ok": False, "code": "RESULT_UNKNOWN", "unknown": 1, "why": why,
                    "next": "不要重发；桥上的作业收掉后再跑 pm-remove，本命令只读回核对"}

        body = {"group": rec["group"], "name": rec["name"]}  # 账本里的组名，桥核对一致才撤
        self.uncertain = True
        try:
            status, info = self.pm_post(bridge_guard.PLACEMAKER_REMOVE_PATH, body, "remove")
            if status and (info.get("applied") is False or status != 200 and _refused(status, info)):
                settle(previous)
                self.uncertain = _dirty(info)
                return {"ok": False, "code": "REMOVE_REFUSED", "status": status, "reason": info}
            job = self.pm_job()
            left = any(g.get("group") == rec["group"] and g.get("name") == rec["name"] for g in self.pm_groups())
        except bridge_guard.BridgeTransportError as exc:
            return lost(f"发出后没读到现场：{exc}")
        except bridge_guard.BridgeGuardError:
            settle(previous)  # 守卫没有放行，请求没有发出
            raise
        except Stop as exc:
            return lost(f"{exc.code}：{exc.reason}")
        if left or (job and job.get("active")):
            return lost({"status": status, "body": info})
        settle("removed")
        if _dirty(info):
            self.uncertain = True
            city["left_paused"] = True
            self.keep(book)
            return {"ok": False, "code": "CLEANUP_UNCONFIRMED", "group": rec["group"], "cleanup": info["cleanup"]}
        counts, detail = _changes(info)
        return {"ok": True, "code": "REMOVED", "group": rec["group"], **counts, "detail": detail}

    def pm_cancel(self) -> dict[str, Any]:
        self.pm_open(formal=False)
        self.pm_require_stopped()
        pending = self.pending()
        job = self.pm_job()
        if taken := self.pm_taken_over(pending, job):
            return taken
        held = bool(job and job.get("active"))
        if job and not held and pending and _ours(job, pending) and _dirty(job.get("result")):
            self.uncertain = True   # 上次收尾就没证实干净
        if held:
            if job.get("state") not in PM_CANCELLABLE:
                raise Stop("PLACEMAKER_BUSY", {"why": "桥上正在建、撤或收尾，取消不了，等它完", "job": job["job"]})
            if not self.pm_discard(job["job"]):
                raise Stop("CANCEL_UNCONFIRMED", "取消没有得到确认；游戏保持暂停，过一会再跑 pm-cancel", 3)
            if taken := self.pm_taken_over(pending, self.pm_job()):  # 取消到之前市长点了建造
                return taken
        book = self.load_book(pending["id"]) if pending and pending.get("id") else None
        rec = ((book or {}).get("saves", {}).get(self.lock["save_id"]) or {}).get("placemaker") or {}
        if rec.get("state") in ("sent", "unknown"):
            self.game = {"paused": True, "note": "有结果未定的请求，游戏保持暂停"}
            return {"ok": False, "code": "RESULT_UNKNOWN", "unknown": 1, "had_preview": held,
                    "next": f"先原样再跑一次 pm-{'remove' if rec.get('action') == 'remove' else 'build'} 只读回核对，再 pm-cancel；{PM_UNKNOWN_EXIT}"}
        self.set_pending(None)
        if pending:
            self.pm_resume(pending)       # 没证实干净时它会把记录写回去
        code = "CLEANUP_UNCONFIRMED" if self.uncertain else "CANCELLED" if held or pending else "NOTHING_PENDING"
        return {"ok": not self.uncertain, "code": code, "had_preview": held,
                **({"note": "开始前游戏在走；现场核对清干净后由施工席放开"}
                   if self.uncertain and pending and pending.get("was_running") else {})}

    def pm_status(self, path: Path | None = None, adopt: int | None = None, forget: bool = False) -> dict[str, Any]:
        self.take_lock(formal=False)
        status, body = self.call("GET", "/placemaker/status", {})
        if status != 200 or not isinstance(body, dict):
            raise Stop("BRIDGE_NO_PLACEMAKER", {"status": status, "body": body})
        job = body.get("job") or {}
        receipt = {"ok": True, "code": "STATUS", "bridge": {k: v for k, v in body.items() if k != "job"},
                   "job": {key: job[key] for key in ("job", "id", "active", "state", "stage", "expiresInSeconds")
                           if key in job} or None,
                   "pending": self.pending()}
        stuck = _stuck(body)
        if stuck:
            receipt.update(stillRunning=stuck, next=PM_STUCK_NEXT)
        settle = adopt is not None or forget
        if settle and not path:
            raise Stop("FILE_INVALID", "--adopt、--forget 要带 --area")
        counts, detail = _changes(job.get("result"))
        if detail:
            file = self.log_dir / "pm-status.json"
            dump_json({"at": now_iso(), "job": job.get("job"), **detail}, str(file))
            receipt.update(**counts, changes_file=str(file))
        if path:
            _, area, digest = self.read_input(load_area, path)
            book = self.load_book(area["id"]) or {"saves": {}}
            rec = (book["saves"].get(self.lock["save_id"]) or {}).get("placemaker")
            if rec:
                receipt["ledger"] = {key: rec.get(key) for key in ("state", "action", "group", "job", "recipe", "preset")}
                receipt["ledger"]["file_changed"] = rec.get("area_hash") != digest
                if rec.get("group"):
                    groups = self.pm_groups()
                    receipt["ledger"]["present"] = bool(_same_group(rec, groups))
                    if not receipt["ledger"]["present"] and (other := _look_alike(rec, groups)):
                        receipt["ledger"]["look_alike"] = [_group_facts(group) for group in other]
            unsettled = bool(rec) and rec.get("state") in ("sent", "unknown") and rec.get("action") == "build"
            if settle and (stuck or job.get("active") or not unsettled):
                raise Stop("SETTLE_REFUSED", "只处理账本里结果未定的建造，且桥上作业都收掉之后（停着预览先 pm-cancel，"
                                             "还没停下就等它停下或重新载入存档）。账本没改")
            if unsettled:
                found = _new_groups({**rec, "before": []}, self.pm_groups())  # 建造前就在的也列出来，由市长分辨
                receipt["ledger"]["candidates"] = [
                    {**_group_facts(group), "recipe": group.get("recipe"), "existedBefore": group.get("group") in rec["before"]}
                    for group in found]
                if settle:
                    self.pm_settle(book, rec, found, adopt)
                    receipt.update(code="FORGOTTEN" if forget else "ADOPTED",
                                   next="只改了账本，没动游戏；游戏还停着就跑 pm-cancel 按原状态放开")
                    receipt["ledger"].update(state=rec["state"], group=rec.get("group"))
                else:
                    receipt.setdefault("next", PM_UNKNOWN_EXIT)
        return receipt

    def pm_settle(self, book: dict[str, Any], rec: dict[str, Any], found: list[dict[str, Any]],
                  adopt: int | None) -> None:
        """市长确认过的出路：认领一个候选组，或放弃这次记录。只改账本。"""
        city = book["saves"][self.lock["save_id"]]
        group = next((row for row in found if row.get("group") == adopt), None)
        if adopt is not None and not (group and group.get("name")):
            raise Stop("ADOPT_REFUSED", f"组 {adopt} 不在候选里或没有组名（撤除按组名核对）。账本没改")
        self.check_city(book)
        if group:
            rec.update(state="placed", at=now_iso(), reason="市长确认认领", **_group_facts(group))
        else:
            rec.update(state="dropped", at=now_iso(), reason="市长确认放弃")
        city.pop("left_paused", None)
        self.keep(book)


# ---------------------------------------------------------------- 离线
def _layout_module() -> Any:
    return importlib.import_module("decor_layout")


def offline(args: argparse.Namespace) -> dict[str, Any] | None:
    if args.action == "styles":
        print(json.dumps(_layout_module().styles(), ensure_ascii=False, indent=1))
        return None
    if args.action == "draw":
        doc, _, _ = load_doc(args.file)
        _layout_module().draw(doc, args.out)
        return {"ok": True, "code": "DRAWN", "file": str(args.out)}
    area = load_json(str(args.area))
    made = _layout_module().layout(area, load_json(str(args.obstacles)) if args.obstacles else None)
    doc = {"schema": 1, "id": area.get("id"), "approval": area.get("approval") or "", "style": area.get("style"), "area": area,
           **{key: made.get(key, []) for key in ("props", "surfaces", "notes")}}
    dump_json(doc, str(args.out))
    load_doc(args.out)  # 写出来的文件能不能用，当场就知道
    return {"ok": True, "code": "LAID_OUT", "props": len(doc["props"]), "surfaces": len(doc["surfaces"]),
            "notes": doc["notes"][:5], "file": str(args.out)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="整批放置小品和铺面")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("styles", help="离线：风格、配色和参数")
    layout = sub.add_parser("layout", help="离线：区域 + 风格 → 装饰文件")
    layout.add_argument("--obstacles", type=Path)
    scan = sub.add_parser("scan", help="只读：现场小品、铺面、树")
    for command in (layout, scan):
        command.add_argument("--area", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
    draw = sub.add_parser("draw", help="离线：平面图")
    draw.add_argument("--out", type=Path, required=True)
    files = {name: sub.add_parser(name, help=text) for name, text in (
        ("preview", "原生预演"), ("place", "放置"), ("remove", "撤除本文件放过的"), ("status", "现场核对"))}
    for command in (draw, *files.values()):
        command.add_argument("--file", type=Path, required=True)
    for name, command in (*files.items(), ("scan", scan)):
        command.add_argument("--token", required=name in ("preview", "place", "remove"))
    files["remove"].add_argument("--ops", help="只撤这些 op，逗号分隔")
    pm = {name: sub.add_parser(name, help=text) for name, text in (
        ("pm-styles", "Placemaker：类型和风格"), ("pm-preview", "Placemaker：设计并预览"), ("pm-build", "Placemaker：建造"),
        ("pm-cancel", "Placemaker：丢弃预览"), ("pm-remove", "Placemaker：整组撤除"), ("pm-status", "Placemaker：现场核对"))}
    for name, command in pm.items():
        command.add_argument("--token", required=True)
        if name in ("pm-preview", "pm-build", "pm-remove", "pm-status"):
            command.add_argument("--area", type=Path, required=name != "pm-status")
    pm["pm-styles"].add_argument("--recipe")
    settle = pm["pm-status"].add_mutually_exclusive_group()
    settle.add_argument("--adopt", type=int, help="结果未定时，市长确认后认领这个组号（只改账本）")
    settle.add_argument("--forget", action="store_true", help="结果未定时，市长确认后放弃这次记录（只改账本）")
    pm["pm-preview"].add_argument("--shot", type=Path, help="对准地块截图存到这里")
    args = parser.parse_args(argv)
    decor = Decor(getattr(args, "token", None))
    try:
        if args.action in ("styles", "layout", "draw"):
            receipt = offline(args)
            if receipt is None:
                return 0
        elif args.action == "scan":
            receipt = decor.scan(args.area, args.out)
        elif args.action == "pm-styles":
            receipt = decor.pm_styles(args.recipe)
        elif args.action == "pm-preview":
            receipt = decor.pm_preview(args.area, args.shot)
        elif args.action == "pm-cancel":
            receipt = decor.pm_cancel()
        elif args.action == "pm-status":
            receipt = decor.pm_status(args.area, args.adopt, args.forget)
        elif args.action.startswith("pm-"):
            receipt = getattr(decor, args.action.replace("-", "_"))(args.area)
        elif args.action == "remove":
            receipt = decor.remove(args.file, None if args.ops is None else [op.strip() for op in args.ops.split(",") if op.strip()])
        else:
            receipt = getattr(decor, args.action)(args.file)
        code = 0 if receipt["ok"] else 3 if receipt.get("unknown") else 2
    except Stop as exc:
        receipt, code = {"ok": False, "code": exc.code, "reason": exc.reason}, exc.exit_code
    except (sim_hold.HoldError, bridge_guard.BridgeGuardError) as exc:
        receipt, code = {"ok": False, "code": exc.code, "reason": str(exc)}, 2
    except (OSError, ValueError, ImportError) as exc:
        receipt, code = {"ok": False, "code": "FILE_ERROR", "reason": str(exc)}, 2
    if decor.uncertain:
        code = 3
    if decor.game is not None:
        receipt.setdefault("game", decor.game)
    print(json.dumps(receipt, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
