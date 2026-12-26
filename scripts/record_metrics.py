#!/usr/bin/env python3
"""record_metrics.py — 由完整快照生成一行时序指标，供 forecast_trends / run_audit 前馈使用。

城市有居民后，没有时序样本的体检会停在 NO_DATA。本脚本只写快照里直接读到、或由归一化视图
按体检同口径算出的指标；读不到的写进 skipped 并说明原因，不补值。

另有只看走势的读数写在行的 trend 里（地下水污染量、待收垃圾、道路通行率），没有红线。

时序文件只保留当前 save_id + synthetic + revision 的行：
- 其他存档或旧 revision 的行移到同目录 archive/，不删除；
- 读回更早的存档后，帧号更大的行属于已放弃的进度，同样归档；
- 对表登记后水电等指标改用桥的读数，口径变了；同一 revision 里旧口径的行也归档，不与新行连成趋势；
- 归档时，仍在冷却期内的干预带原游戏日期转记到新行；
- 最近几次走势读数带进新行的 trend_history（每轮 revision 递增，不带走就永远凑不齐三次）。

行里的 line_load 是逐条客运线路的车数和在车人数，另记从哪一帧开始读到这条线、读过几次、最多载过几人。
同样随新行带走，读回更早的存档时从那之前的行接着算。

用法：python scripts/record_metrics.py --input logs/snapshot/raw_latest.json [--intervention tax_fare:住宅税+2%]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import city_facts  # noqa: E402
import source_contract as sc  # noqa: E402
import validate_snapshot_schema  # noqa: E402
from _common import REPO_ROOT, dump_json, identity_of, load_json, validate_identity  # noqa: E402
from forecast_trends import COOLDOWN_DEFAULTS, _cooldown_category, game_month, months_since  # noqa: E402

LIVE = REPO_ROOT / "logs" / "metrics" / "timeseries.jsonl"
DEMO = REPO_ROOT / "logs" / "demo" / "metrics" / "timeseries.jsonl"
# 登记后会改变指标口径的分区。
BASIS_SECTIONS = {"climate", "electricity", "water", "garbage", "education", "housing"}
# 随新行带走的旧走势读数条数；判连升只需两条，多留几条容忍某轮读不到。
TREND_CARRY = 5


def _num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _reserve(capacity: Any, demand: Any) -> float | None:
    return round((capacity - demand) / demand * 100, 1) if _num(capacity) and _num(demand) and demand > 0 else None


def metrics_of(snapshot: dict[str, Any]) -> tuple[dict[str, float], dict[str, str]]:
    """返回 (指标, 未登记的指标及原因)。"""
    view = sc.normalize_snapshot(snapshot)
    el, util = view["electricity"], view["utilities"]
    found: dict[str, Any] = {"cash": view["finance"]["money"]}
    skipped: dict[str, str] = {}

    demand = el.get("winter_peak_demand_mw") or el.get("consumption_mw")
    imported, exported = el.get("import_mw"), el.get("export_mw")
    water = util.get("water") or {}
    if sc.is_undeveloped(snapshot):
        # 水电余量只反映设施自身用电用水；配齐前按首期生命线处理。
        skipped.update(dict.fromkeys(("power_reserve_pct", "water_reserve_pct"), "还没有居民和分区"))
    else:
        if (_num(imported) and _num(exported) and imported > exported
                and el.get("fulfilled_consumption_mw") == el.get("consumption_mw")):
            # 与体检同口径：足额净购电时本地余量不代表缺电；外联能否撑过冬季由体检另判。
            skipped["power_reserve_pct"] = "正在足额外购电，本地余量不能代表供电能力"
        else:
            found["power_reserve_pct"] = _reserve(el.get("capacity_mw"), demand)
        if water.get("served_by_outside"):
            skipped["water_reserve_pct"] = "正在由外部管道足额供水，本地余量不能代表供水能力"
        else:
            found["water_reserve_pct"] = _reserve(water.get("capacity"), water.get("consumption"))
    for name, key in (("power_reserve_pct", "electricity"), ("water_reserve_pct", "water")):
        # 能力读不准时面板合计只是上限（体检可能还留着它判缺口），按它算出的余量偏高，不能进时序。
        if key in (view.get("capacity_untrusted") or {}):
            found.pop(name, None)
            skipped[name] = view["capacity_untrusted"][key]
    garbage, room = util.get("garbage") or {}, (view.get("garbage_backlog") or {}).get("landfill_room_months")
    if _num(garbage.get("capacity")) and garbage["capacity"] > 0:
        found["garbage_load_pct"] = round(garbage["consumption"] / garbage["capacity"] * 100, 1)
    elif _num(room):
        skipped["garbage_load_pct"] = (f"填埋余量还够 {room:.0f} 个月，不按处理能力算负载" if room >= 3
                                       else "还没有垃圾处理设施，由体检按积压判断")
    school = (view.get("education") or {}).get("elementary") or {}
    wanted = school["eligible"] if _num(school.get("eligible")) else school.get("students")
    if _num(wanted) and _num(school.get("capacity")) and school["capacity"] > 0:
        found["elementary_saturation_pct"] = round(wanted / school["capacity"] * 100, 1)
    found["high_rent_pct"] = view["micro"].get("high_rent_pct")

    for name in ("power_reserve_pct", "water_reserve_pct", "garbage_load_pct", "elementary_saturation_pct",
                 "high_rent_pct"):
        if found.get(name) is None and name not in skipped:
            skipped[name] = "快照没有可用读数，或当前没有对象可算"
    return {name: value for name, value in found.items() if _num(value)}, skipped


def _groundwater(snapshot: dict[str, Any]) -> dict[str, float]:
    """受污染地下水总量，以及其中与地下水泵处在同一连通含水体的量（四邻连通）。"""
    grids = snapshot.get("gridmaps") or {}
    water, dirty = grids.get("groundWater") or {}, grids.get("groundWaterPollution") or {}
    size, origin, cell = water.get("textureSize"), water.get("worldMin"), water.get("cellSize")
    have, bad = water.get("values"), dirty.get("values")
    if not (_num(size) and _num(origin) and _num(cell) and cell > 0 and isinstance(have, list)
            and isinstance(bad, list) and len(have) == len(bad) == size * size):
        return {}
    found = {"groundwater_polluted": round(sum(bad), 1)}

    pumps = (city_facts.sections(snapshot).get("water") or {}).get("pumps") or {}
    items = pumps.get("items") or {}
    if isinstance(items.get("items"), list) and not items.get("truncated"):
        places = [p.get("position") for p in items["items"] if p.get("source") in ("ground", "both")]
    else:
        rows = (snapshot.get("buildings") or {}).get("buildings")
        if not isinstance(rows, list):
            return found
        places = [b.get("position") for b in rows if "GroundwaterPumpingStation" in str(b.get("prefab"))]

    def around(i: int) -> list[int]:
        row, col = divmod(i, size)
        return [r * size + c for r, c in ((row - 1, col), (row + 1, col), (row, col - 1), (row, col + 1))
                if 0 <= r < size and 0 <= c < size]

    stack = []
    for at in places:
        if not isinstance(at, dict) or not (_num(at.get("x")) and _num(at.get("z"))):
            continue
        col, row = int((at["x"] - origin) // cell), int((at["z"] - origin) // cell)
        if 0 <= row < size and 0 <= col < size:
            here = row * size + col
            stack += [here] if have[here] > 0 else around(here)
    reached: set[int] = set()
    while stack:
        i = stack.pop()
        if i not in reached and have[i] > 0:
            reached.add(i)
            stack += around(i)
    found["groundwater_polluted_at_pumps"] = round(sum(bad[i] for i in reached), 1)
    return found


def _history(snapshot: dict[str, Any]) -> dict[str, Any]:
    """只留底供前后对比的读数：没有红线，走势预测也不读它们。"""
    facts = city_facts.sections(snapshot)
    population, leisure, transit = (facts.get(k) or {} for k in ("population", "leisure", "transit"))
    found: dict[str, Any] = {name: population.get(key) for name, key in (
        ("homeless", "homeless"), ("moved_away", "movedAway"), ("children", "children"), ("seniors", "seniors"))}
    found["moved_away_no_property"] = (population.get("movedAwayByReason") or {}).get("NoSuitableProperty")
    found["tourists"], found["attractiveness"] = leisure.get("touristCount"), leisure.get("attractiveness")
    for row in transit.get("passengersByMode") or []:
        counts = [row.get("citizensPerMonth"), row.get("touristsPerMonth")]
        if all(map(_num, counts)):
            found[f"passengers_{str(row.get('mode')).lower()}"] = sum(counts)
    for row in transit.get("cargoByMode") or []:
        found[f"cargo_kg_{str(row.get('mode')).lower()}"] = row.get("amountPerMonth")
    waiting = [stop.get("waitingPassengers") for line in (snapshot.get("transit_lines") or {}).get("lines") or []
               for stop in line.get("stopList") or []]
    found["longest_stop_queue"] = max(filter(_num, waiting), default=None)
    levels: dict[str, list[int]] = {}
    for row in (snapshot.get("buildings") or {}).get("buildings") or []:
        level = re.search(r"_L(\d)(?:_|$)", str(row.get("prefab")))
        if level and row.get("kind"):
            levels.setdefault(row["kind"], []).append(int(level.group(1)))
    found.update({f"building_level_{kind}": round(sum(v) / len(v), 2) for kind, v in levels.items()})
    value = (snapshot.get("gridmaps") or {}).get("landValue") or {}
    size, origin, cell, values = (value.get(k) for k in ("textureSize", "worldMin", "cellSize", "values"))
    if _num(size) and _num(origin) and _num(cell) and cell > 0 and isinstance(values, list) and len(values) == size * size:
        # 住宅脚下的地价中位数。
        under = sorted(values[row * size + col] for b in (snapshot.get("buildings") or {}).get("buildings") or []
                       if b.get("kind") == "residential" and isinstance(at := b.get("position"), dict)
                       and 0 <= (col := int((at["x"] - origin) // cell)) < size
                       and 0 <= (row := int((at["z"] - origin) // cell)) < size)
        if under:
            found["land_value_residential_median"] = under[len(under) // 2]
    return found


def trend_of(snapshot: dict[str, Any]) -> dict[str, float]:
    """没有红线、只看走势的读数；读不到就不写。"""
    found: dict[str, Any] = _groundwater(snapshot)
    waiting = ((city_facts.sections(snapshot).get("garbage") or {}).get("uncollected") or {}).get("total")
    found["garbage_uncollected_kg"] = waiting
    traffic = snapshot.get("traffic") or {}
    if traffic.get("cityRoadsAveraged"):  # 没有可平均的道路时读数恒为 0
        found["traffic_flow_pct"] = traffic.get("cityTrafficFlowPercent")
    found.update(_history(snapshot))
    return {name: value for name, value in found.items() if _num(value)}


def basis_of(snapshot: Any) -> str:
    """指标口径：哪些分区已经对过表、改用桥的读数。口径不同的行不能连成趋势。"""
    return "+".join(sorted(BASIS_SECTIONS & city_facts.confirmed_sections(snapshot)))


def _line_load(snapshot: dict[str, Any], before: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """逐线读数，接着 before 那一行累计。读档后实体编号会变，所以按类型、编号和名字认线；停开的不记。"""
    frame = ((snapshot.get("state") or {}).get("simulation") or {}).get("frameIndex")
    block = snapshot.get("transit_lines")
    lines = block.get("lines") if isinstance(block, dict) else None
    old, found = (before or {}).get("line_load") or {}, {}
    for line in lines or [] if _num(frame) else []:
        on_board, vehicles = line.get("passengersOnBoard"), line.get("vehicles")
        if line.get("isCargo") or line.get("active") is False or not (_num(on_board) and _num(vehicles)):
            continue
        key = line_key(line)
        past = old.get(key) or {"since": frame, "readings": 0, "max_on_board": 0, "max_vehicles": 0}
        again = bool(past["readings"]) and before["frame"] == frame  # 同一帧重复登记不多算一次
        found[key] = {"vehicles": vehicles, "on_board": on_board, "since": past["since"],
                      "readings": past["readings"] + (not again),
                      "max_on_board": max(past["max_on_board"], on_board),
                      "max_vehicles": max(past["max_vehicles"], vehicles)}
    return found


def line_key(line: dict[str, Any]) -> str:
    return f"{line.get('type')} {line.get('number')} {line.get('name')}"


def _last_load(rows: list[dict[str, Any]], owner: dict[str, Any], frame: Any) -> dict[str, Any] | None:
    """同一存档里帧号不晚于 frame、最近一行带逐线读数的。"""
    mine = [row for row in rows if row.get("line_load") and _num(row.get("frame")) and _num(frame) and row["frame"] <= frame
            and all(identity_of(row)[key] == owner[key] for key in ("save_id", "synthetic"))]
    return max(mine, key=lambda row: row["frame"], default=None)


def line_load_now(snapshot: dict[str, Any], path: str | Path, *, save_id: Any, synthetic: Any) -> dict[str, dict[str, Any]]:
    """时序里的逐线累计加上这份快照的读数，供体检用，不写文件。时序坏了由走势预测那一步报，这里只当没有历史。"""
    try:
        rows = _read_rows(Path(path))
    except ValueError:
        rows = []
    frame = ((snapshot.get("state") or {}).get("simulation") or {}).get("frameIndex")
    return _line_load(snapshot, _last_load(rows, {"save_id": save_id, "synthetic": synthetic}, frame))


def _read_rows(path: Path) -> list[dict[str, Any]]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines() if path.is_file() else (), start=1):
        if line.strip():
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path.name} 第 {number} 行不是对象，先人工核对")
            rows.append(row)
    return rows


def _still_cooling(event: dict[str, Any], now: str, frame: Any) -> bool:
    kind = _cooldown_category(event.get("type") or event.get("category") or event.get("kind") or event.get("event") or "")
    months = event.get("cooldown_months")
    months = months if _num(months) else COOLDOWN_DEFAULTS.get(kind, 2)
    passed = months_since(event, now, frame)
    return passed is None or passed < months


def _write_lines(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def record(snapshot: dict[str, Any], path: Path | None = None, interventions: list[dict[str, Any]] | None = None,
           ) -> dict[str, Any]:
    check = validate_snapshot_schema.validate(snapshot, scope="full")
    if not check["ok"]:
        raise ValueError(f"快照不完整或校验未通过，不登记：{'; '.join(str(e) for e in check['errors'][:3])}")
    identity = identity_of(snapshot)
    missing = validate_identity(identity, require_revision=True)
    if missing:
        raise ValueError(f"快照身份不完整：{'、'.join(missing)}")
    simulation = snapshot["state"]["simulation"]
    now, frame = game_month(simulation.get("gameDateTime")), simulation["frameIndex"]
    if now is None:
        raise ValueError(f"读不到游戏日期：{simulation.get('gameDateTime')!r}")
    target = Path(path or (DEMO if identity["synthetic"] else LIVE))

    basis = basis_of(snapshot)
    kept: list[dict[str, Any]] = []
    archived: dict[Path, list[dict[str, Any]]] = {}
    carried: list[dict[str, Any]] = []
    history: dict[float, dict[str, Any]] = {}  # 帧号 -> 旧行里的走势读数
    rows = _read_rows(target)
    for row in rows:
        owner = identity_of(row)
        same_save = all(owner[k] == identity[k] for k in ("save_id", "synthetic"))
        if same_save:
            own = {"t": row.get("t"), "frame": row.get("frame"), **(row.get("trend") or {})}
            for item in [*(row.get("trend_history") or []), own]:
                # 读回更早的存档后，帧号更大的读数属于已放弃的进度；没有帧号的判不了，不带。
                if (isinstance(item, dict) and _num(item.get("frame")) and item["frame"] <= frame
                        and set(item) - {"t", "frame"}):
                    history[item["frame"]] = item
        same_revision = same_save and owner["revision"] == identity["revision"]
        abandoned = same_save and _num(row.get("frame")) and row["frame"] > frame
        # 手工补的行没有口径标记，视为可比。
        rebased = same_revision and row.get("basis") not in (None, basis)
        if same_revision and not abandoned and not rebased:
            if owner["run_id"] == identity["run_id"]:
                raise ValueError(f"run_id={identity['run_id']} 已经登记过，不重复追加")
            kept.append(row)
            continue
        suffix = "-abandoned" if abandoned else "-old-basis" if rebased else ""
        label = re.sub(r"[^\w.-]+", "_", f"{owner['save_id']}-r{owner['revision']}{suffix}")
        archived.setdefault(target.parent / "archive" / f"{target.stem}-{label}.jsonl", []).append(row)
        if same_save:
            events = [{"t": row.get("t"), "frame": row.get("frame"), **e}
                      for e in row.get("interventions") or [] if isinstance(e, dict)]
            # 读回更早的存档后，只有在它之前实施的干预仍然成立。
            carried += [e for e in events if e not in carried and _still_cooling(e, now, frame)
                        and not (abandoned and _num(e["frame"]) and e["frame"] > frame)]

    metrics, skipped = metrics_of(snapshot)
    row = {"t": now, **{k: identity[k] for k in ("save_id", "run_id", "synthetic", "revision")}, "frame": frame,
           "basis": basis, "metrics": metrics}
    trend = trend_of(snapshot)
    if trend:
        row["trend"] = trend  # 与 metrics 分开：run_audit 按 metrics 判断“有指标却没登记”
    if history:
        row["trend_history"] = [history[k] for k in sorted(history)][-TREND_CARRY:]
    if load := _line_load(snapshot, _last_load(rows, identity, frame)):
        row["line_load"] = load
    events = carried + [{"t": now, "frame": frame, **e} for e in interventions or []]
    if events:
        row["interventions"] = events
    # 先落归档再改正文；中断时至多重复归档，不会丢行。
    for file, rows in archived.items():
        _write_lines(file, _read_rows(file) + rows)
    _write_lines(target, kept + [row])
    return {"ok": True, "file": str(target), "row": row, "skipped": skipped, "samples": len(kept) + 1,
            "archived": {str(f): len(r) for f, r in archived.items()}, "carried_interventions": len(carried)}


def _intervention(text: str) -> dict[str, str]:
    kind, _, name = text.partition(":")
    if kind not in COOLDOWN_DEFAULTS or not name.strip():
        raise argparse.ArgumentTypeError(f"格式为 类型:名称，类型只能是 {'、'.join(COOLDOWN_DEFAULTS)}")
    return {"type": kind, "name": name.strip()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="由完整快照登记一行时序指标")
    ap.add_argument("--input", "-i", required=True, help="capture_snapshot.py 产出的完整快照")
    ap.add_argument("--timeseries", help="时序文件；默认真机 logs/metrics/，demo 为 logs/demo/metrics/")
    ap.add_argument("--intervention", action="append", type=_intervention, default=[],
                    help="本轮刚实施的干预，格式 类型:名称，可重复")
    args = ap.parse_args(argv)
    try:
        result = record(load_json(args.input), Path(args.timeseries) if args.timeseries else None, args.intervention)
    except ValueError as exc:
        dump_json({"ok": False, "error": str(exc)})
        return 1
    dump_json(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
