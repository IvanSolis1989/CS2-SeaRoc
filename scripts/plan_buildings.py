"""现有设施加建件（building_upgrades[]）：字段、离线核对和展开步骤。

city_plan.py 用它校验和展开；现场认主体、发送和回读在 plan_executor.py。
加建件能装在哪种主体上查 building_upgrades.json（从游戏文件离线枚举），现场能不能装以桥的 /buildings/upgrades 为准。
只有加装。拆加建件、停用和设施开关还没有方案字段。加装本身未实机验证。
"""
from __future__ import annotations

import functools
import json
import math
from pathlib import Path
from typing import Any

from _common import dist

CATALOG = Path(__file__).with_name("building_upgrades.json")
HOST_MATCH_M = 16.0    # 按“预制件名+坐标”认主体，同 plan_executor.BUILDING_NEAR_M
PLACED_MATCH_M = 4.0   # 另外占地的加建件，落点和方案偏移的容差


@functools.cache
def catalog() -> dict[str, dict[str, Any]]:
    rows = json.loads(CATALOG.read_text(encoding="utf-8"))["upgrades"]
    return {name.casefold(): {**row, "name": name} for name, row in rows.items()}


# ------------------------------------------------------------------ 字段

def _text(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _xz_pair(v: Any) -> bool:
    return isinstance(v, list) and len(v) == 2 and all(map(_num, v))


def _host(v: Any) -> bool:
    return isinstance(v, dict) and set(v) == {"prefab", "at"} and _text(v["prefab"]) and _xz_pair(v["at"])


REQUIRED = {"building_upgrades": {"host": _host, "upgrade": _text}}
OPTIONAL = {"building_upgrades": {"offset": _xz_pair, "rotation": _num}}


def same_place(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return a["prefab"].casefold() == b["prefab"].casefold() and dist(tuple(a["at"]), tuple(b["at"])) <= HOST_MATCH_M


def same_upgrade(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """两条装的是不是同一件：主体、加建件名，写了 offset 的连位置。"""
    return (a["upgrade"].casefold() == b["upgrade"].casefold() and same_place(a["host"], b["host"])
            and (a.get("offset") is None) == (b.get("offset") is None)
            and (a.get("offset") is None or dist(tuple(a["offset"]), tuple(b["offset"])) <= PLACED_MATCH_M))


def check_fields(plan: dict[str, Any], bad: Any) -> None:
    """格式通过以后的字段组合。写成拆除的条目不能当成加装去做。"""
    items = plan.get("building_upgrades", [])
    for i, item in enumerate(items):
        if item.get("action") not in (None, "add"):
            bad("BAD_FIELD", f"{item['id']}.action 是 {item['action']!r}：building_upgrades 只管加装，拆加建件还没有方案字段", item["id"])
        if twin := next((other["id"] for other in items[:i] if same_upgrade(other, item)), None):
            bad("UPGRADE_DUPLICATE", f"{item['id']} 和 {twin} 给同一座主体装同一件 {item['upgrade']}", item["id"])


# ------------------------------------------------------------------ 离线核对

def world(at: Any, facing: float, offset: Any) -> tuple[float, float]:
    """主体本地偏移（x 右、z 正面方向）→ 世界坐标。facing 同方案的朝向：0 朝北，90 朝东。"""
    turn, (x, z) = math.radians(facing), offset
    return at[0] + x * math.cos(turn) + z * math.sin(turn), at[1] - x * math.sin(turn) + z * math.cos(turn)


def check(plan: dict[str, Any], snapshot: dict[str, Any], sites: dict[str, Any], judge: Any, warn: Any) -> None:
    """离线看得出写错的才报错：装到了别的主体上、桥装不了、位置写法不对。认不得名字、找不到主体只提醒，占地和解锁由现场预演判。

    judge(分期) 给出报错函数，更早分期降成警告。
    """
    items = plan.get("building_upgrades") or []
    block = snapshot.get("buildings")
    listed = block.get("buildings") if items and isinstance(block, dict) else None
    standing = [{"prefab": str(b.get("prefab")), "at": [b["position"]["x"], b["position"]["z"]]}
                for b in listed or [] if isinstance(b.get("position"), dict)]
    for item in items:
        item_id, no, host = item["id"], item["phase"], item["host"]
        bad, row = judge(no), catalog().get(item["upgrade"].casefold())
        if row is None:
            warn("UPGRADE_UNKNOWN", f"{item_id}：加建件目录里没有 {item['upgrade']}，核对预制件名；现场以桥的可装清单为准", [item_id], no)
        elif host["prefab"].casefold() not in {h.casefold() for h in row["hosts"]}:
            bad("UPGRADE_HOST_MISMATCH", f"{item_id}：{row['name']} 装不到 {host['prefab']} 上，只能装在 "
                f"{'、'.join(row['hosts']) or '（目录没有登记主体）'}", [item_id], no)
        elif row["kind"] == "net":
            bad("UPGRADE_UNSUPPORTED", f"{item_id}：{row['name']} 是网络类加建件（栈桥、油管），桥装不了", [item_id], no)
        elif row["kind"] == "extension" and (item.get("offset") is not None or item.get("rotation") is not None):
            bad("BAD_FIELD", f"{item_id}：{row['name']} 位置固定，不写 offset 和 rotation", [item_id], no)
        elif row["kind"] == "lot" and item.get("offset") is None:
            bad("BAD_FIELD", f"{item_id}：{row['name']} 要另外占地，须写 offset（主体本地坐标 [右, 前]，米）", [item_id], no)
        planned = [{"prefab": str(f.get("prefab")), "at": list(sites[f["id"]].at)} for f in plan.get("facilities", [])
                   if f["phase"] <= no and f["id"] in sites]
        if listed is not None and not any(same_place(host, b) for b in (*standing, *planned)):
            warn("BUILDING_NOT_FOUND", f"{item_id}：快照里 {host['at']} 附近 {HOST_MATCH_M:.0f} m 内没有 {host['prefab']}，"
                 "方案里同期或更早也没有放它；施工时现场也没有就跳过这一所", [item_id], no)


# ------------------------------------------------------------------ 展开

def upgrade_step(item: dict[str, Any]) -> dict[str, Any]:
    host = {"prefab": item["host"]["prefab"], "at": [round(float(v), 2) for v in item["host"]["at"]]}
    placing = {key: item[key] for key in ("offset", "rotation") if item.get(key) is not None}
    return {"op_id": item["id"], "source": item["id"], "route": "/build/building-upgrade", "params": {"upgrade": item["upgrade"]},
            "expect": {"kind": "building_upgrade", "host": host, "upgrade": item["upgrade"], **placing},
            "resolve": {"kind": "building_host"}}
