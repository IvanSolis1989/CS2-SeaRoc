"""Offline, read-only Cities: Skylines II mod inventory and manifest comparison."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

CATALOG = Path(__file__).resolve().parents[1] / "docs/next/mod-catalog.json"
DEFAULT_USER_DIR = Path.home() / "AppData/LocalLow/Colossal Order/Cities Skylines II"
INVENTORY = "searoc_next_mod_inventory"
DIFF = "searoc_next_mod_diff"

PDX = "pdx_mods"
PLAYSET = ".cache/Mods/playset_config.json"
METADATA_SOURCES = (".cache/Mods/pdx_mods_cache.json", ".cache/pdx_mods/pdx_mods_cache.json")
PACKAGE_DIRS = (".cache/Mods/pdx_mods", ".cache/pdx_mods/mods_subscribed",
                ".cache/Mods/mods_subscribed", ".cache/pdx_mods")
ARTIFACTS = {".dll", ".pdb", ".cok", ".cid", ".so", ".bundle"}
LOG_FILES = ("Logs/Modding.log", "Logs/CS2MCP.log")
PACKAGE_NAME = re.compile(r"([0-9]+)(?:_([0-9]+))?")
LOG_ENTRY = re.compile(r"^- .+? v([^()]*) \(([0-9]+)\)$")
ACTIVE_PLAYSET = re.compile(r"^(.+) \(([0-9]+)\)$")
PLAYSET_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[0-9]+")
LOADED_PACKAGE = re.compile(
    r"\bLoaded additional Burst code .*?/(?:pdx_mods|mods_subscribed)/"
    r"([0-9]+)_([0-9]+)/.+\.dll$", re.IGNORECASE
)
LOADED_BINARY = re.compile(r"\bLoaded additional Burst code (.+\.dll)$", re.IGNORECASE)
GAME_MODS_PREFIX = "/cities skylines ii/mods/"
MODDING_BEGIN = re.compile(r"\[([\d ,:-]+)\] \[INFO\]\s+Modding runtime:")
BRIDGE_LOAD = re.compile(r"\[([\d ,:-]+)\].*?\bCS2MCP ([\w.+-]{1,48}) loading, registering bridge systems")
PDX_URL = re.compile(r"^https://mods\.paradoxplaza\.com/mods/([0-9]+)(?:/|$)")
TLE = ("pdx:78960", "pdx:128911", "pdx:131571")
TTE = "pdx:125342"
TRAFFIC = "pdx:80095"
ANARCHY = "pdx:74604"
BRIDGE = "local:cs2mcp"
CATALOG_ALIASES = {
    "Plop the Growables": "pdx:75826",
    "Skyve": "pdx:75804",
    "Extra Detailing Tools": "pdx:80528",
    "Advanced Line Tool": "pdx:75816",
}
# Directory aliases and the main managed file names observed in public packages.
LOCAL_RELEASES = (
    ("pdx:87428", ("carto",), "carto.dll"),
    ("pdx:91433", ("infoloom", "infoloomtwo"), "infoloomtwo.dll"),
    ("pdx:94762", ("buildinguse",), "buildinguse.dll"),
    ("pdx:99048", ("resourcelocator",), "resourcelocator.dll"),
    ("pdx:75816", ("advancedlinetool", "linetool"), "linetool.dll"),
    ("pdx:75993", ("treecontroller",), "tree_controller.dll"),
    ("pdx:163638", ("placemaker",), "placemaker.dll"),
    ("pdx:80528", ("extradetailingtools",), "extradetailingtools.dll"),
)
SHARED_ASSETS = {"pdx:87190", "pdx:80529", "pdx:77175", "pdx:75826",
                 "pdx:101251", "pdx:163638", "pdx:75728"}
CATALOG_DEPENDENCIES = {
    "pdx:128911": ("pdx:74417",),  # The catalog identifies UIL for this edition.
}


def numeric(value):
    return isinstance(value, str) and value.isascii() and value.isdecimal()


def safe_text(value):
    return value if isinstance(value, str) and value.isprintable() and len(value) <= 240 else None


def allowed_path(root, path):
    """Keep reads inside the requested tree and skip linked/reparsed descendants."""
    try:
        relative = path.relative_to(root)
        resolved = path.resolve()
        resolved.relative_to(root)
        return resolved == root / relative
    except (OSError, RuntimeError, ValueError):
        return False


def source_stat(root, relative):
    path = root / relative
    if not allowed_path(root, path):
        return {"status": "UNVERIFIED_LINK_OR_EXTERNAL"}
    try:
        st = path.stat()
    except FileNotFoundError:
        return {"status": "MISSING"}
    except OSError:
        return {"status": "UNREADABLE"}
    return {
        "status": "PRESENT",
        "bytes": st.st_size,
        "modified_utc": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
    }


def read_source(root, relative, sources):
    source = sources[relative] = source_stat(root, relative)
    if source["status"] != "PRESENT":
        return None
    try:
        return json.loads((root / relative).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        source["status"] = "UNREADABLE_OR_INVALID_JSON"
        return None


def entries(obj, key):
    return obj[key] if isinstance(obj, dict) and isinstance(obj.get(key), list) else None


def configured(root, sources):
    config = read_source(root, PLAYSET, sources)
    if sources[PLAYSET]["status"] != "PRESENT":
        return {"status": sources[PLAYSET]["status"], "id": None, "mods": []}
    playsets = entries(config, "playsets")
    active = config.get("activePlaysetId") if isinstance(config, dict) else None
    matches = [item for item in playsets or [] if isinstance(item, dict) and item.get("id") == active]
    if (not isinstance(active, str) or not PLAYSET_ID.fullmatch(active)
            or len(matches) != 1 or entries(matches[0], "mods") is None):
        return {"status": "ACTIVE_PLAYSET_UNVERIFIED", "id": None, "mods": []}
    order = []
    keys = set()
    unverified = 0
    for index, item in enumerate(matches[0]["mods"]):
        if (not isinstance(item, dict) or item.get("source") != PDX
                or not numeric(item.get("sourceId")) or type(item.get("isEnabled")) is not bool):
            unverified += 1
            continue
        key = f"pdx:{item['sourceId']}"
        if key in keys:
            unverified += 1
        order.append({"key": key, "enabled": item["isEnabled"], "index": index})
        keys.add(key)
    presentation = matches[0].get("presentation")
    name = safe_text(presentation.get("name")) if isinstance(presentation, dict) else None
    return {"status": "PARTIAL_UNVERIFIED" if unverified else "READ",
            "id": active, "name": name, "unverified_rows": unverified, "mods": order}


def metadata(root, sources):
    result = {}
    for relative in METADATA_SOURCES:
        cached = read_source(root, relative, sources)
        rows = entries(cached, "items")
        if rows is None and sources[relative]["status"] == "PRESENT":
            sources[relative]["status"] = "UNSUPPORTED_SCHEMA"
        for row in rows or []:
            if not isinstance(row, dict) or row.get("source") != PDX or not numeric(row.get("id")):
                continue
            key = f"pdx:{row['id']}"
            fields = {
                "name": safe_text(row.get("displayName")),
                "revision": safe_text(row.get("version")),
                "version": safe_text(row.get("userModVersion")),
                "latest_revision": safe_text(row.get("latestVersion")),
                "required_game_version": safe_text(row.get("requiredGameVersion")),
                "source": relative,
            }
            dependencies = row.get("dependencies")
            fields["dependencies"] = None
            if isinstance(dependencies, list) and all(
                    isinstance(dep, dict) and numeric(dep.get("id")) and safe_text(dep.get("type"))
                    for dep in dependencies):
                fields["dependencies"] = [
                    {"key": f"pdx:{dep['id']}", "type": dep["type"], "name": safe_text(dep.get("displayName"))}
                    for dep in dependencies
                ]
            existing = result.setdefault(key, {"records": []})
            existing["records"].append(fields)
    for record in result.values():
        records = record["records"]
        comparable = [{k: v for k, v in entry.items() if k != "source"} for entry in records]
        consistent = all(item == comparable[0] for item in comparable)
        record["status"] = "READ" if consistent else "CONFLICTING_CACHE_METADATA"
        record["selected"] = records[0] if consistent else None
    return result


def file_digest(path):
    try:
        before = path.stat()
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for part in iter(lambda: stream.read(1 << 20), b""):
                digest.update(part)
        after = path.stat()
    except OSError:
        return {"status": "UNREADABLE", "sha256": None, "bytes": None}
    stable = (before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_ino, after.st_size, after.st_mtime_ns
    )
    return {"status": "HASHED" if stable else "CHANGED_DURING_READ",
            "sha256": digest.hexdigest() if stable else None,
            "bytes": after.st_size if stable else None}


def package_files(root, directory):
    if directory.is_file():
        candidates = [directory]
    else:
        candidates = []
        stack = [directory]
        while stack:
            for path in sorted(stack.pop().iterdir()):
                if not allowed_path(root, path) or path.name.startswith("."):
                    continue
                if path.is_dir():
                    stack.append(path)
                elif path.suffix.casefold() in ARTIFACTS:
                    candidates.append(path)
    return [{"path": path.relative_to(root).as_posix(), **file_digest(path)}
            for path in sorted(candidates)]


def packages(root, sources):
    disk = defaultdict(list)
    for base in (*PACKAGE_DIRS, "Mods"):
        path = root / base
        sources[base] = source_stat(root, base)
        if sources[base]["status"] != "PRESENT" or not path.is_dir():
            continue
        try:
            for entry in sorted(path.iterdir()):
                if not allowed_path(root, entry) or entry.name.startswith("."):
                    continue
                revision = None
                if base == "Mods":
                    if not entry.is_dir() and entry.suffix.casefold() not in ARTIFACTS:
                        continue
                    name = entry.name if entry.is_dir() else entry.stem
                    if not safe_text(name):
                        continue
                    key = f"local:{name.casefold()}"
                else:
                    identity = PACKAGE_NAME.fullmatch(entry.name)
                    if not identity or not entry.is_dir():
                        continue
                    key = f"pdx:{identity[1]}"
                    revision = identity[2]
                location = entry.relative_to(root).as_posix()
                try:
                    files = package_files(root, entry)
                    status = "ARTIFACTS_HASHED" if files and all(
                        item["status"] == "HASHED" for item in files
                    ) else "ARTIFACTS_PARTIAL_OR_ABSENT"
                except OSError:
                    files, status = [], "UNREADABLE"
                disk[key].append({"path": location, "revision": revision, "status": status,
                                  "artifacts": files})
        except OSError:
            sources[base]["status"] = "UNREADABLE"
    return disk


def local_burst_evidence(line, root):
    match = LOADED_BINARY.search(line)
    if not match:
        return None
    path = match[1]
    lower = path.casefold()
    root_prefix = root.as_posix().casefold().rstrip("/") + "/mods/"
    if lower.startswith("mods/"):
        relative = path[5:]
    elif lower.startswith(root_prefix):
        relative = path[len(root_prefix):]
    elif GAME_MODS_PREFIX in lower:
        relative = path[lower.index(GAME_MODS_PREFIX) + len(GAME_MODS_PREFIX):]
    else:
        return None
    parts = relative.split("/")
    if any(not safe_text(part) or part in {".", ".."} for part in parts):
        return None
    name = parts[0] if len(parts) > 1 else re.sub(r"_win_x86_64$", "", Path(parts[0]).stem,
                                                   flags=re.IGNORECASE)
    return f"local:{name.casefold()}", "Mods/" + relative


def runtime_logs(root, sources):
    evidence = defaultdict(list)
    session = {"playset_id": None, "playset_name": None, "modding_start": None, "mods_registered": False}
    for relative in LOG_FILES:
        sources[relative] = source_stat(root, relative)
        if sources[relative]["status"] != "PRESENT":
            continue
        parsed = defaultdict(list)
        try:
            with (root / relative).open(encoding="utf-8-sig", errors="replace") as stream:
                expecting_playset = enabled_section = False
                bridge = None
                for line in stream:
                    line = line.strip()
                    if relative.endswith("Modding.log"):
                        begin = MODDING_BEGIN.search(line)
                        if begin:
                            parsed.clear()
                            session = {"playset_id": None, "playset_name": None,
                                       "modding_start": begin[1], "mods_registered": False}
                            expecting_playset = enabled_section = False
                        if line == "======= Active Playset =======":
                            parsed.clear()
                            expecting_playset, enabled_section = True, False
                        elif expecting_playset:
                            active = ACTIVE_PLAYSET.fullmatch(line)
                            session["playset_id"] = active[2] if active else None
                            session["playset_name"] = safe_text(active[1]) if active else None
                            expecting_playset = False
                        elif line == "======= Enabled Mods =======":
                            enabled_section = True
                            session["mods_registered"] = False
                        elif enabled_section:
                            row = LOG_ENTRY.fullmatch(line)
                            if row:
                                parsed[f"pdx:{row[2]}"].append({
                                    "kind": "ENABLED_LOG_ENTRY", "source": relative,
                                    "version": safe_text(row[1].strip()),
                                })
                            elif line:
                                enabled_section = False
                        if re.search(r"\[INFO\]\s+Mods registered in ", line):
                            session["mods_registered"] = True
                        slash_path = line.replace("\\", "/")
                        if local_burst := local_burst_evidence(slash_path, root):
                            key, path = local_burst
                            parsed[key].append({
                                "kind": "LOCAL_BURST_CODE_LOADED", "source": relative, "path": path,
                            })
                        elif loaded := LOADED_PACKAGE.search(slash_path):
                            parsed[f"pdx:{loaded[1]}"].append({
                                "kind": "BURST_CODE_LOADED", "source": relative, "revision": loaded[2],
                            })
                    else:
                        match = BRIDGE_LOAD.search(line)
                        if match:
                            bridge = {"kind": "BRIDGE_REGISTRATION_STARTED",
                                      "source": relative, "timestamp": match[1], "version": match[2]}
                if bridge:
                    parsed[BRIDGE].append(bridge)
        except OSError:
            sources[relative]["status"] = "UNREADABLE"
        else:
            for key, records in parsed.items():
                evidence[key].extend(records)
    return session, evidence


def load_catalog(path):
    if not path.is_file():
        raise ValueError("mod catalog not found")
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list) or not rows or any(
            not isinstance(row, dict) or not safe_text(row.get("name")) for row in rows):
        raise ValueError("unsupported mod catalog")
    catalog = {}
    for row in rows:
        name = row["name"]
        match = PDX_URL.match(row.get("url") or "")
        key = f"pdx:{match[1]}" if match else CATALOG_ALIASES.get(name, f"catalog:{name}")
        if key in catalog:
            raise ValueError(f"duplicate catalog identity: {key}")
        catalog[key] = {field: row.get(field) for field in
                        ("name", "domain", "priority", "mode", "version", "risk", "use", "url", "more")}
    return catalog


def local_release_source(key, packages_found):
    if not key.startswith("local:") or not packages_found:
        return None
    normalized = re.sub(r"[^a-z0-9]", "", key.partition(":")[2])
    for pdx_key, directory_aliases, filename in LOCAL_RELEASES:
        if normalized not in directory_aliases:
            continue
        matches = [artifact["path"] for package in packages_found for artifact in package["artifacts"]
                   if artifact["status"] == "HASHED" and Path(artifact["path"]).name.casefold() == filename]
        return {
            "status": "INFERRED_FROM_NAMES" if matches else "PACKAGE_NAME_ONLY_UNVERIFIED",
            "pdx_key": pdx_key,
            "pdx_url": f"https://mods.paradoxplaza.com/mods/{pdx_key.partition(':')[2]}/Windows",
            "matched_artifacts": matches,
        }
    return None


def dependency_view(key, selected):
    declared = selected["dependencies"] if selected else None
    dependencies = [{**dep, "source": "cache_metadata"} for dep in declared or []]
    known = {dep["key"] for dep in dependencies}
    dependencies.extend({"key": dep, "type": "MOD", "name": "Unified Icon Library", "source": "catalog"}
                        for dep in CATALOG_DEPENDENCIES.get(key, ()) if dep not in known)
    return dependencies


def inventory(user_dir, catalog_path=CATALOG):
    root = user_dir.resolve()
    sources = {}
    playset = configured(root, sources)
    cache = metadata(root, sources)
    disk = packages(root, sources)
    session, logged = runtime_logs(root, sources)
    catalog = load_catalog(catalog_path)
    configured_rows = {}
    for item in playset["mods"]:
        configured_rows.setdefault(item["key"], []).append(item)
    keys = set(configured_rows) | set(cache) | set(disk) | set(logged) | set(catalog)
    mods = {}
    for key in sorted(keys):
        rows = configured_rows.get(key, [])
        cache_record = cache.get(key)
        selected = cache_record["selected"] if cache_record else None
        item = catalog.get(key)
        enabled = rows[0]["enabled"] if len(rows) == 1 else None
        if enabled is None and not rows and key.startswith("pdx:") and playset["status"] == "READ":
            enabled = False
        mods[key] = {
            "key": key, "name": (selected or {}).get("name") or (item or {}).get("name") or key.partition(":")[2],
            "configured_enabled": enabled,
            "in_playset": bool(rows),
            "playset_order": rows[0]["index"] if len(rows) == 1 else None,
            "cache_metadata": cache_record,
            "packages": disk.get(key, []),
            "local_release_source": local_release_source(key, disk.get(key, [])),
            "load_evidence": logged.get(key, []),
            "dependencies": dependency_view(key, selected),
            "catalog": item,
        }
    enabled = [row["key"] for row in playset["mods"] if mods[row["key"]]["configured_enabled"] is True]
    session["matches_configured_playset"] = (
        session["playset_id"] == playset["id"] if session["playset_id"] and numeric(playset["id"]) else None
    )
    session["matches_configured_playset_name"] = (
        session["playset_name"] == playset["name"] if session["playset_name"] and playset.get("name") else None
    )
    issues = issue_list(mods, enabled, playset, session)
    profiles = profile_list(mods, enabled, playset["status"])
    return {
        "kind": INVENTORY, "schema_version": 1,
        "sources": sources, "playset": playset, "log_session": session, "mods": list(mods.values()),
        "summary": {
            "configured_enabled": len(enabled) if playset["status"] == "READ" else None,
            "cached_packages": sum(len(item) for key, item in disk.items() if key.startswith("pdx:")),
            "log_reported": len(logged),
            "local_packages": sum(len(item) for key, item in disk.items() if key.startswith("local:")),
            "catalog_candidates": len(catalog), "issues": len(issues),
        },
        "profiles": profiles, "issues": issues,
        "recovery": restoration_manifest(mods, playset, enabled),
    }


def shared_asset_risk(mod):
    return mod["key"] in SHARED_ASSETS or any(
        artifact["path"].casefold().endswith(".cok")
        for package in mod["packages"] for artifact in package["artifacts"]
    )


def issue_list(mods, enabled, playset, session):
    issues = []

    def report(code, keys, scope="configured"):
        issues.append({"code": code, "mods": list(keys), "scope": scope})

    if playset["status"] != "READ":
        report("ACTIVE_CONFIG_INCOMPLETE", ())
    if (session["matches_configured_playset"] is False
            or (session["matches_configured_playset"] is None
                and session["matches_configured_playset_name"] is False)):
        report("LOG_PLAYSET_DIFFERS", (), "log")
    comparable_log = (session["matches_configured_playset"] is True
                      or (session["matches_configured_playset"] is None
                          and session["matches_configured_playset_name"] is True))
    if comparable_log and session["mods_registered"] and playset["status"] == "READ":
        listed = {key for key, mod in mods.items() if any(
            item["kind"] == "ENABLED_LOG_ENTRY" for item in mod["load_evidence"]
        )}
        if listed != set(enabled):
            report("LOG_ENABLED_LIST_DIFFERS", sorted(listed.symmetric_difference(enabled)), "log")
    if len(set(enabled).intersection(TLE)) > 1 or (TTE in enabled and set(enabled).intersection(TLE)):
        report("TRAFFIC_SIGNAL_VARIANTS_EXCLUSIVE", [key for key in (*TLE, TTE) if key in enabled])
    if TRAFFIC in enabled:
        report("TRAFFIC_NATIVE_LANE_OWNERSHIP_RISK", (TRAFFIC,))
    if ANARCHY in enabled:
        report("ANARCHY_NATIVE_VALIDATION_RISK", (ANARCHY,))
    for key, local in mods.items():
        source = local["local_release_source"]
        if not source or source["status"] != "INFERRED_FROM_NAMES":
            continue
        pdx = mods.get(source["pdx_key"])
        if pdx and (pdx["packages"] or pdx["configured_enabled"] is True):
            report("LOCAL_AND_PDX_RELEASE_COPIES", (key, pdx["key"]), "disk")
            if (any(item["kind"] == "LOCAL_BURST_CODE_LOADED" for item in local["load_evidence"])
                    and any(item["kind"] == "BURST_CODE_LOADED" for item in pdx["load_evidence"])):
                report("LOCAL_AND_PDX_BURST_REPORTED", (key, pdx["key"]), "log")
    for key in enabled:
        mod = mods[key]
        selected = (mod["cache_metadata"] or {}).get("selected")
        if not mod["packages"]:
            report("CONFIGURED_WITHOUT_FOUND_PACKAGE", (key,))
        elif selected and selected["revision"] and not any(
                package["revision"] == selected["revision"] for package in mod["packages"]):
            report("CACHED_METADATA_REVISION_NOT_FOUND", (key,))
        if not selected or selected["dependencies"] is None:
            report("DEPENDENCY_METADATA_UNVERIFIED", (key,))
        for dep in mod["dependencies"]:
            requirement = mods.get(dep["key"])
            if dep["type"] != "MOD":
                report("EXTERNAL_DEPENDENCY_UNVERIFIED", (key, dep["key"]))
            elif not requirement or requirement["configured_enabled"] is not True:
                code = "DEPENDENCY_NOT_ENABLED" if playset["status"] == "READ" else "DEPENDENCY_ENABLEMENT_UNVERIFIED"
                report(code, (key, dep["key"]))
            elif not requirement["packages"]:
                report("DEPENDENCY_PACKAGE_NOT_FOUND", (key, dep["key"]))
        if shared_asset_risk(mod):
            report("SHARED_ASSET_OR_SAVE_DEPENDENCY_REVIEW", (key,))
    return issues


def profile_list(mods, enabled, status):
    def closure(keys):
        pending, selected = list(keys), set()
        while pending:
            key = pending.pop()
            if key in selected:
                continue
            selected.add(key)
            pending.extend(dep["key"] for dep in mods.get(key, {}).get("dependencies", [])
                           if dep["type"] == "MOD")
        return sorted(selected)

    catalog = {key: mod["catalog"] for key, mod in mods.items() if mod["catalog"]}
    data = [key for key, row in catalog.items()
            if row["domain"] in {"数据", "运维"} and row["mode"] in {"文件", "观察"}]
    art = [key for key, row in catalog.items()
           if row["domain"] in {"造景", "建筑"} and row["mode"] in {"模板", "观察"}]
    return {
        "current": {"status": status, "mods": enabled,
                    "local_detected": [key for key in mods if key.startswith("local:") and mods[key]["packages"]]},
        "production": {"status": "RECOMMENDATION_ONLY", "mods": [BRIDGE],
                       "retain_pending_save_dependency_review": [
                           key for key in enabled if shared_asset_risk(mods[key])
                       ]},
        "data": {"status": "RECOMMENDATION_ONLY", "mods": closure(data)},
        "art": {"status": "RECOMMENDATION_ONLY", "mods": closure(art)},
        "traffic": {"status": "RECOMMENDATION_ONLY", "mods": closure([TRAFFIC]),
                    "signal_alternatives": [closure([key]) for key in (TTE, *TLE)],
                    "select_at_most_one_signal_alternative": True},
    }


def restoration_manifest(mods, playset, enabled):
    configured_packages = []
    for row in playset["mods"]:
        key = row["key"]
        if mods[key]["playset_order"] != row["index"]:
            continue
        mod = mods[key]
        meta = (mod["cache_metadata"] or {}).get("selected") or {}
        configured_packages.append({
            **row, "name": mod["name"], "cached_metadata_revision": meta.get("revision"),
            "cached_metadata_version": meta.get("version"),
            "pdx_url": f"https://mods.paradoxplaza.com/mods/{key.partition(':')[2]}/Windows",
            "cached_paths": [package["path"] for package in mod["packages"]],
        })
    return {
        "status": "REFERENCE_ONLY",
        "playset_id": playset["id"], "playset_status": playset["status"],
        "configured_packages": configured_packages, "enabled_order": enabled,
        "local_artifacts": [artifact for key, mod in mods.items() if key.startswith("local:")
                            for package in mod["packages"] for artifact in package["artifacts"]],
        "local_release_sources": [
            {"local_key": key, **mod["local_release_source"]}
            for key, mod in mods.items() if mod["local_release_source"]
        ],
        "requires_separate_existing_backup": ["Saves", "ModsSettings", "shared/custom asset data"],
    }


def load_inventory(path):
    result = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(result, dict) or result.get("kind") != INVENTORY
            or type(result.get("schema_version")) is not int or result["schema_version"] != 1
            or not isinstance(result.get("mods"), list)):
        raise ValueError("unsupported inventory manifest")
    keys = [item.get("key") for item in result["mods"] if isinstance(item, dict)]
    if len(keys) != len(result["mods"]) or any(not safe_text(key) for key in keys) or len(set(keys)) != len(keys):
        raise ValueError("invalid or duplicate inventory mod identities")
    return result


def compare(before, after):
    old = {item["key"]: item for item in before["mods"]}
    new = {item["key"]: item for item in after["mods"]}
    changed = []
    for key in sorted(old.keys() & new.keys()):
        previous, current = old[key], new[key]
        differences = {}
        for field in ("configured_enabled", "in_playset", "playset_order", "cache_metadata",
                      "packages", "local_release_source", "load_evidence", "dependencies", "catalog"):
            if previous.get(field) != current.get(field):
                differences[field] = {"before": previous.get(field), "after": current.get(field)}
        if differences:
            changed.append({"key": key, "name": current.get("name"), "changes": differences})
    return {
        "kind": DIFF, "schema_version": 1,
        "playset_before": before.get("playset"), "playset_after": after.get("playset"),
        "added": [new[key] for key in sorted(new.keys() - old.keys())],
        "removed": [old[key] for key in sorted(old.keys() - new.keys())],
        "changed": changed, "issues_before": before.get("issues"), "issues_after": after.get("issues"),
        "profiles_before": before.get("profiles"), "profiles_after": after.get("profiles"),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    read = commands.add_parser("inventory", help="inspect only the selected local game data directory")
    read.add_argument("--user-dir", default=DEFAULT_USER_DIR, type=Path)
    read.add_argument("--catalog", default=CATALOG, type=Path)
    diff = commands.add_parser("compare", help="compare two saved inventory manifests offline")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    for command in (read, diff):
        command.add_argument("--output", type=Path, help="write a new JSON file, otherwise write to stdout")
    args = parser.parse_args(argv)
    try:
        if args.output:
            output = args.output.resolve()
            game_roots = [DEFAULT_USER_DIR.resolve()]
            if args.command == "inventory":
                game_roots.append(args.user_dir.resolve())
            for root in game_roots:
                if output.is_relative_to(root):
                    raise ValueError("output must be outside game data directories")
        if args.command == "inventory":
            result = inventory(args.user_dir, args.catalog)
        else:
            result = compare(load_inventory(args.before), load_inventory(args.after))
        rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(rendered)
        else:
            sys.stdout.write(rendered)
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        parser.exit(2, f"next_mods: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
