#!/usr/bin/env python3
"""render_dashboard.py — 零重依赖（仅标准库）市长 10 秒驾驶舱生成器。

聚合：logs/save-profile.json（模式/原型/区域包/Mod）、logs/snapshot/audit_summary.json（体检总索引）、
logs/metrics/timeseries.jsonl（前馈预警 + 冷却期）、logs/snapshot/map_receipt.json（地图回执+最新 2D 审计图）、
logs/pending-decisions.json（待拍板方案对比卡），输出单文件深色高对比本地网页 logs/dashboard.html。

身份契约：画像/总索引/时序/map receipt/待拍板卡必须共享 save_id/synthetic，current 产物
（summary/map/timeseries/decisions）必须同 revision；summary 存在时可采用其当前 run_id，否则
profile-only 必须显式 --run-id，禁止 identity_ok=true 且 run_id=null。economy_mode 画像按
save_id+synthetic 跨 revision 持久复用，profile.revision 只记录最近确认，与 current revision
不同仅记录 policy/warning 不阻断（CLI revision 与 current 产物冲突仍阻断）。
离线 demo 必须有显式 synthetic:true + save_id 并显示合成数据横幅；任何缺失或身份不一致都会输出
IDENTITY_BLOCKED 错误横幅并在回执返回 ok=false，绝不静默拼绿灯；profile-only 明确输出
audit_status=MISSING 而非空绿灯。
用法：python scripts/render_dashboard.py [--out logs/dashboard.html] --save-id <id> [--run-id <id>] [--synthetic]
"""
from __future__ import annotations
import argparse, base64, html, json, sys
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (DEFAULT_MAPS_DIR, DEFAULT_PROFILE, REPO_ROOT, clean_id, dump_json, identity_of,  # noqa: E402
                     load_json, load_profile, now_iso, parse_bool, raw_identity_values, validate_identity)
import forecast_trends  # noqa: E402
import source_contract as sc  # noqa: E402

DEFAULT_SUMMARY = REPO_ROOT / "logs" / "snapshot" / "audit_summary.json"
DEFAULT_TS = REPO_ROOT / "logs" / "metrics" / "timeseries.jsonl"
DEFAULT_DECISIONS = REPO_ROOT / "logs" / "pending-decisions.json"
DEFAULT_MAP_RECEIPT = REPO_ROOT / "logs" / "snapshot" / "map_receipt.json"
DEFAULT_OUT = REPO_ROOT / "logs" / "dashboard.html"
PROFILE_REVISION_POLICY = (
    "profile_cross_revision_reuse: economy_mode 画像按 save_id+synthetic 持久复用，可跨 revision；"
    "profile.revision 只记录最近一次确认；current summary/map/timeseries/decisions 必须同 revision；"
    "profile 与 current/summary revision 不同只记录 policy/warning，不阻断；"
    "但 CLI/input revision 与当前产物冲突、或当前产物之间 revision 混合仍硬阻断。"
)


def _raw_identity_conflict_errors(obj: dict, ident: dict) -> list[str]:
    """Detect top-level vs identity nested conflicts using raw_identity_values."""
    errs: list[str] = []
    for field in ("save_id", "run_id", "synthetic", "revision"):
        raw_vals: list = []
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


def _read_json(path: str | Path | None) -> dict:
    if not path:
        return {}
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        data = load_json(str(p))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _profile_data(path: str | Path | None) -> dict:
    try:
        if path and Path(path).is_file():
            return load_profile(path)
    except Exception:
        pass
    return {"schema_version": 2, "active": None, "profiles": {}}


def _latest_map(maps_dir: str | Path) -> Path | None:
    p = Path(maps_dir)
    if not p.is_dir():
        return None
    pngs = [f for f in p.glob("*.png") if f.is_file()]
    if not pngs:
        return None
    return max(pngs, key=lambda f: f.stat().st_mtime)


def _find_map_receipt(maps_dir: str | Path, receipt_path: str | Path | None,
                      summary_path: str | Path | None = None) -> tuple[Path | None, bool]:
    """Return (receipt_path_or_None, explicitly_requested)."""
    if receipt_path not in (None, ""):
        p = Path(receipt_path)
        return (p if p.is_file() else None), True
    maps = Path(maps_dir)
    candidates = [maps / "map_receipt.json", maps.parent / "snapshot" / "map_receipt.json",
                  maps.parent / "map_receipt.json"]
    if summary_path not in (None, ""):
        candidates.append(Path(summary_path).parent / "map_receipt.json")
    try:
        if maps.resolve() == DEFAULT_MAPS_DIR.resolve():
            candidates.append(DEFAULT_MAP_RECEIPT)
    except Exception:
        pass
    for cand in candidates:
        if cand.is_file():
            return cand, False
    return None, False


