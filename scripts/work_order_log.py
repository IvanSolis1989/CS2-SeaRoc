#!/usr/bin/env python3
"""Record one work-order result in the state file and the city ledger.

The JSON completion is written first. If publication stops there, rerun the
same command with the same result to complete the Markdown ledger.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Iterator

from _common import REPO_ROOT, dump_json, now_iso, pick_profile, raw_identity_values
from work_order_lock import is_locked


IDENTITY = ("save_id", "run_id", "synthetic", "revision")
RESULT_TEXT = ("status", "location", "action", "basis", "kpi", "risk")
RESULT_FIELDS = {*RESULT_TEXT, "residential_added"}
HEADER = "| 时间 | 城市/模式 | 存档/运行 ID | 片区坐标（格/米） | 道路层级/动作 | 执行依据 | KPI 前后 | 隐患/审批 | 住宅新增 |"
DIVIDER = "|---|---|---|---|---|---|---|---|---|"
ORDER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
MARKER = "<!-- work-order-log:"
HOUSING_MARKER = re.compile(r"residential_added|新增住宅\s*[=：:]", re.IGNORECASE)
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


class Refusal(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"JSON 字段重复：{key}")
        fields[key] = value
    return fields


def _nonfinite(value: str) -> None:
    raise ValueError(f"JSON 含非有限数：{value}")


def _document(raw: bytes, path: Path) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique, parse_constant=_nonfinite)
    except ValueError as exc:
        raise Refusal("INVALID_JSON", f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise Refusal("INVALID_JSON", f"{path}: 应为 JSON 对象")
    return data


def _safe_path(folder: Path, *parts: str) -> Path:
    path = folder.joinpath(*parts)
    if path.resolve() != path:
        raise Refusal("LOG_PATH_ALIAS", f"台账路径指向链接：{path}")
    return path


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _line(value: Any, field: str) -> str:
    if (not isinstance(value, str) or not value.strip() or CONTROL.search(value)
            or MARKER in value or HOUSING_MARKER.search(value)):
        raise Refusal("INVALID_FIELD", f"{field} 必须是非空单行，且仅可在住宅户数字段写住宅标记")
    return value.strip()


def _result(data: dict[str, Any]) -> dict[str, Any]:
    if unexpected := data.keys() - RESULT_FIELDS:
        raise Refusal("INVALID_RESULT", f"施工结果含未知字段：{', '.join(sorted(unexpected))}")
    homes = data.get("residential_added")
    if type(homes) is not int or homes < 0:
        raise Refusal("INVALID_RESIDENTIAL_ADDED", "residential_added 必须是非负整数户数")
    return {**{key: _line(data.get(key), key) for key in RESULT_TEXT}, "residential_added": homes}


def _identity(order: dict[str, Any]) -> dict[str, Any]:
    identity: dict[str, Any] = {}
    for key in IDENTITY:
        values = [value for _, value in raw_identity_values(order, key) if value is not None]
        if not values:
            continue
        expected_type = {"synthetic": bool, "revision": int}.get(key, str)
        if any(type(value) is not expected_type for value in values):
            raise Refusal("IDENTITY_REQUIRED", f"工单须提供有效 {key}")
        if any(value != values[0] for value in values):
            raise Refusal("IDENTITY_MISMATCH", f"同一工单内部的 {key} 不一致")
        identity[key] = _line(values[0], key) if expected_type is str else values[0]
    if "revision" in identity and identity["revision"] < 1:
        raise Refusal("INVALID_REVISION", "revision 必须是正整数")
    return identity


def _check_state_identity(state: dict[str, Any], identity: dict[str, Any]) -> None:
    # Top-level save and synthetic, when bound, describe the ledger rather
    # than replacing an order's own run_id and revision.
    for key in ("save_id", "synthetic"):
        if any(value is not None and (type(value) is not type(identity[key]) or value != identity[key])
               for _, value in raw_identity_values(state, key)):
            raise Refusal("IDENTITY_MISMATCH", f"台账的 {key} 与工单不一致")


def _select_order(folder: Path, wo_id: str, order: dict[str, Any], explicit: dict[str, Any],
                  history: list[dict[str, Any]], lines: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    def agrees(candidate: dict[str, Any]) -> bool:
        return all(candidate.get(key, value) == value for key, value in explicit.items())

    # Recover the specific already-staged result even if the same phase was
    # recompiled at a different revision before the writer could return.
    pending = [entry for entry in history if agrees(entry) and not any(
        _marker(wo_id, entry) in line for line in lines)]
    if len(pending) > 1:
        raise Refusal("RECOVERY_AMBIGUOUS", "多条待补写记录，请指定 --save-id、--run-id 和 --revision")
    if pending:
        return _identity(pending[0]), pending[0]

    path = _safe_path(folder, "work-orders", f"{wo_id}.json")
    compiled_raw = _read(path)
    compiled = _document(compiled_raw, path) if compiled_raw is not None else None
    if compiled is not None and compiled.get("wo_id") != wo_id:
        raise Refusal("IDENTITY_MISMATCH", "工单文件内的工单号不同")
    if order.get("wo_id", wo_id) != wo_id:
        raise Refusal("IDENTITY_MISMATCH", "现有台账内的工单号不同")
    sources = ([compiled] if compiled is not None else []) + list(reversed(history)) + [order]
    available = [(candidate, _identity(candidate)) for candidate in sources]
    for source, identity in available:
        if len(identity) == len(IDENTITY) and agrees(identity):
            return identity, source
    # A new, unregistered loose order can be logged with an explicit identity.
    # With a complete existing identity, require a matching authoritative record.
    if any(len(identity) == len(IDENTITY) for _, identity in available):
        raise Refusal("IDENTITY_MISMATCH", "显式存档、运行或版本与已有工单记录不一致")
    if len(explicit) != len(IDENTITY):
        raise Refusal("IDENTITY_REQUIRED", "工单缺少身份，需要 --save-id、--run-id 和 --revision")
    for _, identity in available:
        if not agrees(identity):
            raise Refusal("IDENTITY_MISMATCH", "显式身份与已有工单字段不一致")
    return explicit, order


def _city_mode(folder: Path, request: argparse.Namespace, identity: dict[str, Any],
               order: dict[str, Any], prior: dict[str, Any] | None) -> tuple[str, str]:
    if prior is not None:
        city, mode = prior.get("city"), prior.get("mode")
    else:
        profile_path = _safe_path(folder, "save-profile.json")
        profile_raw = _read(profile_path)
        profile = _document(profile_raw, profile_path) if profile_raw is not None else {}
        if "profiles" not in profile and "economy_mode" in profile:
            profile = {"profiles": {identity["save_id"]: profile}}
        if not isinstance(profile.get("profiles", {}), dict):
            raise Refusal("INVALID_PROFILE", "save-profile.json 的 profiles 应为对象")
        _, entry = pick_profile(profile, save_id=identity["save_id"], synthetic=identity["synthetic"])
        if not identity["synthetic"] and (entry is None or entry.get("economy_mode") not in ("finite", "unlimited")):
            raise Refusal("PROFILE_REQUIRED", "正式台账需要同一存档已锁定的模式画像")
        city = (entry or {}).get("city") or request.city or order.get("city") or order.get("city_name")
        mode = (entry or {}).get("economy_mode") or request.mode
        observed = order.get("city") or order.get("city_name")
        if observed is not None and observed != city:
            raise Refusal("CITY_MISMATCH", "工单城市与台账城市不一致")
    if ((request.city is not None and request.city != city)
            or (request.mode is not None and request.mode != mode)):
        raise Refusal("PROFILE_MISMATCH", "显式指定的城市或模式与已有记录不一致")
    if mode not in ("finite", "unlimited"):
        raise Refusal("MODE_REQUIRED", "模式须为 finite 或 unlimited")
    return _line(city, "city"), mode


def _marker(wo_id: str, identity: dict[str, Any]) -> str:
    save = identity["save_id"].encode("utf-8").hex()
    run = identity["run_id"].encode("utf-8").hex()
    return f"{MARKER}{wo_id}:{save}:{run}:{identity['revision']}:{int(identity['synthetic'])} -->"


def _cell(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "&#124;")


def _row(wo_id: str, identity: dict[str, Any], entry: dict[str, Any]) -> str:
    sid, run, syn, rev = (identity[key] for key in IDENTITY)
    cells = (entry["recorded_at"], f"{entry['city']}/{entry['mode']}",
             f"{sid} / {run} / r{rev} (synthetic={str(syn).lower()})", entry["location"],
             f"{entry['status']}：{entry['action']}", f"工单 {wo_id}；{entry['basis']}", entry["kpi"], entry["risk"])
    return ("| " + " | ".join(map(_cell, cells))
            + f" | residential_added={entry['residential_added']} 户 {_marker(wo_id, identity)} |")


def _legacy_status(lines: list[str], wo_id: str, identity: dict[str, Any]) -> str | None:
    expected = _cell(f"{identity['save_id']} / {identity['run_id']} / r{identity['revision']} "
                     f"(synthetic={str(identity['synthetic']).lower()})")
    assigned = re.compile(rf"(?:^|[；;])\s*工单\s+{re.escape(wo_id)}\s*(?:[；;]|$)")
    heading = re.compile(rf"^#{{1,6}}\s+(?:.*?·\s*)?{re.escape(wo_id)}(?=\s*(?:[：:（(]|$))")
    version = re.compile(rf"^\s*-\s*r{identity['revision']}(?=\s|[（(:：，；]|$)")
    in_order_section = False
    for line in lines:
        if line.startswith("#"):
            in_order_section = bool(heading.search(line))
        if in_order_section and version.search(line) and HOUSING_MARKER.search(line):
            return "LEGACY_ORDER_UNBOUND"
        if line.startswith("|") and MARKER not in line:
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if len(cells) == 9 and cells[2] == expected and assigned.search(cells[5]) and HOUSING_MARKER.search(cells[8]):
                return "LEGACY_ORDER_LOGGED"
    return None


def _lines(raw: bytes | None) -> str:
    return raw.decode("utf-8-sig") if raw else ""


def _city_appendix(raw: bytes | None, row: str) -> bytes:
    old = raw or b""
    ending = "\r\n" if b"\r\n" in old else "\n"
    # Keep this table independent of whatever preceded it, including an
    # intervening append from another city-ledger producer.
    heading = ("", "", "## 工单记账") if old else ("# 城市施工台账",)
    return ending.join((*heading, "", HEADER, DIVIDER, row, "")).encode("utf-8")


@contextmanager
def _writer(path: Path) -> Iterator[None]:
    """Lock the two ledger paths until the process exits, including on termination."""
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Refusal("LEDGER_BUSY", "另一条记账命令正在运行") from exc
        yield


def _save(path: Path, old: bytes | None, new: bytes) -> None:
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(new)
            handle.flush()
            os.fsync(handle.fileno())
        if _read(path) != old:
            raise Refusal("LEDGER_CHANGED", f"读取后台账被改动，请重试：{path}")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    if path.read_bytes() != new:
        raise Refusal("READBACK_FAILED", f"台账读回不一致：{path}")


def _append_city(path: Path, old: bytes | None, row: str, marker: str) -> None:
    if _read(path) != old:
        raise Refusal("LEDGER_CHANGED", f"读取后台账被改动，请重试：{path}")
    appendix = _city_appendix(old, row)
    # Other tools append to the city ledger. An append here also preserves
    # anything they wrote after the comparison above.
    with path.open("ab", buffering=0) as handle:
        if handle.write(appendix) != len(appendix):
            raise Refusal("SHORT_WRITE", f"Markdown 未完整写入，请核对台账：{path}")
        os.fsync(handle.fileno())
    if [line for line in _lines(path.read_bytes()).splitlines() if marker in line] != [row]:
        raise Refusal("READBACK_FAILED", f"Markdown 记账行读回不一致：{path}")


def _process(folder: Path, request: argparse.Namespace, result: dict[str, Any]) -> dict[str, Any]:
    if is_locked(_safe_path(folder, "work-order.lock")):
        raise Refusal("WORK_ORDER_LOCKED", "施工工单锁仍在，待收工后记账")
    state_path, city_path = (_safe_path(folder, name) for name in ("work-order-state.json", "city-log.md"))
    state_raw, city_raw = _read(state_path), _read(city_path)
    state = _document(state_raw, state_path) if state_raw is not None else {"schema_version": 2, "orders": {}}
    orders = state.setdefault("orders", {})
    if not isinstance(orders, dict):
        raise Refusal("INVALID_STATE", "work-order-state.json 的 orders 应为对象")
    wo_id = request.wo_id
    order = orders.get(wo_id, {})
    if not isinstance(order, dict):
        raise Refusal("INVALID_ORDER", f"工单条目应为对象：{wo_id}")
    history = order.get("completions", [])
    if not isinstance(history, list) or any(not isinstance(entry, dict) or len(_identity(entry)) != len(IDENTITY)
                                            for entry in history):
        raise Refusal("INVALID_ORDER", f"工单的 completions 应为含完整身份的记账记录：{wo_id}")
    explicit = _identity({key: getattr(request, key) for key in IDENTITY})
    lines = _lines(city_raw).splitlines()
    identity, source = _select_order(folder, wo_id, order, explicit, history, lines)
    _check_state_identity(state, identity)
    previous = [entry for entry in history if _identity(entry) == identity]
    if len(previous) > 1:
        raise Refusal("LEDGER_CONFLICT", "同一存档、工单、运行和版本已重复记账")
    prior = previous[0] if previous else None
    if prior is not None and (type(prior.get("residential_added")) is not int
                              or any(prior.get(key) != value for key, value in result.items())):
        raise Refusal("RESULT_CONFLICT", "该工单已有不同的记账结果")
    city, mode = _city_mode(folder, request, identity, source, prior)
    state_identity = state.get("identity")
    state_cities = (state.get("city"), state_identity.get("city") if isinstance(state_identity, dict) else None)
    if any(name is not None and name != city for name in state_cities):
        raise Refusal("CITY_MISMATCH", "台账已有城市与工单城市不一致")
    recorded_at = _line(prior.get("recorded_at"), "recorded_at") if prior is not None else now_iso()
    entry = {**result, **identity, "city": city, "mode": mode, "recorded_at": recorded_at}
    row = _row(wo_id, identity, entry)
    matches = [line for line in lines if _marker(wo_id, identity) in line]
    if matches and (prior is None or matches != [row]):
        raise Refusal("LEDGER_CONFLICT", "Markdown 已有同工单标记，须核对两份台账")
    if not matches and (legacy := _legacy_status(lines, wo_id, identity)):
        raise Refusal(legacy, "已有同工单同版本的旧格式条目，须人工核对身份及户数后再记账")

    status = "ALREADY_RECORDED" if matches else "READY_TO_RECOVER" if prior is not None else "READY"
    if request.execute and not matches:
        if prior is None:
            # Keep original approvals, status, steps, identity and other fields.
            orders[wo_id] = {**(order if wo_id in orders else {**identity, "status": result["status"]}),
                             "completions": [*history, entry]}
            state_bytes = (json.dumps(state, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
            _save(state_path, state_raw, state_bytes)
        try:
            if is_locked(_safe_path(folder, "work-order.lock")):
                raise Refusal("WORK_ORDER_LOCKED", "施工锁已出现")
            _append_city(city_path, city_raw, row, _marker(wo_id, identity))
        except (OSError, Refusal) as exc:
            raise Refusal("RECOVERY_REQUIRED", f"JSON 已记账，请用同一结果重试 Markdown：{exc}") from exc
        status = "RECORDED" if prior is None else "RECOVERED"
    return {"ok": True, "status": status, "wo_id": wo_id, **identity, "result": entry,
            "state_path": str(state_path), "city_log": str(city_path), "city_log_row": row}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wo-id", required=True, help="完工工单号")
    parser.add_argument("--result", required=True, type=Path, help="施工结果 JSON 文件")
    parser.add_argument("--save-id")
    parser.add_argument("--run-id")
    parser.add_argument("--revision", type=int)
    parser.add_argument("--synthetic", choices=("true", "false"), default="false")
    parser.add_argument("--city", help="与已有工单/画像核对，或者为无画像的 demo 提供城市")
    parser.add_argument("--mode", choices=("finite", "unlimited"), help="与画像核对，或提供 demo 模式")
    parser.add_argument("--logs-dir", type=Path, default=REPO_ROOT / "logs", help="正式日志根目录，demo 自动使用其 demo 子目录")
    parser.add_argument("--confirm-live", action="store_true", help="确认写入实机台账")
    parser.add_argument("--execute", action="store_true", help="执行记账，省略时只读预检")
    request = parser.parse_args(argv)
    request.synthetic = request.synthetic == "true"
    try:
        if not ORDER_ID.fullmatch(request.wo_id):
            raise Refusal("INVALID_ORDER_ID", "工单号使用字母、数字、点、下划线或连字符")
        root = request.logs_dir.resolve()
        if any(part.casefold() == "demo" for part in (*request.logs_dir.parts, *root.parts)):
            raise Refusal("WRONG_NAMESPACE", "--logs-dir 须指定正式日志根目录，demo 由 --synthetic true 选择")
        folder = _safe_path(root, "demo") if request.synthetic else root
        result = _result(_document(request.result.read_bytes(), request.result))
        if request.execute:
            if request.synthetic and request.confirm_live:
                raise Refusal("WRONG_NAMESPACE", "demo 不使用 --confirm-live")
            if not request.synthetic and not request.confirm_live:
                raise Refusal("LIVE_CONFIRMATION_REQUIRED", "正式写入需显式 --confirm-live")
            folder.mkdir(parents=True, exist_ok=True)
            with _writer(_safe_path(folder, "work-order-log.running.log")):
                outcome = _process(folder, request, result)
        else:
            outcome = _process(folder, request, result)
    except (OSError, ValueError) as exc:
        code = exc.code if isinstance(exc, Refusal) else "LEDGER_IO_ERROR" if isinstance(exc, OSError) else "INVALID_INPUT"
        dump_json({"ok": False, "status": code, "wo_id": request.wo_id, "reason": str(exc)})
        return 2
    dump_json(outcome)
    return 0


if __name__ == "__main__":
    sys.exit(main())
