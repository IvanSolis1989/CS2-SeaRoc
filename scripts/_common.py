#!/usr/bin/env python3
"""Shared, dependency-free helpers for the CS2 planning clinic scripts."""
from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
CELL_M = 8.0
DEFAULT_PROFILE = REPO_ROOT / "logs" / "save-profile.json"
DEFAULT_CITY_LOG = REPO_ROOT / "logs" / "city-log.md"
DEFAULT_MAPS_DIR = REPO_ROOT / "logs" / "maps"

# Identity contract shared by profile, audit summary/details, timeseries rows,
# map receipts and pending decisions:
#   save_id   : stable id of the save slot (never derive from city display name)
#   run_id    : id of the collection/audit run that produced an artifact
#   synthetic : True only for explicit offline demo data; False for live data
# Missing identities are unknown, never "live" and never reusable by city name.
IDENTITY_FIELDS = ("save_id", "run_id", "synthetic", "revision")


class ModeUnknown(ValueError):
    """Raised when neither --mode nor a confirmed profile resolves the economy mode."""


def clean_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def parse_bool(value: Any) -> bool | None:
    """Parse an explicit boolean; return None when absent/ambiguous."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "1", "yes", "on", "y"}:
            return True
        if low in {"false", "0", "no", "off", "n"}:
            return False
    return None


def _identity_field(obj: Any, key: str) -> Any:
    if not isinstance(obj, dict):
        return None
    if key in obj:
        return obj.get(key)
    nested = obj.get("identity")
    if isinstance(nested, dict) and key in nested:
        return nested.get(key)
    return None


def identity_of(obj: Any, *, city: str | None = None) -> dict[str, Any]:
    """Extract the identity block from an artifact (top-level or nested)."""
    city_val = _identity_field(obj, "city")
    if city_val is None:
        city_val = city
    if city_val is None and isinstance(obj, dict):
        c = obj.get("city")
        if isinstance(c, str):
            city_val = c
        elif isinstance(c, dict) and isinstance(c.get("name"), str):
            city_val = c.get("name")
    if clean_id(city_val) is None:
        city_val = None
    return {
        "city": city_val,
        "save_id": clean_id(_identity_field(obj, "save_id")),
        "run_id": clean_id(_identity_field(obj, "run_id")),
        "synthetic": parse_bool(_identity_field(obj, "synthetic")),
        "revision": clean_id(_identity_field(obj, "revision")),
    }


# Raw identity aliases accepted on snapshot / artifact objects.  Both top-level
# fields and the nested `identity` block are inspected so a conflict between
# them can never be hidden by `identity_of` preferring one layer.
_IDENTITY_ALIASES = {
    "save_id": ("save_id", "saveId"),
    "run_id": ("run_id", "runId"),
    "synthetic": ("synthetic",),
    "revision": ("revision",),
}


def raw_identity_values(obj: Any, field: str) -> list[tuple[str, Any]]:
    """Return [(layer.field, raw_value)] for every present identity occurrence."""
    out: list[tuple[str, Any]] = []
    if not isinstance(obj, dict) or field not in _IDENTITY_ALIASES:
        return out
    aliases = _IDENTITY_ALIASES[field]
    for alias in aliases:
        if alias in obj:
            out.append((f"top.{alias}", obj[alias]))
    nested = obj.get("identity")
    if isinstance(nested, dict):
        for alias in aliases:
            if alias in nested:
                out.append((f"identity.{alias}", nested[alias]))
    return out


def validate_identity(identity: dict[str, Any], *, require_save_id: bool = True,
                      require_run_id: bool = True, require_synthetic: bool = True,
                      require_revision: bool = False) -> list[str]:
    """Return missing/invalid identity field names/codes (empty list = valid)."""
    errors: list[str] = []
    if require_save_id and not identity.get("save_id"):
        errors.append("MISSING_SAVE_ID")
    if require_run_id and not identity.get("run_id"):
        errors.append("MISSING_RUN_ID")
    if require_synthetic and identity.get("synthetic") is None:
        errors.append("MISSING_SYNTHETIC")
    if require_revision and not identity.get("revision"):
        errors.append("MISSING_REVISION")
    return errors


def with_identity(payload: Any, identity: dict[str, Any]) -> Any:
    """Return a copy of payload with identity fields applied at top level."""
    out = dict(payload) if isinstance(payload, dict) else {"value": payload}
    city = identity.get("city")
    if city is not None and not out.get("city"):
        out["city"] = city
    out["save_id"] = identity.get("save_id")
    out["run_id"] = identity.get("run_id")
    out["synthetic"] = identity.get("synthetic")
    rev = identity.get("revision") if isinstance(identity, dict) and "revision" in identity else None
    if rev is None and isinstance(payload, dict):
        rev = clean_id(payload.get("revision"))
    nested = {
        "city": out.get("city"),
        "save_id": out.get("save_id"),
        "run_id": out.get("run_id"),
        "synthetic": out.get("synthetic"),
    }
    if rev is not None:
        out["revision"] = rev
        nested["revision"] = rev
    out["identity"] = nested
    return out


def normalize_write_identity(save_id: Any = None, run_id: Any = None, synthetic: Any = None,
                             confirm_live: Any = False) -> dict[str, Any]:
    """Validate identity arguments for a state-mutating write operation.

    - save_id is always mandatory (no write under an unbound/empty identity).
    - synthetic=true + save_id is the only demo write path.
    - non-synthetic (live) writes additionally require explicit confirm_live=True.
    - run_id is optional here; callers preserve an existing bound run_id or generate one.
    """
    sid = clean_id(save_id)
    if not sid:
        raise ValueError("IDENTITY_REQUIRED: 写操作必须显式提供 --save-id；demo 需 --synthetic=true + --save-id。")
    if synthetic is None:
        syn = False
    else:
        parsed = parse_bool(synthetic)
        if parsed is None:
            raise ValueError("IDENTITY_INVALID: --synthetic 必须为 true/false（或显式 --synthetic 表示 demo）；"
                             f"收到非法值 {synthetic!r}。")
        syn = parsed
    conf = parse_bool(confirm_live) if not isinstance(confirm_live, bool) else confirm_live
    conf = bool(conf) if conf is not None else False
    if syn is False and not conf:
        raise ValueError("LIVE_CONFIRMATION_REQUIRED: 非 synthetic 的正式写入需显式 --confirm-live 确认；"
                         "或使用 --synthetic=true 并在独立 demo 命名空间写入。")
    return {"save_id": sid, "run_id": clean_id(run_id), "synthetic": syn, "confirm_live": conf}


def bind_identity(data: dict[str, Any], *, save_id: str, run_id: str | None, synthetic: bool,
                  city: Any = None, revision: str | None = None) -> dict[str, Any]:
    """Persist identity triple (+ optional revision) at top level and nested identity."""
    if city is None:
        c = data.get("city")
        if isinstance(c, dict):
            city = c.get("name")
        elif isinstance(c, str):
            city = c
    rev = clean_id(revision)
    data["city"] = city
    data["save_id"] = save_id
    data["run_id"] = run_id
    data["synthetic"] = bool(synthetic)
    data["revision"] = rev
    nested = {"city": city, "save_id": save_id, "run_id": run_id, "synthetic": bool(synthetic)}
    if rev is not None:
        nested["revision"] = rev
    data["identity"] = nested
    return data["identity"]


def load_json(path: str | None = None) -> Any:
    """Load JSON from a file path, or from stdin when path is None / '-'."""
    if path in (None, "-"):
        raw = sys.stdin.read()
        return json.loads(raw) if raw.strip() else {}
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def dump_json(obj: Any, out: str | None = None) -> None:
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if out and out != "-":
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text + "\n", encoding="utf-8")
    else:
        sys.stdout.write(text + "\n")


def r1(v: float) -> float:
    return round(float(v) + 1e-9, 1)


def r2(v: float) -> float:
    return round(float(v) + 1e-9, 2)


def num(v: Any, default: float = 0.0) -> float:
    try:
        if isinstance(v, str):
            v = v.replace(",", "").replace("₡", "").replace("$", "").strip()
            if v.lower() in {"∞", "inf", "infinity", "unlimited", "n/a", ""}:
                return float("inf")
        return float(v)
    except (TypeError, ValueError):
        return default


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def point(v: Any) -> tuple[float, float] | None:
    """Accept {'x':..,'z':..}, [x,z] or (x,z)."""
    if isinstance(v, dict):
        if "x" in v and "z" in v:
            return float(v["x"]), float(v["z"])
        if "X" in v and "Z" in v:
            return float(v["X"]), float(v["Z"])
    elif isinstance(v, (list, tuple)) and len(v) >= 2:
        return float(v[0]), float(v[1])
    return None


def dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def norm_class(*values: Any) -> str:
    """Normalize CS2 road prefab/name/class into expressway|arterial|collector|local."""
    text = " ".join(str(v) for v in values if v is not None).lower()
    if any(k in text for k in ("expressway", "freeway", "highway", "motorway", "ramp", "快速路", "高速")):
        return "expressway"
    if any(k in text for k in ("arterial", "main road", "mainroad", "primary", "large road", "large_road", "大型道路", "主干")):
        return "arterial"
    if any(k in text for k in ("collector", "secondary", "medium road", "medium_road", "中型道路", "次干")):
        return "collector"
    if any(k in text for k in ("local", "small road", "small_road", "minor", "street", "alley", "小型道路", "支路")):
        return "local"
    return "unknown"


CLASS_ORDER = {"expressway": 0, "arterial": 1, "collector": 2, "local": 3, "unknown": 4}
CLASS_CN = {"expressway": "快速路", "arterial": "主干路", "collector": "次干路", "local": "支路", "unknown": "未分类"}


def polyline_length(pts: list[tuple[float, float]]) -> float:
    return sum(dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def point_in_polygon(p: tuple[float, float], poly: list[tuple[float, float]]) -> bool:
    """Even-odd ray casting; boundary points count as inside (best effort)."""
    x, z = p
    inside = False
    n = len(poly)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, zi = poly[i]
        xj, zj = poly[j]
        if (zi > z) != (zj > z):
            x_cross = (xj - xi) * (z - zi) / (zj - zi + 1e-12) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def segments_intersect(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> bool:
    def orient(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return (o1 * o2 < 0) and (o3 * o4 < 0)


def polyline_intersects_polygon(pts: list[tuple[float, float]], poly: list[tuple[float, float]]) -> bool:
    if any(point_in_polygon(p, poly) for p in pts):
        return True
    n = len(poly)
    for i in range(len(pts) - 1):
        for j in range(n):
            if segments_intersect(pts[i], pts[i + 1], poly[j], poly[(j + 1) % n]):
                return True
    return False


# ----------------------------- economy mode ---------------------------------

def load_profile(profile_path: str | Path = DEFAULT_PROFILE) -> dict[str, Any]:
    p = Path(profile_path)
    if not p.is_file():
        return {"schema_version": 1, "profiles": {}}
    data = load_json(str(p))
    if not isinstance(data, dict):
        return {"schema_version": 1, "profiles": {}}
    if "profiles" not in data:
        # tolerate a single-profile file; keep legacy identity fields absent on purpose
        if "economy_mode" in data:
            name = clean_id(data.get("save_id")) or data.get("city") or "default"
            data = {"schema_version": 1, "active": name, "profiles": {name: data}}
        else:
            data = {"schema_version": 1, "profiles": {}}
    data.setdefault("schema_version", 1)
    data.setdefault("profiles", {})
    return data


def save_profile(data: dict[str, Any], profile_path: str | Path = DEFAULT_PROFILE) -> Path:
    p = Path(profile_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = now_iso()
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def pick_profile(data: dict[str, Any], city: str | None = None, save_id: str | None = None,
                 synthetic: bool | None = None, *, allow_legacy: bool = False) -> tuple[str | None, dict[str, Any] | None]:
    """Select a profile by save_id (authoritative), never by city name for live data.

    - save_id lookups require an explicit matching save_id on the entry; city name is
      only a display label and can collide across different saves.
    - synthetic is enforced when supplied (caller must pass False for live, True for demo).
    - city-only selection is accepted only when allow_legacy=True (explicit legacy/demo
      scenario) and only for entries that have no save_id.
    """
    profiles = data.get("profiles") or {}
    sid_req = clean_id(save_id)
    syn_req = parse_bool(synthetic)
    if sid_req:
        matches: list[tuple[str, dict[str, Any]]] = []
        if sid_req in profiles and isinstance(profiles.get(sid_req), dict):
            matches.append((sid_req, profiles[sid_req]))
        for key, val in profiles.items():
            if key == sid_req or not isinstance(val, dict):
                continue
            if clean_id(val.get("save_id")) == sid_req:
                matches.append((key, val))
        for key, val in matches:
            if clean_id(val.get("save_id")) != sid_req:
                continue
            vsyn = parse_bool(val.get("synthetic"))
            if vsyn is None:
                continue  # legacy/incomplete profile is not live- or demo-reusable by id
            if syn_req is not None and vsyn != syn_req:
                continue
            return key, val
        return None, None

    if not allow_legacy or not city:
        return None, None
    for key, val in profiles.items():
        if not isinstance(val, dict):
            continue
        if clean_id(val.get("save_id")):
            continue  # identity-bound entries must be matched by save_id
        vsyn = parse_bool(val.get("synthetic"))
        if syn_req is not None and vsyn is not None and vsyn != syn_req:
            continue
        if str(key).lower() == city.lower() or str(val.get("city", "")).lower() == city.lower():
            return key, val
    return city, None


def resolve_mode(mode: str | None, profile_path: str | Path = DEFAULT_PROFILE, city: str | None = None,
                 save_id: str | None = None, synthetic: bool | None = None,
                 allow_legacy: bool = False) -> tuple[str, str, str | None, dict[str, Any] | None]:
    """Return (mode, source, profile_key, profile_entry). Raise ModeUnknown if unresolved.

    Identity-bound profiles resolve only by save_id (plus synthetic namespace). Legacy
    profiles without save_id are usable only when the caller explicitly sets allow_legacy.
    """
    data = load_profile(profile_path)
    key, entry = pick_profile(data, city=city, save_id=save_id, synthetic=synthetic, allow_legacy=allow_legacy)
    if mode in ("finite", "unlimited"):
        return mode, "cli", key, entry
    if entry and entry.get("economy_mode") in ("finite", "unlimited"):
        return entry["economy_mode"], f"profile:{Path(profile_path)}", key, entry
    raise ModeUnknown("UNKNOWN_MODE: pass --mode finite|unlimited or confirm via detect_game_mode.py --confirm ... with matching save_id/synthetic")


def parse_city_log_residential_added(city_log_path: str | Path = DEFAULT_CITY_LOG) -> dict[str, Any]:
    """Read logs/city-log.md for residential additions markers.

    Recognized markers (any line): `residential_added=480` / `新增住宅=480` / `新增住宅：480 套`.
    Returns totals and the most recent single entry. 单位是户，只认整数；写成公顷、小数的不截断，记进 malformed。
    """
    p = Path(city_log_path)
    out = {"entries": [], "last": 0, "max": 0, "sum": 0, "malformed": []}
    if not p.is_file():
        return out
    pat = re.compile(r"(?:residential_added|新增住宅)\s*[=：:]\s*(\d+)(?![\d.])(?!\s*(?:ha|公顷|m2|㎡|栋|座|万))", re.IGNORECASE)
    number = re.compile(r"(?:residential_added|新增住宅)\s*[=：:]\s*\d[\d.,]*[^\s|，；。()（）]*(?:\s*(?:ha|公顷|m2|㎡|栋|座|万))?", re.IGNORECASE)
    for no, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
        m = pat.search(line)
        if m:
            out["entries"].append(int(m.group(1)))
        elif bad := number.search(line):
            out["malformed"].append(f"第 {no} 行 {bad.group(0)}：要写户数整数，如 residential_added=480")
    if out["entries"]:
        out["last"] = out["entries"][-1]
        out["max"] = max(out["entries"])
        out["sum"] = sum(out["entries"])
    return out


def iter_candidates(seq: Iterable[Any], key: str) -> list[Any]:
    """Return list of dict items from a list or {'<key>': [...]} wrapper."""
    if isinstance(seq, dict):
        seq = seq.get(key, [])
    return list(seq or [])