def collect(*, profile_path=DEFAULT_PROFILE, summary_path=DEFAULT_SUMMARY, timeseries_path=DEFAULT_TS,
            maps_dir=DEFAULT_MAPS_DIR, decisions_path=DEFAULT_DECISIONS, map_receipt_path=None,
            save_id=None, run_id=None, synthetic=None, revision=None) -> dict:
    identity_issues: list[dict] = []
    policy_warnings: list[dict] = []

    def add_issue(code: str, source: str, message: str, field: str | None = None) -> None:
        item = {"code": code, "source": source, "message": message}
        if field:
            item["field"] = field
        identity_issues.append(item)

    req_sid = clean_id(save_id)
    req_run = clean_id(run_id)
    req_rev = clean_id(revision)
    req_syn: bool | None
    if synthetic is not None:
        req_syn = parse_bool(synthetic)
        if req_syn is None:
            add_issue("INVALID_SYNTHETIC", "cli", f"--synthetic 无法解析为布尔值: {synthetic!r}", "synthetic")
    else:
        req_syn = None

    profile_data = _profile_data(profile_path)
    profiles = profile_data.get("profiles") or {}
    profile_key = None
    active: dict = {}
    if req_sid:
        if isinstance(profiles.get(req_sid), dict):
            profile_key, active = req_sid, profiles[req_sid]
        else:
            for k, v in profiles.items():
                if isinstance(v, dict) and clean_id(v.get("save_id")) == req_sid:
                    profile_key, active = k, v
                    break
        if not active:
            if Path(profile_path).is_file():
                add_issue("PROFILE_NOT_FOUND", "profile", f"画像文件中找不到 save_id={req_sid!r}")
    else:
        active_key = profile_data.get("active")
        if active_key and isinstance(profiles.get(active_key), dict):
            profile_key, active = active_key, profiles[active_key]
        elif profiles:
            add_issue("PROFILE_ACTIVE_MISSING", "profile", "画像 active 为空但存在 profiles，无法确定当前存档身份")

    # Profile is persistent save_id metadata: validate save_id + explicit synthetic only.
    # A new run_id must NOT conflict with the profile's last run_id.
    profile_city = active.get("city") or profile_data.get("city") if active else None
    if isinstance(profile_city, dict):
        profile_city = profile_city.get("name")
    profile_ident = identity_of(active, city=profile_city if isinstance(profile_city, str) else None) \
        if active else {"city": None, "save_id": None, "run_id": None, "synthetic": None, "revision": None}
    profile_save = clean_id(profile_ident.get("save_id"))
    profile_syn = parse_bool(profile_ident.get("synthetic"))
    profile_rev = clean_id(profile_ident.get("revision"))
    if active:
        profile_conflicts = _raw_identity_conflict_errors(active, profile_ident)
        if profile_conflicts:
            add_issue("PROFILE_IDENTITY_MISMATCH", "profile",
                      f"profile 顶层/identity 身份冲突: {'; '.join(profile_conflicts)}")
        if not profile_save:
            add_issue("PROFILE_IDENTITY_UNKNOWN", "profile", "画像缺少 save_id，身份不明", "save_id")
        if profile_syn is None:
            add_issue("PROFILE_IDENTITY_UNKNOWN", "profile",
                      "画像缺少或非法的 explicit synthetic 标记（必须为 true/false）", "synthetic")
        if req_sid and profile_save and profile_save != req_sid:
            add_issue("PROFILE_IDENTITY_MISMATCH", "profile",
                      f"profile 的 save_id={profile_save!r} 与当前期望 {req_sid!r} 不一致", "save_id")
        if req_syn is not None and profile_syn is not None and req_syn != profile_syn:
            add_issue("PROFILE_IDENTITY_MISMATCH", "profile",
                      f"profile 的 synthetic={profile_syn!r} 与当前期望 {req_syn!r} 不一致", "synthetic")
    expected: dict = {
        "save_id": req_sid or profile_save,
        "run_id": req_run,
        "synthetic": req_syn if req_syn is not None else profile_syn,
        "revision": req_rev,
        "city": profile_ident.get("city"),
    }
    observed_synthetic: list[bool] = []
    if expected.get("synthetic") is True:
        observed_synthetic.append(True)
    if expected.get("save_id") is None:
        add_issue("MISSING_SAVE_ID", "identity",
                  "未能解析期望 save_id（CLI 与画像均缺失/为空），禁止 identity_ok=true 或放行")
    if expected.get("synthetic") is None:
        add_issue("MISSING_SYNTHETIC", "identity",
                  "未能解析期望 synthetic（画像/CLI 缺失或非法），禁止 identity_ok=true 或放行")

    summary = _read_json(summary_path)
    summary_exists = bool(summary)
    profile_only = not summary_exists

    def check_artifact(obj: dict, source: str, prefix: str, *, adopt_run: bool = False,
                       require_run: bool = True) -> tuple[dict, bool]:
        ident = identity_of(obj)
        missing = validate_identity(ident, require_run_id=require_run, require_synthetic=True)
        if missing:
            add_issue(f"{prefix}_IDENTITY_UNKNOWN", source,
                      f"{source} 身份不明，缺少字段: {','.join(missing)}")
        ok = not missing
        for field in ("save_id", "run_id", "synthetic", "revision"):
            ident_val = ident.get(field)
            for label, raw_val in raw_identity_values(obj, field):
                if field == "synthetic":
                    val = parse_bool(raw_val)
                    if val is None:
                        add_issue("INVALID_SYNTHETIC", source,
                                  f"{source} {label} synthetic={raw_val!r} 不是明确布尔值", "synthetic")
                        ok = False
                        continue
                else:
                    val = clean_id(raw_val)
                if val is not None and (ident_val is None or val != ident_val):
                    code = f"{prefix}_REVISION_MISMATCH" if field == "revision" else f"{prefix}_IDENTITY_MISMATCH"
                    add_issue(code, source,
                              f"{source} 顶层/identity 的 {field} 冲突: {label}={val!r} != {ident_val!r}", field)
                    ok = False
        for field in ("save_id", "run_id", "synthetic"):
            if field == "run_id" and not require_run:
                continue
            val = ident.get(field)
            if val is None:
                ok = False
                continue
            if field == "synthetic":
                observed_synthetic.append(bool(val))
            exp = expected.get(field)
            if exp is None:
                if field == "run_id" and adopt_run:
                    expected[field] = val
                else:
                    add_issue(f"{source.upper()}_IDENTITY_MISMATCH", source,
                              f"期望 {field} 未解析，无法核对 {source} 的 {field}={val!r}", field)
                    ok = False
            elif exp != val:
                add_issue(f"{source.upper()}_IDENTITY_MISMATCH", source,
                          f"{source} 的 {field}={val!r} 与当前期望 {exp!r} 不一致", field)
                ok = False
        return ident, bool(ok)

    def check_revision(ident: dict, source: str, prefix: str, *, adopt: bool = False) -> bool:
        srev = ident.get("revision")
        exp = expected.get("revision")
        if exp is None:
            if srev is not None and adopt:
                expected["revision"] = srev
            return True
        if srev is None:
            add_issue(f"{prefix}_REVISION_MISMATCH", source,
                      f"{source} 缺少 revision，无法证明与当前 revision={exp!r} 一致（旧产物拒绝接力）", "revision")
            return False
        if srev != exp:
            add_issue(f"{prefix}_REVISION_MISMATCH", source,
                      f"{source} 的 revision={srev!r} 与当前期望 {exp!r} 不一致（同 save 新 revision 旧产物拒绝）",
                      "revision")
            return False
        return True

    # summary identity (current run + revision receipt)
    summary_ident: dict = {"city": None, "save_id": None, "run_id": None, "synthetic": None, "revision": None}
    summary_ok = True
    summary_rev: str | None = None
    if summary_exists:
        if not active:
            add_issue("PROFILE_IDENTITY_UNKNOWN", "profile",
                      "存在 audit_summary 但画像没有 active 存档身份，无法核对 save_id/run_id/synthetic")
        summary_ident, summary_ok = check_artifact(summary, "summary", "SUMMARY", adopt_run=True)
        summary_rev = clean_id(summary_ident.get("revision"))
        if summary_ident.get("city") and not expected.get("city"):
            expected["city"] = summary_ident["city"]
    # Profile is persistent economy_mode metadata: only summary may lend its current
    # run_id; profile-only (no summary) requires an explicit CLI --run-id.
    if expected.get("run_id") is None:
        add_issue("MISSING_RUN_ID", "identity",
                  "未能解析当前 run_id：summary 存在可采用其 run_id，否则必须显式提供 --run-id；"
                  "禁止 identity_ok=true 且 run_id=null", "run_id")

    # map receipt + map file
    receipt_path, explicit_receipt = _find_map_receipt(maps_dir, map_receipt_path, summary_path)
    receipt: dict = {}
    receipt_ident: dict = {}
    receipt_rev: str | None = None
    map_ok = True
    map_error = None
    if receipt_path is not None and receipt_path.is_file():
        receipt = _read_json(receipt_path)
        receipt_ident, r_ok = check_artifact(receipt, "map_receipt", "MAP_RECEIPT", adopt_run=False)
        receipt_rev = clean_id(receipt_ident.get("revision"))
        map_ok = bool(r_ok and receipt.get("ok") is not False)
        if (receipt.get("renderer") == "cs2_carto_citymap"
                or ("map_source" in receipt and receipt["map_source"] != "snapshot")):
            map_ok = False
            map_error = "地图来源未经核实，请从当前输入快照重新出图"
            add_issue("MAP_RECEIPT_SOURCE_UNVERIFIED", "map_receipt", map_error)
        elif receipt.get("ok") is False:
            map_error = "地图回执 ok=false"
    else:
        pngs = [f for f in Path(maps_dir).glob("*.png") if f.is_file()] if Path(maps_dir).is_dir() else []
        if pngs:
            map_ok = False
            map_error = "存在地图图片但缺少 map_receipt.json，身份不明，已拒绝嵌入"
            add_issue("MAP_RECEIPT_IDENTITY_UNKNOWN", "map_receipt",
                      "存在地图图片但缺少 map_receipt.json，无法核对 save_id/run_id/synthetic/revision")
        elif explicit_receipt:
            map_ok = False
            map_error = "指定地图回执不存在"
            add_issue("MAP_RECEIPT_IDENTITY_UNKNOWN", "map_receipt", "指定 map_receipt 文件不存在，身份不明")

    # decisions identity (validate when cards exist)
    decisions_data = _read_json(decisions_path)
    cards = decisions_data.get("cards") if isinstance(decisions_data.get("cards"), list) else []
    decisions_ok = True
    decisions_error = None
    d_ident: dict = {"city": None, "save_id": None, "run_id": None, "synthetic": None, "revision": None}
    drev: str | None = None
    if cards:
        d_ident, decisions_ok = check_artifact(
            decisions_data, "decisions", "DECISIONS", adopt_run=False)
        drev = clean_id(d_ident.get("revision"))

    # Current artifacts (summary/map/decisions/timeseries) share one current revision.
    # Profile revision records the latest confirmation only; it is not the current
    # revision and a profile-vs-current difference is warning/policy, never a block.
    canonical_rev = req_rev
    if canonical_rev is None:
        for cand in (summary_rev if summary_exists and summary_ok else None,
                     receipt_rev if receipt and map_ok else None,
                     drev if cards and decisions_ok else None):
            if cand is not None:
                canonical_rev = cand
                break

    # Several runs can contribute history for the same save, synthetic flag and
    # current revision. Historical rows cannot establish the current revision.
    series: list[dict] = []
    ts = Path(timeseries_path)
    ts_total = 0
    ts_missing = 0
    ts_mismatch = 0
    ts_malformed = 0
    ts_revision_mismatch = 0
    ts_filtered_other_run = 0
    ts_run_ids: set[str] = set()
    if ts.is_file():
        for line in ts.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            ts_total += 1
            try:
                obj = json.loads(line)
            except Exception:
                ts_malformed += 1
                continue
            if not isinstance(obj, dict):
                ts_malformed += 1
                continue
            ident = identity_of(obj)
            missing = validate_identity(ident, require_revision=True)
            if missing:
                ts_missing += 1
                continue
            raw_conflicts = _raw_identity_conflict_errors(obj, ident)
            if raw_conflicts:
                if any("invalid synthetic" in msg for msg in raw_conflicts):
                    ts_missing += 1
                else:
                    ts_mismatch += 1
                continue
            if (expected.get("save_id") is None or ident.get("save_id") != expected.get("save_id")
                    or expected.get("synthetic") is None
                    or ident.get("synthetic") != expected.get("synthetic")):
                ts_mismatch += 1
                continue
            if canonical_rev is None:
                continue
            if ident.get("revision") != canonical_rev:
                ts_revision_mismatch += 1
                continue
            if ident.get("run_id"):
                ts_run_ids.add(str(ident["run_id"]))
            series.append(obj)
    if ts_total and canonical_rev is None:
        add_issue("TIMESERIES_CURRENT_REVISION_UNKNOWN", "timeseries",
                  "缺少当前 revision，无法核对时序归属，请提供 --revision 或身份一致的当前产物", "revision")
    if ts_missing:
        add_issue("TIMESERIES_IDENTITY_UNKNOWN", "timeseries",
                  f"{ts_missing} 行时序缺少 save_id/run_id/synthetic/revision（或含非法 synthetic），已拒绝参与并阻断")
    if ts_mismatch:
        add_issue("TIMESERIES_IDENTITY_MISMATCH", "timeseries",
                  f"{ts_mismatch} 行时序与当前 save_id/synthetic 不一致（外来或冲突行），已拒绝参与并阻断")
    if ts_revision_mismatch:
        add_issue("TIMESERIES_REVISION_MISMATCH", "timeseries",
                  f"{ts_revision_mismatch} 行时序 revision 与当前不一致，已拒绝参与并阻断")
    if ts_malformed:
        add_issue("TIMESERIES_MALFORMED", "timeseries",
                  f"{ts_malformed} 行时序不是合法 JSON 对象，已拒绝参与并阻断")

    # Current product revision consistency pass (summary/map/decisions/timeseries).
    # CLI --revision conflict with current artifacts remains a hard block.
    if canonical_rev is not None:
        if summary_exists and summary_rev != canonical_rev:
            if summary_rev is None:
                add_issue("SUMMARY_REVISION_MISMATCH", "summary",
                          f"summary 缺少 revision，无法证明与当前 revision={canonical_rev!r} 一致（旧 audit 拒绝接力）",
                          "revision")
            else:
                add_issue("SUMMARY_REVISION_MISMATCH", "summary",
                          f"summary 的 revision={summary_rev!r} 与当前期望 {canonical_rev!r} 不一致"
                          "（同 save 新 revision 旧产物拒绝）", "revision")
            summary_ok = False
        if receipt:
            if receipt_rev is None:
                add_issue("MAP_RECEIPT_REVISION_MISMATCH", "map_receipt",
                          f"map_receipt 缺少 revision，无法证明与当前 revision={canonical_rev!r} 一致（旧产物拒绝接力）",
                          "revision")
                map_ok = False
            elif receipt_rev != canonical_rev:
                add_issue("MAP_RECEIPT_REVISION_MISMATCH", "map_receipt",
                          f"map_receipt 的 revision={receipt_rev!r} 与当前期望 {canonical_rev!r} 不一致"
                          "（同 save 新 revision 旧产物拒绝）", "revision")
                map_ok = False
        if cards and d_ident:
            if drev is None:
                add_issue("DECISIONS_REVISION_MISMATCH", "decisions",
                          f"decisions 缺少 revision，无法证明与当前 revision={canonical_rev!r} 一致（旧产物拒绝接力）",
                          "revision")
                decisions_ok = False
            elif drev != canonical_rev:
                add_issue("DECISIONS_REVISION_MISMATCH", "decisions",
                          f"decisions 的 revision={drev!r} 与当前期望 {canonical_rev!r} 不一致", "revision")
                decisions_ok = False
    if cards and not decisions_ok:
        decisions_error = "待拍板卡身份不明或与当前存档/运行/revision 不一致，已拒绝展示"
        cards = []
    expected["revision"] = canonical_rev

    # Profile revision difference is warning/policy only (never IDENTITY_BLOCKED).
    profile_revision_warning: str | None = None
    compare_rev = summary_rev if (summary_exists and summary_rev is not None) else canonical_rev
    if profile_rev is not None and compare_rev is not None and profile_rev != compare_rev:
        profile_revision_warning = (
            f"PROFILE_REVISION_DIFFERS: profile.revision={profile_rev!r} "
            f"current={compare_rev!r} (allowed: economy_mode profile reuses across revisions)"
        )
        policy_warnings.append({
            "code": "PROFILE_REVISION_DIFFERS",
            "source": "profile",
            "profile_revision": profile_rev,
            "current_revision": compare_rev,
            "message": profile_revision_warning,
        })

    # Final canonical identity
    identity = {
        "city": expected.get("city"),
        "save_id": expected.get("save_id"),
        "run_id": expected.get("run_id"),
        "synthetic": expected.get("synthetic"),
        "revision": expected.get("revision"),
    }
    # If any artifact identity failed to match, do not attach a mismatched map.
    map_issue = any(i.get("source") == "map_receipt" for i in identity_issues)
    map_info = None
    if receipt and map_ok and not map_issue:
        raw_mp = receipt.get("map_path")
        mp: Path | None = None
        if raw_mp:
            cand1 = Path(str(raw_mp))
            if cand1.is_file():
                mp = cand1
            else:
                cand2 = Path(maps_dir) / Path(str(raw_mp)).name
                if cand2.is_file():
                    mp = cand2
        if mp is None:
            if not raw_mp:
                map_error = "地图回执缺少 map_path，无法核对对应地图文件"
            else:
                map_error = "地图回执引用的地图文件不存在，身份不明，已拒绝嵌入"
            add_issue("MAP_RECEIPT_FILE_MISSING", "map_receipt", map_error)
        if mp is not None:
            raw = mp.read_bytes()
            receipt_meta = {"save_id": receipt.get("save_id"), "run_id": receipt.get("run_id"),
                            "synthetic": receipt.get("synthetic")}
            if receipt.get("revision") is not None:
                receipt_meta["revision"] = receipt.get("revision")
            map_info = {"name": mp.name, "bytes": len(raw),
                        "data_uri": "data:image/png;base64," + base64.b64encode(raw).decode("ascii"),
                        "receipt": receipt_meta}
    if map_info is None and not map_error and any(i.get("source") == "map_receipt" for i in identity_issues):
        first = next(i for i in identity_issues if i.get("source") == "map_receipt")
        map_error = first.get("message")

    synthetic_banner = bool(expected.get("synthetic") is True or any(observed_synthetic))
    identity_ok = bool(len(identity_issues) == 0
                       and expected.get("save_id") is not None
                       and expected.get("synthetic") is not None
                       and expected.get("run_id") is not None)
    if identity_ok:
        # Prefer the decision recorded for this audit run to the persistent profile.
        mode = summary.get("mode") if summary_ok and not summary.get("needs_user_confirmation") else None
        if mode not in ("finite", "unlimited"):
            mode = active.get("economy_mode")
        fc = forecast_trends.forecast(series, save_id=expected["save_id"], synthetic=expected["synthetic"],
                                      revision=canonical_rev, strict_identity=True, mode=mode)
    else:
        fc = forecast_trends.identity_blocked([issue["code"] for issue in identity_issues],
                                              revision=canonical_rev)
    pipeline_val = summary.get("pipeline_ok") if isinstance(summary, dict) else None
    city_health_val = summary.get("city_health_ok") if isinstance(summary, dict) else None
    build_val = summary.get("build_allowed") if isinstance(summary, dict) else None
    gap_fill_val = summary.get("gap_fill_allowed") if isinstance(summary, dict) else None
    if not identity_ok:
        city_health_val = False
        build_val = False
        gap_fill_val = False
    audit_status = "PRESENT" if summary_exists else "MISSING"
    identity_status = "OK" if identity_ok else "BLOCKED"
    return {
        "generated_at": now_iso(),
        "source_profile_path": str(profile_path),
        "profile": active or {},
        "profile_key": profile_key,
        "summary": summary,
        "forecasts": fc,
        "timeseries_samples": fc["samples"],
        "timeseries_total_lines": ts_total,
        "timeseries_filtered_other_run": ts_filtered_other_run,
        "timeseries_run_ids": sorted(ts_run_ids) if identity_ok else [],
        "run_id_filter_applied": False,
        "map": map_info,
        "map_receipt": receipt if receipt else None,
        "map_identity_error": map_error,
        "decisions": cards,
        "decisions_identity_error": decisions_error,
        "matrix": sc.matrix_summary(),
        "identity": identity,
        "save_id": identity.get("save_id"),
        "run_id": identity.get("run_id"),
        "synthetic": identity.get("synthetic"),
        "revision": identity.get("revision"),
        "synthetic_banner": synthetic_banner,
        "identity_ok": identity_ok,
        "identity_status": identity_status,
        "identity_issues": identity_issues,
        "identity_errors": identity_issues,
        "profile_only": profile_only,
        "audit_present": summary_exists,
        "audit_missing": not summary_exists,
        "audit_status": audit_status,
        "profile_revision_policy": PROFILE_REVISION_POLICY,
        "profile_revision": profile_rev,
        "current_revision": canonical_rev,
        "profile_revision_warning": profile_revision_warning,
        "policy_warnings": policy_warnings,
        "pipeline_ok": pipeline_val,
        "city_health_ok": city_health_val,
        "build_allowed": build_val,
        "gap_fill_allowed": gap_fill_val,
    }


