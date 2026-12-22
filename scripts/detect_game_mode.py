#!/usr/bin/env python3
"""detect_game_mode.py — 三层判定《都市：天际线 2》存档经济模式（finite / unlimited）并持久化画像。

三层逻辑：
  L1 API 直读：检查 CS2MCP 导出 state JSON 中是否明确含 unlimited_money / unlock_all / economy_mode 等字段。
  L2 画像复用：若 logs/save-profile.json 已有人工确认或 API 落盘的该城市画像，直接复用。
  L3 特征推断 + 人工确认：用异常现金余额、连续“有支出但现金不变”观察辅助推断，但只给建议，
     必须带 --confirm finite|unlimited 才会落盘；否则输出 needs_user_confirmation=true 并退出码 2。

用法：
  python scripts/detect_game_mode.py --input state.json --city "新天际"
  python scripts/detect_game_mode.py --save-id city-01 --run-id run-01 --revision 1 --synthetic false --confirm unlimited --unlock-all false --save
  python scripts/detect_game_mode.py --list
  python scripts/detect_game_mode.py --input state.json --city "新天际" --industry "高新制造+物流" --aesthetic-redline "滨水100m限高24m"
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (DEFAULT_PROFILE, clean_id, dump_json, identity_of, load_json, load_profile, now_iso,  # noqa: E402
                     num, parse_bool, pick_profile, raw_identity_values, save_profile)
import city_facts  # noqa: E402
import source_contract as sc  # noqa: E402

ARCHETYPES = ("TOD_UTOPIC", "VERTICAL_CYBER", "PORT_INDUSTRIAL", "SCENIC_RESORT")
UNLOCK_CHECK_HINT = "如方案依赖全解锁，请核对游戏内『选项/难度』及所需资产的可用性。"
PROFILE_REVISION_POLICY = (
    "profile_cross_revision_reuse: economy_mode 画像按 save_id+synthetic 持久复用，可跨 revision；"
    "profile.revision 只记录最近一次确认；current summary/map/timeseries/decisions 必须同 revision；"
    "profile 与 current/summary revision 不同只记录 policy/warning，不阻断；"
    "但 CLI/input revision 与当前产物冲突、或当前产物之间 revision 混合仍硬阻断。"
)


def _raw_identity_conflict_errors(obj: dict[str, Any], ident: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    for field in ("save_id", "run_id", "synthetic", "revision"):
        raw_vals: list[Any] = []
        for label, raw in raw_identity_values(obj, field):
            if field == "synthetic":
                pv = parse_bool(raw)
                if pv is None:
                    if raw is not None and not (isinstance(raw, str) and not raw.strip()):
                        errs.append(f"{label} invalid synthetic={raw!r}")
                    continue
                raw_vals.append(pv)
            else:
                cv = clean_id(raw)
                if cv is not None:
                    raw_vals.append(cv)
        if len({str(v) for v in raw_vals}) > 1:
            errs.append(f"{field} top/identity conflict={raw_vals!r}")
            continue
        if raw_vals:
            id_val = ident.get(field)
            if field == "synthetic":
                id_val = parse_bool(id_val)
            if id_val is None or any(v != id_val for v in raw_vals):
                errs.append(f"{field} masked raw={raw_vals!r} resolved={id_val!r}")
    return errs


def _new_run_id(prefix: str = "detect") -> str:
    return f"{prefix}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"


def _base_identity(city: str | None, save_id: str | None, run_id: str | None, synthetic: bool,
                   revision: str | None = None) -> dict[str, Any]:
    out = {"city": city, "save_id": clean_id(save_id), "run_id": clean_id(run_id),
           "synthetic": bool(synthetic)}
    rev = clean_id(revision)
    if rev is not None:
        out["revision"] = rev
    return out


def _blocked_result(*, city: str | None, save_id: str | None, run_id: str | None, synthetic: bool,
                    status: str, error: str, issues: list[str] | None = None,
                    revision: str | None = None) -> dict[str, Any]:
    ident = _base_identity(city, save_id, run_id, synthetic, revision)
    return {
        "ok": False, "status": status, "error": error, "identity_errors": issues or [],
        "city": city, "save_id": ident["save_id"], "run_id": ident["run_id"],
        "synthetic": ident["synthetic"], "revision": clean_id(revision),
        "identity": ident, "economy_mode": None, "unlock_all": None,
        "confidence": "blocked", "layer": "identity", "profile_saved": False,
        "needs_user_confirmation": False, "build_allowed": False,
        "profile_revision_policy": PROFILE_REVISION_POLICY,
        "evidence": [],
        "observability": [{
            "metric": "identity_binding", "domain": "runtime", "classification": "blind",
            "status": sc.UNOBSERVABLE,
            "manual_check_hint": "身份未绑定或不一致。请按当前快照提供 --save-id、--run-id、--revision 与显式 --synthetic true/false。",
        }],
    }


def _bridge_offline_result(*, city: str | None, save_id: str | None, run_id: str | None,
                           synthetic: bool, revision: str | None = None) -> dict[str, Any]:
    ident = _base_identity(city, save_id, run_id, synthetic, revision)
    return {
        "ok": False, "status": "BRIDGE_OFFLINE", "build_allowed": False, "stale_data_rejected": True,
        "reused_old_data": False,
        "city": city, "save_id": ident["save_id"], "run_id": ident["run_id"],
        "synthetic": ident["synthetic"], "revision": clean_id(revision),
        "identity": ident, "economy_mode": None, "unlock_all": None,
        "confidence": "unobservable", "layer": "bridge", "profile_saved": False,
        "needs_user_confirmation": False,
        "profile_revision_policy": PROFILE_REVISION_POLICY,
        "error": "BRIDGE_OFFLINE: CS2MCP.dll 不可用；禁止复用旧画像/旧快照/旧时序，仅允许人工截屏参谋。",
        "manual_check_hint": "请人类市长提供游戏内截图（难度/经济模式/预算面板）；只记录可见事实，不施工、不写时序。",
        "observability": [{
            "metric": "bridge_connectivity", "domain": "runtime", "classification": "blind",
            "status": sc.UNOBSERVABLE,
            "manual_check_hint": "CS2MCP.dll 失联：经济模式与实时数据 UNOBSERVABLE，请人工截屏确认；禁止旧数据接力。",
        }],
    }


def _walk(obj: Any, prefix: str = "") -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            out.append((key, v))
            if isinstance(v, (dict, list)):
                out.extend(_walk(v, key))
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:20]):
            if isinstance(v, (dict, list)):
                out.extend(_walk(v, f"{prefix}[{i}]"))
    return out


LIMITED_TRUE_KEYS = {"unlimited_money", "infinite_money", "money_unlimited", "endless_money", "disable_economy",
                     "economy_disabled", "no_economy", "unlimited_funds"}
UNLOCK_TRUE_KEYS = {"unlock_all", "all_unlocked", "unlock_all_milestones", "all_milestones_unlocked",
                    "milestones_unlocked", "unlock_everything", "sandbox_unlock_all"}


# 无限资金存档里 PlayerMoney.money 恒返回这个值（Game.City.PlayerMoney.kMaxMoney）。
# 有限资金也可能恰好封顶在这里，所以只作强提示，仍需确认一次。
UNLIMITED_MONEY_READING = 2_000_000_000


def _truthy(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return v.strip().lower() in {"true", "1", "yes", "on", "unlimited", "infinite", "enabled", "∞", "全解锁", "无限"}
    return False


def _falsy_explicit(v: Any) -> bool:
    if isinstance(v, bool):
        return not v
    if isinstance(v, str) and v.strip().lower() in {"false", "0", "no", "off", "finite", "limited", "disabled"}:
        return True
    return False


def _powershell_arg(value: str | Path) -> str:
    escaped = str(value).replace("'", "''").replace("‘", "‘‘").replace("’", "’’")
    return f"'{escaped}'"


def inspect_state(state: dict[str, Any]) -> dict[str, Any]:
    """Layer 1 + Layer 2 analysis without profile/confirmation."""
    city = None
    for path in (("city", "name"), ("city_name", "name"), ("game", "city_name"), ("save", "name")):
        cur: Any = state
        ok = True
        for k in path:
            if isinstance(cur, dict) and k in cur:
                cur = cur[k]
            else:
                ok = False
                break
        if ok and isinstance(cur, str) and not isinstance(cur, (dict, list)):
            city = cur
            break
    if city is None and isinstance(state.get("city"), str):
        city = state.get("city")

    flat = _walk(state)
    api_mode: str | None = None
    api_unlock: bool | None = None
    evidence: list[str] = []

    for key, val in flat:
        leaf = key.split(".")[-1].split("[")[0].lower()
        if leaf in LIMITED_TRUE_KEYS:
            if _truthy(val):
                api_mode = "unlimited"
                evidence.append(f"api:{key}={val!r}")
            elif _falsy_explicit(val):
                api_mode = api_mode or "finite"
                evidence.append(f"api:{key}={val!r}")
        if leaf in {"economy_mode", "money_mode", "budget_mode", "funds_mode"} and isinstance(val, str):
            lv = val.strip().lower()
            if lv in {"unlimited", "infinite", "sandbox", "无限", "无限金钱"}:
                api_mode = "unlimited"
                evidence.append(f"api:{key}={val!r}")
            elif lv in {"finite", "limited", "normal", "standard", "有限", "有限资金"}:
                api_mode = "finite"
                evidence.append(f"api:{key}={val!r}")
        if leaf in {"unlimited_money_enabled", "infinite_money_enabled"}:
            api_mode = "unlimited" if _truthy(val) else "finite"
            evidence.append(f"api:{key}={val!r}")
        if leaf in UNLOCK_TRUE_KEYS:
            explicit_unlock = parse_bool(val)
            if explicit_unlock is None and isinstance(val, str):
                if _truthy(val):
                    explicit_unlock = True
                elif _falsy_explicit(val):
                    explicit_unlock = False
            if explicit_unlock is not None:
                api_unlock = explicit_unlock
                evidence.append(f"api:{key}={val!r}")
        if leaf in {"unlimited_money"} and isinstance(val, (int, float, str)) and not isinstance(val, bool):
            if _truthy(val):
                api_mode = "unlimited"
                evidence.append(f"api:{key}={val!r}")

    # 候选桥直接给出存档选项。资金组件在读档时由选项复制而来，不一致说明运行中被改过，不下结论。
    # 还没在游戏里对过表的读数只作提示，仍由人确认模式。
    settings = city_facts.sections(state).get("settings") or {}
    settings_checked = "settings" in city_facts.confirmed_sections(state)
    settings_hint: str | None = None
    unlimited, component = settings.get("unlimitedMoney"), settings.get("moneyComponentUnlimited")
    if type(unlimited) is bool:
        evidence.append(f"api:city_facts.settings.unlimitedMoney={unlimited} moneyComponentUnlimited={component}"
                        f" checked={settings_checked}")
        reading = ("unlimited" if unlimited else "finite") if component in (unlimited, None) else None
        api_mode, settings_hint = (reading, None) if settings_checked else (api_mode, reading)
    if type(settings.get("unlockAll")) is bool:
        evidence.append(f"api:city_facts.settings.unlockAll={settings['unlockAll']} checked={settings_checked}")
        api_unlock = settings["unlockAll"] if settings_checked else api_unlock

    # Cheats / options nested dicts
    for key, val in flat:
        lk = key.lower()
        if ("cheat" in lk or "option" in lk or "settings" in lk) and isinstance(val, dict):
            for kk, vv in val.items():
                kl = str(kk).lower()
                if kl in LIMITED_TRUE_KEYS | {"unlimited_money"} and _truthy(vv):
                    api_mode = "unlimited"
                    evidence.append(f"api:{key}.{kk}={vv!r}")

    save_id = None
    for path in (("save_id",), ("saveId",), ("save", "id"), ("save", "save_id"), ("save", "saveId"),
                 ("game", "save_id"), ("game", "saveId"), ("city", "save_id")):
        cur: Any = state
        ok = True
        for k in path:
            if isinstance(cur, dict) and k in cur:
                cur = cur[k]
            else:
                ok = False
                break
        if ok and isinstance(cur, (str, int)) and not isinstance(cur, (dict, list)) and str(cur).strip():
            save_id = str(cur).strip()
            break

    res: dict[str, Any] = {"city": city, "save_id": save_id, "api_mode": api_mode,
                           "mode_from_facts": settings_checked and type(unlimited) is bool,
                           "api_unlock_all": api_unlock, "evidence": evidence}

    # Layer 2 heuristic only when API didn't explicitly identify mode
    if api_mode is None:
        money_raw = None
        for cand in (state.get("money"), state.get("funds"), state.get("cash"),
                     (state.get("city") or {}).get("money") if isinstance(state.get("city"), dict) else None,
                     (state.get("budget") or {}).get("money") if isinstance(state.get("budget"), dict) else None,
                     (state.get("game_state") or {}).get("money") if isinstance(state.get("game_state"), dict) else None):
            if cand is not None:
                money_raw = cand
                break
        mnum = num(money_raw, 0.0)
        hint_mode = None
        hint_conf = "low"
        hints: list[str] = []
        if isinstance(money_raw, str) and money_raw.strip().lower() in {"∞", "inf", "infinity", "unlimited", "infinite"}:
            hint_mode, hint_conf = "unlimited", "high"
            hints.append(f"cash_string={money_raw!r}")
        elif mnum == UNLIMITED_MONEY_READING:
            hint_mode, hint_conf = "unlimited", "high"
            hints.append(f"cash_at_unlimited_reading={money_raw!r}")
        elif math.isinf(mnum) or mnum >= 1e12:
            hint_mode, hint_conf = "unlimited", "medium"
            hints.append(f"cash_huge={money_raw!r}")
        obs = state.get("observations") or state.get("cash_observations") or []
        if isinstance(obs, list) and len(obs) >= 2:
            def g(o: dict, *keys: str) -> float:
                for k in keys:
                    if k in o:
                        return num(o[k], 0.0)
                return 0.0
            pairs = []
            for a, b in zip(obs, obs[1:]):
                dm = g(b, "money", "cash") - g(a, "money", "cash")
                inc = g(b, "income", "weekly_income")
                exp = g(b, "expenses", "weekly_expenses", "spent")
                pairs.append((dm, inc, exp))
            if pairs:
                stable_with_spend = [p for p in pairs if p[2] > 0 and abs(p[0]) < 1.0 and (p[1] - p[2]) < -1.0]
                follows_budget = [p for p in pairs if p[2] > 0 and abs(p[0] - (p[1] - p[2])) <= max(50.0, 0.06 * abs(p[2])) and p[0] < -1.0]
                if len(stable_with_spend) >= 1 and len(stable_with_spend) == len(pairs):
                    hint_mode, hint_conf = "unlimited", "high"
                    hints.append(f"cash_unchanged_after_spend={len(stable_with_spend)}x")
                elif len(follows_budget) >= 1 and hint_mode is None:
                    hint_mode, hint_conf = "finite", "medium"
                    hints.append(f"cash_follows_budget={len(follows_budget)}x")
        if settings_hint:
            hint_mode, hint_conf = settings_hint, "high"
            hints.append("city_facts.settings 尚未对表，只作提示")
        res.update({"heuristic_mode": hint_mode, "heuristic_confidence": hint_conf, "heuristic_evidence": hints,
                    "money_observed": None if math.isinf(mnum) else mnum})
    return res


def detect(state: dict[str, Any] | None, *, city: str | None = None, confirm: str | None = None,
           unlock_all: bool | None = None, profile_path: str | Path = DEFAULT_PROFILE, save: bool = False,
           city_industry: str | None = None, aesthetic_redlines: list[str] | None = None,
           active_region_packs: list[str] | None = None, gameplay_mods: list[str] | None = None,
           city_archetype: str | None = None, save_id: str | None = None, run_id: str | None = None,
           synthetic: bool | str | None = False, allow_legacy: bool = False,
           bridge_offline: bool = False, revision: str | None = None) -> dict[str, Any]:
    if city_archetype is not None and city_archetype not in ARCHETYPES:
        raise ValueError(f"invalid city_archetype {city_archetype!r}; allowed {ARCHETYPES}")
    syn_parsed = False if synthetic is None else parse_bool(synthetic)
    if syn_parsed is None:
        return _blocked_result(
            city=city, save_id=save_id, run_id=run_id, synthetic=False, status="IDENTITY_MISMATCH",
            error=f"IDENTITY_MISMATCH: 非法 synthetic={synthetic!r}，必须为显式 true/false（禁止 parse None→false）。",
            issues=["IDENTITY_MISMATCH", "INVALID_SYNTHETIC"], revision=revision)
    syn = syn_parsed
    raw_state = state if isinstance(state, dict) else {}
    req_run_id = clean_id(run_id)
    req_rev = clean_id(revision)

    data = load_profile(profile_path)
    raw_info = inspect_state(raw_state)
    if isinstance(state, dict) and sc.is_source_aligned(state):
        state = sc.normalize_snapshot(state)
    info = inspect_state(state or {})
    city_name = city or info.get("city") or "未命名城市"

    # Compare snapshot top-level / nested identity metadata with CLI arguments.
    sid_pairs: list[tuple[str, str]] = []
    for label, val in raw_identity_values(raw_state, "save_id"):
        v = clean_id(val)
        if v:
            sid_pairs.append((label, v))
    for info_sid in (clean_id(raw_info.get("save_id")), clean_id(info.get("save_id"))):
        if info_sid and all(v != info_sid for _, v in sid_pairs):
            sid_pairs.append(("state.save_id", info_sid))
    cli_sid = clean_id(save_id)
    if cli_sid:
        if any(v != cli_sid for _, v in sid_pairs):
            return _blocked_result(
                city=city_name, save_id=cli_sid, run_id=run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: 输入快照 save_id {[ (l, v) for l, v in sid_pairs if v != cli_sid ]!r} 与 CLI {cli_sid!r} 不一致。",
                issues=["IDENTITY_MISMATCH", "SAVE_ID_MISMATCH"], revision=revision)
        eff_save_id = cli_sid
    else:
        uniq_sids = sorted({v for _, v in sid_pairs})
        if len(uniq_sids) > 1:
            return _blocked_result(
                city=city_name, save_id=None, run_id=run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: 输入快照存在多个冲突 save_id={uniq_sids!r}。",
                issues=["IDENTITY_MISMATCH", "SAVE_ID_MISMATCH"], revision=revision)
        eff_save_id = uniq_sids[0] if uniq_sids else None
    if not eff_save_id:
        return _blocked_result(
            city=city_name, save_id=None, run_id=run_id, synthetic=syn,
            status="IDENTITY_REQUIRED",
            error="IDENTITY_REQUIRED: 必须显式提供 --save-id（真实存档与离线演练均需绑定存档 ID；demo 还需显式 --synthetic true）。",
            issues=["MISSING_SAVE_ID"], revision=revision)

    # Input synthetic/revision/run_id metadata must agree with CLI (invalid fails closed).
    for label, val in raw_identity_values(raw_state, "synthetic"):
        parsed = parse_bool(val)
        if parsed is None:
            return _blocked_result(
                city=city_name, save_id=eff_save_id, run_id=run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: {label} synthetic={val!r} 不是明确布尔值。",
                issues=["IDENTITY_MISMATCH", "INVALID_SYNTHETIC"], revision=revision)
        if parsed != syn:
            return _blocked_result(
                city=city_name, save_id=eff_save_id, run_id=run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: {label} synthetic={parsed} != CLI synthetic={syn}。",
                issues=["IDENTITY_MISMATCH", "SYNTHETIC_MISMATCH"], revision=revision)
    input_runs = [(label, clean_id(val)) for label, val in raw_identity_values(raw_state, "run_id")
                  if clean_id(val)]
    if req_run_id:
        if any(v != req_run_id for _, v in input_runs):
            return _blocked_result(
                city=city_name, save_id=eff_save_id, run_id=req_run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: 输入快照 run_id {input_runs!r} 与 CLI {req_run_id!r} 不一致。",
                issues=["IDENTITY_MISMATCH", "RUN_ID_MISMATCH"], revision=revision)
        input_run_id = req_run_id
    else:
        uniq_runs = sorted({v for _, v in input_runs})
        if len(uniq_runs) > 1:
            return _blocked_result(
                city=city_name, save_id=eff_save_id, run_id=None, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: 输入快照存在多个冲突 run_id={uniq_runs!r}。",
                issues=["IDENTITY_MISMATCH", "RUN_ID_MISMATCH"], revision=revision)
        input_run_id = uniq_runs[0] if uniq_runs else None
    input_revs = [(label, clean_id(val)) for label, val in raw_identity_values(raw_state, "revision")
                  if clean_id(val)]
    if req_rev:
        if any(v != req_rev for _, v in input_revs):
            return _blocked_result(
                city=city_name, save_id=eff_save_id, run_id=input_run_id or run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: 输入快照 revision {input_revs!r} 与 CLI {req_rev!r} 不一致。",
                issues=["IDENTITY_MISMATCH", "REVISION_MISMATCH"], revision=req_rev)
        input_rev = req_rev
    else:
        uniq_revs = sorted({v for _, v in input_revs})
        if len(uniq_revs) > 1:
            return _blocked_result(
                city=city_name, save_id=eff_save_id, run_id=input_run_id or run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: 输入快照存在多个冲突 revision={uniq_revs!r}。",
                issues=["IDENTITY_MISMATCH", "REVISION_MISMATCH"], revision=revision)
        input_rev = uniq_revs[0] if uniq_revs else None

    if bridge_offline or (isinstance(raw_state, dict) and (
            str(raw_state.get("status") or "").upper() == "BRIDGE_OFFLINE"
            or raw_state.get("bridge_offline") is True)):
        return _bridge_offline_result(city=city_name, save_id=eff_save_id,
                                      run_id=req_run_id or input_run_id, synthetic=syn,
                                      revision=req_rev or input_rev)

    profiles = data.get("profiles") or {}
    candidate_key: str | None = None
    candidate: dict[str, Any] | None = None
    if eff_save_id in profiles and isinstance(profiles.get(eff_save_id), dict):
        candidate_key, candidate = eff_save_id, profiles[eff_save_id]
    else:
        for k, v in profiles.items():
            if isinstance(v, dict) and clean_id(v.get("save_id")) == eff_save_id:
                candidate_key, candidate = k, v
                break

    entry: dict[str, Any] | None = None
    if candidate is not None:
        entry_sid = clean_id(candidate.get("save_id"))
        if entry_sid is None and allow_legacy and candidate_key == eff_save_id:
            entry_sid = eff_save_id
        if entry_sid != eff_save_id:
            return _blocked_result(
                city=city_name, save_id=eff_save_id, run_id=run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: 画像 save_id={entry_sid!r} 与请求 {eff_save_id!r} 不一致。",
                issues=["IDENTITY_MISMATCH", "SAVE_ID_MISMATCH"], revision=revision)
        entry_syn = parse_bool(candidate.get("synthetic"))
        if entry_syn is None and not allow_legacy:
            return _blocked_result(
                city=city_name, save_id=eff_save_id, run_id=run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error="IDENTITY_MISMATCH: 画像缺少 explicit synthetic 标记，不能用于 live/demo 复用。",
                issues=["IDENTITY_MISMATCH", "MISSING_SYNTHETIC"], revision=revision)
        if entry_syn is not None and entry_syn != syn:
            return _blocked_result(
                city=city_name, save_id=eff_save_id, run_id=run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: 画像 synthetic={entry_syn} 与请求 synthetic={syn} 不一致（禁止 synthetic↔live 混用）。",
                issues=["IDENTITY_MISMATCH", "SYNTHETIC_MISMATCH"], revision=revision)
        candidate_conflicts = _raw_identity_conflict_errors(candidate, identity_of(candidate))
        if candidate_conflicts:
            return _blocked_result(
                city=city_name, save_id=eff_save_id, run_id=run_id, synthetic=syn,
                status="IDENTITY_MISMATCH",
                error=f"IDENTITY_MISMATCH: 画像顶层/identity 身份冲突: {'; '.join(candidate_conflicts)}",
                issues=["IDENTITY_MISMATCH", "PROFILE_IDENTITY_CONFLICT"], revision=revision)
        entry = candidate
    elif allow_legacy:
        legacy_key, legacy_entry = pick_profile(data, city=city_name, synthetic=syn, allow_legacy=True)
        if legacy_entry is not None:
            candidate_key, entry = legacy_key, legacy_entry

    eff_run_id = req_run_id or input_run_id or (clean_id(entry.get("run_id")) if isinstance(entry, dict) else None) or _new_run_id()
    profile_recorded_revision = clean_id(entry.get("revision")) if isinstance(entry, dict) else None
    eff_revision = req_rev or input_rev or profile_recorded_revision
    ident = _base_identity(city_name, eff_save_id, eff_run_id, syn, eff_revision)

    def _revision_policy_fields(*, saved: bool = False) -> dict[str, Any]:
        warning = None
        warnings: list[dict[str, Any]] = []
        if (not saved and profile_recorded_revision and eff_revision
                and profile_recorded_revision != eff_revision):
            warning = (
                f"PROFILE_REVISION_DIFFERS: profile.revision={profile_recorded_revision!r} "
                f"current={eff_revision!r} (allowed: economy_mode profile reuses across revisions)"
            )
            warnings.append({
                "code": "PROFILE_REVISION_DIFFERS",
                "source": "profile",
                "profile_revision": profile_recorded_revision,
                "current_revision": eff_revision,
                "message": warning,
            })
        fields: dict[str, Any] = {
            "profile_revision_policy": PROFILE_REVISION_POLICY,
            "profile_revision": profile_recorded_revision,
            "current_revision": eff_revision,
            "profile_revision_warning": warning,
            "policy_warnings": warnings,
        }
        if saved:
            fields["profile_saved_revision"] = eff_revision
        return fields

    api_unlock = info.get("api_unlock_all")
    recorded_unlock = parse_bool(entry.get("unlock_all")) if entry else None
    observed_unlock = api_unlock if api_unlock is not None else recorded_unlock
    manual_unlock = parse_bool(unlock_all)
    final_unlock = manual_unlock if manual_unlock is not None else observed_unlock

    # 0) explicit user confirmation for this invocation always wins
    if confirm in ("finite", "unlimited"):
        mode = confirm
        if save:
            prev = entry or {}
            data["profiles"][eff_save_id] = {
                "city": city_name, "save_id": eff_save_id, "run_id": eff_run_id, "synthetic": syn,
                "revision": eff_revision,
                "economy_mode": mode, "unlock_all": final_unlock,
                "confidence": "confirmed", "detection_layer": "user_confirm",
                "evidence": info.get("evidence", []) + info.get("heuristic_evidence", []) + ["user_confirm"],
                "city_industry": city_industry if city_industry is not None else prev.get("city_industry", "未指定"),
                "aesthetic_redlines": aesthetic_redlines if aesthetic_redlines is not None else prev.get("aesthetic_redlines", []),
                "active_region_packs": active_region_packs if active_region_packs is not None else prev.get("active_region_packs", []),
                "gameplay_mods": gameplay_mods if gameplay_mods is not None else prev.get("gameplay_mods", []),
                "city_archetype": city_archetype if city_archetype is not None else prev.get("city_archetype"),
                "updated_at": now_iso(),
            }
            data["active"] = eff_save_id
            data["schema_version"] = max(int(data.get("schema_version") or 1), 2)
            data["identity"] = {"city": city_name, "save_id": eff_save_id, "run_id": eff_run_id,
                                "synthetic": syn, "revision": eff_revision}
            save_profile(data, profile_path)
        return {"ok": True, "city": city_name, "save_id": eff_save_id, "run_id": eff_run_id,
                "synthetic": syn, "revision": eff_revision, "identity": ident,
                "economy_mode": mode, "unlock_all": final_unlock,
                "manual_check_hint": UNLOCK_CHECK_HINT if final_unlock is None else None,
                "confidence": "confirmed", "layer": "user_confirm", "profile_saved": bool(save),
                "needs_user_confirmation": False, "status": "MANUAL_CONFIRMED",
                "evidence": info.get("evidence", []) + info.get("heuristic_evidence", []) + ["user_confirm"],
                **_revision_policy_fields(saved=bool(save))}

    # 1) API explicit
    recorded_mode = entry.get("economy_mode") if entry and entry.get("detection_layer") == "user_confirm" else None
    if (info["mode_from_facts"] and info.get("api_mode") in ("finite", "unlimited")
            and recorded_mode not in (None, info["api_mode"])):
        # 人确认过的画像与本轮读数不一致时重新问人，不静默改写。
        info = {**info, "heuristic_mode": info["api_mode"], "heuristic_confidence": "high", "api_mode": None,
                "heuristic_evidence": [f"本轮读到 {info['api_mode']}，画像里人工确认的是 {recorded_mode}"]}
        entry = None
    if info.get("api_mode") in ("finite", "unlimited"):
        mode = info["api_mode"]
        saved = False
        if save:
            prev = entry or {}
            data["profiles"][eff_save_id] = {
                "city": city_name, "save_id": eff_save_id, "run_id": eff_run_id, "synthetic": syn,
                "revision": eff_revision,
                "economy_mode": mode, "unlock_all": final_unlock,
                "confidence": "high", "detection_layer": "api", "evidence": info.get("evidence", []),
                "city_industry": city_industry if city_industry is not None else prev.get("city_industry", "未指定"),
                "aesthetic_redlines": aesthetic_redlines if aesthetic_redlines is not None else prev.get("aesthetic_redlines", []),
                "active_region_packs": active_region_packs if active_region_packs is not None else prev.get("active_region_packs", []),
                "gameplay_mods": gameplay_mods if gameplay_mods is not None else prev.get("gameplay_mods", []),
                "city_archetype": city_archetype if city_archetype is not None else prev.get("city_archetype"),
                "updated_at": now_iso(),
            }
            data["active"] = eff_save_id
            data["schema_version"] = max(int(data.get("schema_version") or 1), 2)
            data["identity"] = {"city": city_name, "save_id": eff_save_id, "run_id": eff_run_id,
                                "synthetic": syn, "revision": eff_revision}
            save_profile(data, profile_path)
            saved = True
        return {"ok": True, "city": city_name, "save_id": eff_save_id, "run_id": eff_run_id,
                "synthetic": syn, "revision": eff_revision, "identity": ident,
                "economy_mode": mode, "unlock_all": final_unlock,
                "manual_check_hint": UNLOCK_CHECK_HINT if final_unlock is None else None,
                "confidence": "high", "layer": "api", "profile_saved": saved, "needs_user_confirmation": False,
                "status": "SOURCE_DIRECT", "evidence": info.get("evidence", []),
                **_revision_policy_fields(saved=saved)}

    # 2) existing confirmed profile for this save_id (identity already verified)
    if entry and entry.get("economy_mode") in ("finite", "unlimited"):
        reused_save_id = clean_id(entry.get("save_id")) or (eff_save_id if not allow_legacy else None)
        reused_syn = parse_bool(entry.get("synthetic"))
        reused_run = eff_run_id
        reused_city = entry.get("city") or city_name
        reused_revision = eff_revision
        ident_reuse = _base_identity(reused_city, reused_save_id, reused_run,
                                     bool(reused_syn) if reused_syn is not None else syn,
                                     reused_revision)
        return {"ok": True, "city": reused_city, "save_id": ident_reuse["save_id"],
                "run_id": ident_reuse["run_id"], "synthetic": ident_reuse["synthetic"],
                "revision": reused_revision, "identity": ident_reuse, "economy_mode": entry["economy_mode"],
                "unlock_all": observed_unlock,
                "manual_check_hint": UNLOCK_CHECK_HINT if observed_unlock is None else None,
                "confidence": entry.get("confidence", "confirmed"), "layer": "profile", "profile_saved": False,
                "needs_user_confirmation": False, "status": "PROFILE_CONFIRMED",
                "active_region_packs": entry.get("active_region_packs", []),
                "gameplay_mods": entry.get("gameplay_mods", []),
                "city_archetype": entry.get("city_archetype"),
                "evidence": entry.get("evidence", []) + [f"profile:{profile_path}"] + info.get("evidence", []),
                **_revision_policy_fields(saved=False)}

    # 3) heuristic hint only -> must confirm
    hint = info.get("heuristic_mode")
    unlock_flag = f" --unlock-all {str(api_unlock).lower()}" if api_unlock is not None else ""
    next_command = (
        f"python scripts/detect_game_mode.py --save-id {_powershell_arg(eff_save_id)} "
        f"--run-id {_powershell_arg(eff_run_id)} --revision {_powershell_arg(eff_revision or '<revision>')} "
        f"--synthetic {str(syn).lower()} --city {_powershell_arg(city_name)} "
        f"--profile {_powershell_arg(profile_path)} --confirm '<finite|unlimited>'{unlock_flag} --save"
    )
    return {
        "ok": False, "city": city_name, "save_id": eff_save_id, "run_id": eff_run_id,
        "synthetic": syn, "revision": eff_revision, "identity": ident, "economy_mode": None,
        "suggested_mode": hint, "suggested_confidence": info.get("heuristic_confidence", "low"),
        "unlock_all": api_unlock,
        "confidence": "unconfirmed", "layer": "heuristic",
        "needs_user_confirmation": True, "profile_saved": False,
        "status": sc.UNOBSERVABLE,
        "manual_check_hint": sc.metrics_by_id().get("game_economy_mode_unlock_all", {}).get("panel_hint"),
        "evidence": info.get("evidence", []) + info.get("heuristic_evidence", []),
        "question": "请在游戏内『选项/难度』确认 finite（有限资金）或 unlimited（无限金钱）。如已核实全解锁状态，可补充 --unlock-all true 或 --unlock-all false。",
        "next_command": next_command,
        **_revision_policy_fields(saved=False),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="三层判定 CS2 存档经济模式并写入 logs/save-profile.json")
    ap.add_argument("--input", "-i", default=None, help="CS2MCP 导出的 state JSON；省略或 - 为 stdin")
    ap.add_argument("--city", default=None, help="城市显示名（仅展示/过滤，不用于画像主键）")
    ap.add_argument("--save-id", default=None, help="存档唯一 ID（画像/时序/快照身份主键）")
    ap.add_argument("--run-id", default=None, help="本次采集/判定运行 ID")
    ap.add_argument("--revision", default=None, help="存档 revision（快照/画像/驾驶舱一致性元数据）")
    ap.add_argument("--synthetic", nargs="?", const="true", default=None,
                    help="离线合成演示数据显式标记（--synthetic 或 --synthetic true/false；默认 live=false）")
    ap.add_argument("--bridge-offline", action="store_true", help="CS2MCP.dll 失联：返回最小 BRIDGE_OFFLINE 结果，禁止旧数据接力")
    ap.add_argument("--allow-legacy", action="store_true", help="仅显式 legacy 场景允许按城市名读取无 save_id 旧画像")
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE), help="画像文件路径（默认 logs/save-profile.json）")
    ap.add_argument("--confirm", choices=["finite", "unlimited"], default=None, help="人工确认经济模式并落盘")
    ap.add_argument("--unlock-all", choices=["true", "false"], default=None,
                    help="配合 --confirm 记录已核实的全解锁状态，待核时省略")
    ap.add_argument("--industry", default=None, help="城市主导产业定位（写入画像）")
    ap.add_argument("--aesthetic-redline", action="append", default=None, help="人类市长划定的美学红线，可重复")
    ap.add_argument("--region-pack", action="append", default=None, help="已启用区域包/地图包（写入画像 active_region_packs，可重复）")
    ap.add_argument("--gameplay-mod", action="append", default=None, help="启用的玩法 Mod（写入画像 gameplay_mods，可重复）")
    ap.add_argument("--archetype", choices=list(ARCHETYPES), default=None, help="城市原型（写入画像 city_archetype）")
    ap.add_argument("--save", action="store_true", help="API 确认或 --confirm 时写入画像")
    ap.add_argument("--no-save", action="store_true", help="即使 API 确认也不写画像")
    ap.add_argument("--list", action="store_true", help="列出 logs/save-profile.json 中已有画像")
    ap.add_argument("--out", "-o", default=None, help="输出 JSON 路径（默认 stdout）")
    args = ap.parse_args(argv)

    if args.list:
        data = load_profile(args.profile)
        dump_json({"ok": True, "profile_path": args.profile, "active": data.get("active"),
                   "identity": data.get("identity"),
                   "profiles": {k: {"city": v.get("city"), "save_id": v.get("save_id"),
                                    "run_id": v.get("run_id"), "synthetic": v.get("synthetic"),
                                    "revision": v.get("revision"),
                                    "economy_mode": v.get("economy_mode"), "unlock_all": v.get("unlock_all"),
                                    "confidence": v.get("confidence"), "detection_layer": v.get("detection_layer"),
                                    "city_industry": v.get("city_industry"), "aesthetic_redlines": v.get("aesthetic_redlines"),
                                    "active_region_packs": v.get("active_region_packs", []),
                                    "gameplay_mods": v.get("gameplay_mods", []),
                                    "city_archetype": v.get("city_archetype"),
                                    "updated_at": v.get("updated_at")}
                                for k, v in (data.get("profiles") or {}).items()}}, args.out)
        return 0
    if args.bridge_offline:
        state = {}
    elif args.confirm:
        state = load_json(args.input) if args.input else {}
    else:
        if args.input is None and sys.stdin.isatty():
            ap.error("需要 --input <state.json>（或 stdin JSON），或使用 --list / --confirm 更新画像")
        state = load_json(args.input)
    unlock = None if args.unlock_all is None else (args.unlock_all == "true")
    save = args.save and not args.no_save
    res = detect(state, city=args.city, confirm=args.confirm, unlock_all=unlock, profile_path=args.profile, save=save,
                 city_industry=args.industry, aesthetic_redlines=args.aesthetic_redline,
                 active_region_packs=args.region_pack, gameplay_mods=args.gameplay_mod, city_archetype=args.archetype,
                 save_id=args.save_id, run_id=args.run_id, synthetic=args.synthetic,
                 allow_legacy=args.allow_legacy, bridge_offline=args.bridge_offline,
                 revision=args.revision)
    dump_json(res, args.out)
    status = str(res.get("status") or "")
    if res.get("needs_user_confirmation") or status.startswith("IDENTITY_"):
        return 2
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