def _e(v) -> str:
    return html.escape(str(v if v is not None else ""))


GREEN_STATUSES = {"OK", "PASS", "SUCCESS", "PROFILE_CONFIRMED", "SOURCE_DIRECT", "MANUAL_CONFIRMED",
                  "BRIDGE_OBSERVED"}
WARN_TOKENS = ("BOOTSTRAP", "UNOBSERVABLE", "NEEDS_CONFIRMATION", "NEEDS_MODE_CONFIRMATION", "IN_COOLDOWN",
               "WARNING", "NO_DATA", "NOT_RUN", "WATCH", "MANUAL_ABNORMAL", "TOLERATED")
BAD_TOKENS = ("ERROR", "SCHEMA_ERROR", "BLOCKED", "IDENTITY", "BREACHED", "CRITICAL",
              "T1_REDLINE", "ISSUES", "FAIL")


def _status_cls(status: str, ok_flag=None) -> str:
    up = str(status or "").upper()
    if up in GREEN_STATUSES:
        return "ok"
    if any(tok in up for tok in BAD_TOKENS):
        return "bad"
    if any(tok in up for tok in WARN_TOKENS):
        return "warn"
    if ok_flag is True:
        return "ok"
    if ok_flag is False:
        return "bad"
    return "warn"


def _bool_badge(val) -> str:
    if val is True:
        return "<span class='badge ok'>true</span>"
    if val is False:
        return "<span class='badge bad'>false</span>"
    return "<span class='badge muted'>—</span>"


def render_html(ctx: dict) -> str:
    p = ctx.get("profile") or {}
    ident = ctx.get("identity") or {}
    id_ok = bool(ctx.get("identity_ok", True))
    issues = ctx.get("identity_issues") or []
    synth_banner = bool(ctx.get("synthetic_banner"))
    synthetic_val = ctx.get("synthetic", ident.get("synthetic"))
    summary = ctx.get("summary") or {}
    fc = ctx.get("forecasts") or {}
    forecasts = fc.get("forecasts") or []
    cooldowns = fc.get("cooldowns") or []
    map_info = ctx.get("map")
    map_error = ctx.get("map_identity_error")
    decisions_error = ctx.get("decisions_identity_error")
    cards = ctx.get("decisions") or []
    matrix = ctx.get("matrix") or {}
    mode = p.get("economy_mode") or "未锁定"
    mode_cls = "ok" if mode in ("finite", "unlimited") else "warn"

    def badge(text, cls):
        return f'<span class="badge {cls}">{_e(text)}</span>'

    banners = []
    if synth_banner:
        banners.append(
            "<div class='banner synth'><b>SYNTHETIC_DEMO · 离线合成演示数据</b> — "
            "非实机存档，不得作为真实城市健康或施工放行依据；"
            f"save_id=<code>{_e(ident.get('save_id'))}</code> · "
            f"run_id=<code>{_e(ident.get('run_id'))}</code></div>")
    if not id_ok:
        lis = "".join(
            f"<li><code>{_e(i.get('code'))}</code> [{_e(i.get('source'))}] {_e(i.get('message'))}</li>"
            for i in issues if isinstance(i, dict))
        banners.append(
            "<div class='banner bad'><b>IDENTITY_BLOCKED · 身份不明/身份不一致</b> — "
            "禁止静默拼接绿灯，以下数据未通过 save_id/run_id/synthetic 一致性校验："
            f"<ul>{lis}</ul></div>")
    rev_warning = ctx.get("profile_revision_warning")
    if rev_warning:
        banners.append(
            "<div class='banner'><b>PROFILE_REVISION_POLICY · 画像跨 revision 复用告警</b> — "
            f"{_e(rev_warning)}（仅警告，不阻断身份）</div>")
    audit_status = ctx.get("audit_status") or ("PRESENT" if summary else "MISSING")
    identity_status = ctx.get("identity_status") or ("OK" if id_ok else "BLOCKED")
    if not summary:
        banners.append(
            "<div class='banner'><b>AUDIT_MISSING · profile-only</b> — "
            "尚未生成 audit_summary.json：仅画像/CLI 身份解析，未进行体检；不是健康绿灯或施工放行依据。</div>")
    banner_html = "".join(banners)

    # profile card
    nature = ("离线合成 (synthetic=true)" if synthetic_val is True else
              ("实机 (synthetic=false)" if synthetic_val is False else "未知/未绑定"))
    unlock_all = p.get("unlock_all")
    unlock_label = "是" if unlock_all is True else ("否" if unlock_all is False else "未确认")
    prof_rows = [
        ("城市/存档名（仅展示）", _e(p.get("city") or ident.get("city") or "未设置")),
        ("存档 ID (save_id)", _e(p.get("save_id") or ident.get("save_id") or "未绑定")),
        ("运行 ID (run_id)", _e(ident.get("run_id") or p.get("run_id") or "未绑定")),
        ("存档修订 (revision)", _e(ident.get("revision") or "未提供")),
        ("身份校验状态", badge(identity_status, "ok" if id_ok else "bad")),
        ("体检状态", badge(audit_status, "ok" if summary else "warn")),
        ("数据性质", badge(nature, "warn" if synthetic_val is True else ("info" if synthetic_val is False else "bad"))),
        ("经济模式", badge(mode, mode_cls)),
        ("全解锁", badge(unlock_label, "muted" if isinstance(unlock_all, bool) else "warn")),
        ("城市原型", _e(p.get("city_archetype") or "未设置")),
        ("主导产业", _e(p.get("city_industry") or "未指定")),
        ("区域包", _e(", ".join(p.get("active_region_packs") or []) or "无")),
        ("玩法 Mod", _e(", ".join(p.get("gameplay_mods") or []) or "无")),
        ("美学红线", _e("；".join(p.get("aesthetic_redlines") or []) or "无")),
        ("画像更新时间", _e(p.get("updated_at") or "—")),
    ]
    prof_html = "".join(f"<div class='kv'><span>{_e(k)}</span><b>{v}</b></div>" for k, v in prof_rows)

    # audit summary
    steps = summary.get("steps") if isinstance(summary.get("steps"), dict) else {}
    if not summary:
        audit_html = (
            "<div class='gates'>"
            f"<span>身份状态 {badge(identity_status, 'ok' if id_ok else 'bad')}</span>"
            f"<span>audit_status {badge('AUDIT_MISSING', 'warn')}</span>"
            f"<span>pipeline_ok {_bool_badge(None)}</span>"
            f"<span>city_health_ok {_bool_badge(None)}</span>"
            f"<span>build_allowed {_bool_badge(None)}</span>"
            f"<span>gap_fill_allowed {_bool_badge(None)}</span>"
            "</div>"
            "<p class='note'><b>AUDIT_MISSING · profile-only</b> — 尚无 audit_summary.json，"
            "仅解析了画像或 CLI 身份。全城健康待评估，已批工单按其适用条件核验。</p>"
        )
    else:
        if id_ok:
            gate_html = (
                "<div class='gates'>"
                f"<span>pipeline_ok {_bool_badge(summary.get('pipeline_ok'))}</span>"
                f"<span>city_health_ok {_bool_badge(summary.get('city_health_ok'))}</span>"
                f"<span>build_allowed {_bool_badge(summary.get('build_allowed'))}</span>"
                f"<span>gap_fill_allowed {_bool_badge(summary.get('gap_fill_allowed'))}</span>"
                f"<span>ok {_bool_badge(summary.get('ok'))}</span>"
                f"<span>全城体检 {badge(summary.get('status') or '—', _status_cls(summary.get('status'), summary.get('ok')))}</span>"
                "</div>")
        else:
            gate_html = ("<div class='gates'>" + badge("IDENTITY_BLOCKED · 体检门禁暂不可信", "bad")
                         + "<span class='muted'>身份不一致/不明时不得展示绿灯门禁</span></div>")
        if id_ok and summary.get("build_scope") == "LIFELINES_FIRST":
            missing = "、".join(str(r) for r in summary.get("bootstrap_requirements") or [])
            gate_html += "<p class='note'>" + badge("首期生命线缺口", "warn") + _e(f" {missing}。按工单核对实际依赖。") + "</p>"
        if id_ok and summary.get("gap_fill_allowed") is True:
            kinds = "、".join(dict.fromkeys(f for item in summary["gap_fill"] for f in item["facilities"]))
            gate_html += ("<p class='note'>" + badge("补缺候选", "warn")
                          + _e(f" {kinds}。逐单批准并核当前影响。") + "</p>")
        if id_ok and summary.get("traffic_fix_allowed") is True:
            fixes = "；".join(f"{item['code']}（{item['direction']}）" for item in summary["traffic_fix"])
            gate_html += ("<p class='note'>" + badge("治堵候选", "warn")
                          + _e(f" {fixes}。由市长点名，按工单核当前影响。") + "</p>")
        if id_ok and (summary.get("gap_fill_allowed") is True or summary.get("traffic_fix_allowed") is True):
            deferred = "；".join(f"{item['code']}（{item['reason']}）" for item in summary["gap_fill_deferred"])
            if deferred:
                gate_html += "<p class='note'>暂缓：" + _e(deferred) + "</p>"
        if id_ok and (diagnostics := summary.get("gap_fill_diagnostics")):
            gate_html += "<p class='note'>补缺与治堵诊断：" + _e("；".join(map(str, diagnostics))) + "</p>"
        blockers = summary.get("build_blockers") or []
        if blockers:
            gate_html += "<p class='note'>全城体检诊断：" + _e(", ".join(str(b) for b in blockers)) + "</p>"
        rows = []
        for name, st in steps.items():
            if not isinstance(st, dict):
                rows.append(f"<tr><td>{_e(name)}</td><td colspan='4'>{_e(st)}</td></tr>")
                continue
            status = st.get("status") or ("OK" if st.get("ok") else "CHECK")
            cls = _status_cls(status, st.get("ok")) if id_ok else "bad"
            unobs = st.get("unobservable_count", len(st.get("observability") or []))
            issue_txt = st.get("issues_total", st.get("priorities_total", ""))
            rows.append(
                "<tr>"
                f"<td>{_e(name)}</td><td>{badge(status, cls)}</td>"
                f"<td>{_e(issue_txt if issue_txt is not None else '—')}</td>"
                f"<td>{_e(unobs)}</td><td>{_e(st.get('duration_ms', ''))}{' ms' if st.get('duration_ms') is not None else ''}</td>"
                "</tr>"
            )
        audit_html = (
            f"<p class='muted'>套餐 <b>{_e(summary.get('profile', '—'))}</b> · 模式 <b>{_e(summary.get('mode', '—'))}</b> · "
            f"生成 {_e(summary.get('generated_at', '—'))} · save_id <b>{_e(summary.get('save_id', '—'))}</b> · "
            f"run_id <b>{_e(summary.get('run_id', '—'))}</b> · synthetic <b>{_e(summary.get('synthetic', '—'))}</b> · "
            f"revision <b>{_e(summary.get('revision', '—'))}</b></p>"
            + gate_html +
            "<table><thead><tr><th>步骤</th><th>状态</th><th>问题/优先级</th><th>盲区项</th><th>耗时</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
            f"<p class='note'>盲区 <code>{sc.UNOBSERVABLE}</code> 保留为未核。按工单实际需要核对对应面板。</p>"
        )

    # alerts / forecasts
    frows = []
    for x in forecasts[:12]:
        sev = x.get("severity", "ok")
        cls = {"breached": "bad", "critical": "bad", "warning": "warn", "watch": "muted", "ok": "ok"}.get(sev, "muted")
        st = x.get("status", "OK")
        st_cls = "warn" if st == "IN_COOLDOWN" else ("bad" if st == "T1_REDLINE_OVERRIDE" else ("ok" if st == "OK" else "muted"))
        tte = x.get("time_to_breach_steps")
        limit = x.get("limit")
        threshold = "—" if limit is None else f"{limit} ({x.get('direction')})"
        frows.append(
            "<tr>"
            f"<td>{_e(x.get('metric'))}</td><td>{_e(x.get('current'))}</td><td>{_e(x.get('slope_per_step'))}</td>"
            f"<td>{_e(threshold)}</td><td>{_e('—' if tte is None else tte)}</td>"
            f"<td>{badge(sev, cls)}</td><td>{badge(st, st_cls)}</td>"
            "</tr>"
        )
    if forecasts:
        alerts_html = ("<table><thead><tr><th>指标</th><th>当前</th><th>斜率/步</th><th>阈值</th><th>击穿倒计时</th><th>严重度</th><th>冷却/红线</th></tr></thead>"
                       f"<tbody>{''.join(frows)}</tbody></table>")
    else:
        alerts_html = "<p class='muted'>暂无通过当前存档身份和 revision 校验的时序预测。</p>"
    if cooldowns:
        alerts_html += "<h4>生效中的干预冷却期</h4><ul>" + "".join(
            f"<li>{_e(c.get('name') or c.get('type'))} · {_e(c.get('category'))} · 冷却 {_e(c.get('cooldown_months'))} 月，"
            f"已过 {_e(c.get('elapsed_steps'))}，剩余 {_e(c.get('remaining_steps'))} 月 · "
            f"作用域 {_e(', '.join(c.get('affected_metrics') or []) or '未映射（不全局冻结）')} "
            f"{badge('IN_COOLDOWN', 'warn')}</li>"
            for c in cooldowns) + "</ul>"
    alerts_html = (f"<p class='muted'>当前身份时序样本 {ctx.get('timeseries_samples', 0)} 条"
                   f"（文件总行 {ctx.get('timeseries_total_lines', ctx.get('timeseries_samples', 0))} 条）"
                   f" · 预测状态 {badge(fc.get('status', 'NO_DATA'), _status_cls(fc.get('status'), fc.get('ok')))}</p>"
                   + alerts_html)

    # map
    if map_info:
        map_html = (f"<p class='muted'>最新 2D 审计图：{_e(map_info['name'])}（{map_info['bytes']//1024} KB，已内嵌单文件）"
                    f" · 回执身份 save_id={_e((map_info.get('receipt') or {}).get('save_id'))} "
                    f"run_id={_e((map_info.get('receipt') or {}).get('run_id'))} "
                    f"synthetic={_e((map_info.get('receipt') or {}).get('synthetic'))}</p>"
                    f"<img class='map' src='{map_info['data_uri']}' alt='2D planning audit map'>")
    elif map_error:
        map_html = (f"<p class='note bad-note'>地图回执身份不明/不一致：{_e(map_error)} — "
                    "已拒绝嵌入旧图；请用匹配 save_id/run_id/synthetic 重新出图并生成回执。</p>")
    else:
        map_html = "<p class='muted'>logs/maps/ 尚无匹配身份的 2D 审计图回执。授权 carto-visual-inspector 出图后刷新驾驶舱。</p>"

    # decision cards
    card_html = []
    for c in cards:
        opts = c.get("options") or []
        opt_html = "".join(
            "<div class='opt'>"
            f"<h4>{_e(o.get('name'))}</h4>"
            f"<p><b>优点</b>：{_e(o.get('pros'))}</p>"
            f"<p><b>代价/风险</b>：{_e(o.get('cons'))}</p>"
            f"<p><b>量化影响</b>：{_e(o.get('impact'))}</p>"
            "</div>" for o in opts if isinstance(o, dict))
        card_html.append(
            "<div class='card decision'>"
            f"<h3>{_e(c.get('title'))} {badge(c.get('status', '待拍板'), 'warn')}</h3>"
            f"<p class='muted'>{_e(c.get('context', ''))}</p>"
            f"<div class='opts'>{opt_html}</div>"
            f"<p class='note'><b>建议</b>：{_e(c.get('recommendation', '请人类市长拍板'))}</p>"
            "</div>"
        )
    if decisions_error:
        decision_html = f"<p class='note bad-note'>{_e(decisions_error)}</p>"
    else:
        decision_html = "".join(card_html) if card_html else "<p class='muted'>暂无待拍板方案对比卡。</p>"

    matrix_html = (f"<span class='badge ok'>源码直读 {matrix.get('source_direct', 0)}</span> "
                   f"<span class='badge info'>间接推算 {matrix.get('derived', 0)}</span> "
                   f"<span class='badge warn'>盲区/人工盯面板 {matrix.get('blind', 0)}</span> "
                   f"<span class='muted'>共 {matrix.get('total', 0)} 项</span>")

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CS2-SeaRoc 市长驾驶舱 · {_e(ctx.get('generated_at'))}</title>
<style>
:root {{ --bg:#0b0f14; --panel:#121922; --panel2:#18222e; --text:#f2f6fb; --muted:#9fb0c3; --line:#2a3948;
  --accent:#4cc9f0; --ok:#3ddc97; --warn:#ffb703; --bad:#ff5d73; --info:#8ecae6; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; padding:20px; background:var(--bg); color:var(--text); font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif; line-height:1.45; }}
h1 {{ margin:0 0 4px; font-size:24px; }} h2 {{ font-size:17px; margin:0 0 10px; color:var(--accent); }}
h3 {{ font-size:15px; margin:0 0 8px; }} h4 {{ margin:6px 0; font-size:13px; color:#cfe8ff; }}
.top {{ display:flex; flex-wrap:wrap; gap:12px; justify-content:space-between; align-items:flex-end; margin-bottom:14px; }}
.muted {{ color:var(--muted); font-size:13px; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(360px,1fr)); gap:14px; }}
.card {{ background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:14px 16px; box-shadow:0 2px 10px rgba(0,0,0,.35); }}
.kv {{ display:flex; justify-content:space-between; gap:12px; border-bottom:1px dashed var(--line); padding:5px 0; font-size:13px; }}
.kv span {{ color:var(--muted); }} .kv b {{ text-align:right; font-weight:600; }}
.badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:12px; font-weight:700; border:1px solid transparent; }}
.badge.ok {{ background:rgba(61,220,151,.15); color:var(--ok); border-color:rgba(61,220,151,.4); }}
.badge.warn {{ background:rgba(255,183,3,.15); color:var(--warn); border-color:rgba(255,183,3,.4); }}
.badge.bad {{ background:rgba(255,93,115,.15); color:var(--bad); border-color:rgba(255,93,115,.4); }}
.badge.info {{ background:rgba(142,202,230,.15); color:var(--info); border-color:rgba(142,202,230,.4); }}
.badge.muted {{ background:rgba(159,176,195,.15); color:var(--muted); border-color:rgba(159,176,195,.4); }}
.banner {{ padding:10px 14px; border-radius:10px; margin-bottom:12px; font-size:13px; border:1px solid var(--warn); background:rgba(255,183,3,.12); color:#ffe6a8; }}
.banner.synth {{ border-color:var(--warn); }}
.banner.bad {{ border-color:var(--bad); background:rgba(255,93,115,.14); color:#ffd4da; }}
.banner ul {{ margin:6px 0 0 18px; padding:0; }}
.gates {{ display:flex; flex-wrap:wrap; gap:10px; margin:6px 0 8px; font-size:12.5px; }}
.bad-note {{ border-left-color:var(--bad); }}
table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
th, td {{ text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); vertical-align:top; }}
th {{ color:var(--muted); font-weight:600; }}
code {{ background:var(--panel2); color:#cfe8ff; padding:1px 5px; border-radius:4px; }}
.note {{ background:var(--panel2); border-left:3px solid var(--accent); padding:8px 10px; border-radius:6px; font-size:12.5px; }}
.map {{ width:100%; height:auto; border-radius:8px; border:1px solid var(--line); background:#fff; }}
.decision {{ border-color:rgba(255,183,3,.5); }}
.opts {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:10px; margin:8px 0; }}
.opt {{ background:var(--panel2); border:1px solid var(--line); border-radius:8px; padding:8px 10px; font-size:12.5px; }}
footer {{ margin-top:16px; color:var(--muted); font-size:12px; }}
</style>
</head>
<body>
{banner_html}
<div class="top">
  <div><h1>CS2-SeaRoc 市长 10 秒驾驶舱</h1>
  <div class="muted">生成时间 {_e(ctx.get('generated_at'))} · 离线单文件 · save_id {_e(ident.get('save_id') or '未绑定')} · run_id {_e(ident.get('run_id') or '未绑定')} · synthetic {_e(ident.get('synthetic'))} · revision {_e(ident.get('revision') or '未提供')}</div></div>
  <div>{matrix_html}</div>
</div>
<div class="grid">
  <section class="card"><h2>存档画像与身份</h2>{prof_html}</section>
  <section class="card"><h2>一键体检总览</h2>{audit_html}</section>
  <section class="card"><h2>前馈预警与冷却期</h2>{alerts_html}</section>
  <section class="card"><h2>待拍板方案对比</h2>{decision_html}</section>
</div>
<section class="card" style="margin-top:14px"><h2>最新 2D 审计图</h2>{map_html}</section>
<footer>CS2-SeaRoc 离线驾驶舱 · 盲区状态 {sc.UNOBSERVABLE} 为未核 · 身份校验：save_id/run_id/synthetic 一致才可展示 · 本页无外部网络请求</footer>
</body>
</html>
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成单文件深色高对比市长驾驶舱 logs/dashboard.html（零重依赖）")
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE), help="logs/save-profile.json 路径")
    ap.add_argument("--audit-summary", default=str(DEFAULT_SUMMARY), help="audit_summary.json 路径")
    ap.add_argument("--timeseries", default=str(DEFAULT_TS), help="timeseries.jsonl 路径")
    ap.add_argument("--maps-dir", default=str(DEFAULT_MAPS_DIR), help="2D 审计图目录")
    ap.add_argument("--map-receipt", default=None, help="map_receipt.json 路径（默认按 maps-dir 同级 snapshot 推导）")
    ap.add_argument("--decisions", default=str(DEFAULT_DECISIONS), help="待拍板方案 JSON 路径")
    ap.add_argument("--save-id", default=None, help="期望的 save_id（身份过滤/一致性校验）")
    ap.add_argument("--run-id", default=None, help="期望的 run_id（summary/map receipt 按当前 run 核对）")
    ap.add_argument("--revision", default=None, help="期望的存档 revision（summary/map receipt 旧 revision 拒绝接力）")
    ap.add_argument("--synthetic", nargs="?", const="true", default=None,
                    help="期望 synthetic 标记（--synthetic 或 --synthetic true/false）")
    ap.add_argument("--out", "-o", default=str(DEFAULT_OUT), help="输出 HTML 路径")
    args = ap.parse_args(argv)
    ctx = collect(profile_path=args.profile, summary_path=args.audit_summary, timeseries_path=args.timeseries,
                  maps_dir=args.maps_dir, decisions_path=args.decisions, map_receipt_path=args.map_receipt,
                  save_id=args.save_id, run_id=args.run_id, synthetic=args.synthetic,
                  revision=args.revision)
    html_text = render_html(ctx)
    out = Path(args.out)
    if not out.is_absolute():
        out = REPO_ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html_text, encoding="utf-8")
    receipt = {
        "ok": bool(ctx.get("identity_ok")),
        "out": str(out), "bytes": out.stat().st_size,
        "has_map": bool(ctx.get("map")),
        "forecasts": len((ctx.get("forecasts") or {}).get("forecasts") or []),
        "cooldowns": len((ctx.get("forecasts") or {}).get("cooldowns") or []),
        "pending_decisions": len(ctx.get("decisions") or []),
        "identity": ctx.get("identity"),
        "identity_ok": bool(ctx.get("identity_ok")),
        "identity_status": ctx.get("identity_status"),
        "identity_issues": ctx.get("identity_issues") or [],
        "identity_errors": ctx.get("identity_issues") or [],
        "profile_only": ctx.get("profile_only"),
        "audit_present": ctx.get("audit_present"),
        "audit_missing": ctx.get("audit_missing"),
        "audit_status": ctx.get("audit_status"),
        "profile_revision_policy": ctx.get("profile_revision_policy"),
        "profile_revision": ctx.get("profile_revision"),
        "current_revision": ctx.get("current_revision"),
        "profile_revision_warning": ctx.get("profile_revision_warning"),
        "policy_warnings": ctx.get("policy_warnings") or [],
        "save_id": ctx.get("save_id"),
        "run_id": ctx.get("run_id"),
        "revision": ctx.get("revision"),
        "synthetic": ctx.get("synthetic"),
        "synthetic_banner": bool(ctx.get("synthetic_banner")),
        "pipeline_ok": ctx.get("pipeline_ok"),
        "city_health_ok": ctx.get("city_health_ok"),
        "build_allowed": ctx.get("build_allowed"),
        "gap_fill_allowed": ctx.get("gap_fill_allowed"),
    }
    dump_json(receipt)
    return 0 if ctx.get("identity_ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
