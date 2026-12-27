#!/usr/bin/env python3
"""Controlled HTTP wrapper for the local CS2MCP bridge.

This module is the single sanctioned HTTP path for cooperative project roles:

- Read-only GET: explicit whitelist for authorized read-only roles
  (``snapshot-analyst`` and ``carto-visual-inspector``). ``builder-ops`` may read
  allowlisted routes under its work-order lock. Road utility evidence is exclusive
  to ``snapshot-analyst``.
- Mutating POST: only ``builder-ops`` with a valid active
  ``logs/work-order.lock`` (owner/token/save_id/run_id/wo_id/synthetic/revision)
  and a matching lock token; restricted to the known mutating bridge paths.
- ``BRIDGE_URL`` / ``CS2_BRIDGE_URL`` parsing is strict: loopback aliases only
  (``127.0.0.1``, ``127.1``, ``localhost``, ``[::1]`` and equivalent loopback
  forms), normalized port 8642, no userinfo/credentials, no query/fragment or
  path prefix in the base URL.

This is a cooperative execution boundary (prompt + config + hook + guard), not
an OS firewall and not a defense against malicious arbitrary code. The CLI is
validate-only by default and never performs a network request unless
``--execute`` is passed. Python callers use ``authorize_request`` for pure
validation or ``guarded_request`` with an injectable transport for tests.

The isolated terraform candidate uses an explicit opt-in. Its CLI accepts the
work-order token and request body through stdin as ``{"lock_token": ..., "body": ...}``.
Builder-ops must check human T0 approval and scope in the work order before calling the guard.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import work_order_lock  # noqa: E402

DEFAULT_BRIDGE_URL = "http://127.0.0.1:8642"
EXPECTED_PORT = 8642
DEFAULT_LOCK_PATH = ROOT / "logs" / "work-order.lock"
WRITER_ROLE = "builder-ops"
READ_ONLY_ROLES = frozenset({"snapshot-analyst", "carto-visual-inspector"})
ALLOWED_ROLES = READ_ONLY_ROLES | {WRITER_ROLE}
MAX_BODY_BYTES = 1024 * 1024
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
TERRAFORM_CANDIDATE_PATH = "/build/terraform"
LOCAL_TRAFFIC_REPLACE = "/build/road/replace"
LOCAL_TRAFFIC_PREVIEW = "/build/preview/road/replace"
ROAD_UTILITY_EVIDENCE = "/city/road-utility-evidence"
HUB_JOINT_PREVIEW = "/build/preview/hub-joint"

# Read-only GET routes from the CS2MCP bridge route table (RequestHandlers.cs).
READ_ONLY_GET_PATHS = frozenset({
    "/ping",
    "/state",
    "/game/maps",
    "/game/saves",
    "/game/themes",
    "/city/overview",
    "/city/demand",
    # Only the candidate bridge serves these read-only routes; others answer 404.
    "/city/facts",
    "/city/panels",
    "/city/budget",
    "/city/services",
    "/city/labor",
    "/city/statistics",
    "/city/taxes",
    "/city/policies",
    "/city/service-budgets",
    "/prefabs",
    "/prefabs/info",
    "/zones",
    "/city/buildings",
    "/city/buildings/near",
    "/city/roads",
    "/city/road-graph",
    ROAD_UTILITY_EVIDENCE,
    "/city/loan",
    "/city/fees",
    "/city/objects",
    # Only the candidate bridge serves this read-only route; others answer 404.
    "/city/outside-connections",
    "/city/traffic",
    "/city/vehicles",
    "/city/production",
    "/city/resources",
    "/city/terrain",
    "/city/gridmap",
    "/city/zoning",
    "/city/zoning/cells",
    "/city/notifications",
    "/city/mapdata",
    "/entity/inspect",
    "/ui/popups",
    "/city/tiles",
    "/city/tiles/list",
    "/districts",
    "/districts/detail",
    "/district/policies",
    "/infoviews",
    "/screenshot",
    "/transit/stops",
    "/transit/lines",
    "/transit/lines/policies",
    "/transit/lines/vehicles",
    "/camera",
    "/build/specialized-area/list",
    "/build/grid/status",
    "/build/tools/status",
    # 0.9.0-searoc.7/.8 candidate reads; a bridge without them answers 404.
    "/buildings/net-ports",
    "/buildings/policies",
    "/buildings/service-districts",
    "/buildings/upgrades",
    "/buildings/work-areas",
    "/city/companies",
    "/city/dev-tree",
    "/city/road-condition",
    "/city/road-upgrades",
    "/city/service-vehicles",
    "/city/taxes/detail",
    "/city/telecom",
    "/city/traffic-routes",
    "/city/water-samples",
    "/transit/work-routes",
})

# Game-validated previews of the build routes. They build nothing but occupy the game's build
# tools, so they need the work-order lock too. Listed one by one: a build route without a real
# preview (/build/grid, /build/district/reshape ...) would build for real behind such a prefix.
# Zoning previews are not zoning, so _zones() only looks at the build routes themselves.
# Transit previews keep the /build/preview/ prefix: an older bridge answers 404 instead of building.
# HUB_JOINT_PREVIEW is reserved for the separate preview-only runner below.
PREVIEW_POST_PATHS = frozenset({
    "/build/preview/building-upgrade",
    "/build/preview/demolish",
    "/build/preview/district",
    "/build/preview/junction",
    "/build/preview/net/replace",
    "/build/preview/network",
    "/build/preview/place",
    "/build/preview/place/roadside",
    "/build/preview/place/shoreline",
    "/build/preview/rebuild",
    "/build/preview/road",
    "/build/preview/road/connect",
    "/build/preview/road/replace",
    "/build/preview/specialized-area",
    "/build/preview/transit/lines/create",
    "/build/preview/transit/routes/create",
    "/build/preview/transit/stops/place",
    "/build/preview/transit/work-routes/create",
    "/build/preview/upgrade",
    "/build/preview/zone",
})

# Known mutating POST routes (must match IsMutatingPath / RequestHandlers.cs).
MUTATING_POST_PATHS = PREVIEW_POST_PATHS | frozenset({
    "/build/building-upgrade",
    "/build/building-upgrade/remove",
    "/build/rebuild",
    "/buildings/historical/set",
    "/buildings/policies/set",
    "/buildings/service-districts/set",
    "/city/dev-tree/buy",
    "/city/taxes/detail/set",
    "/transit/work-routes/create",
    "/transit/work-routes/delete",
    "/build/demolish",
    "/build/district",
    "/build/district/delete",
    "/build/district/rename",
    "/build/district/reshape",
    "/build/grid",
    "/build/grid/cancel",
    "/build/network",
    "/build/junction",
    "/build/net/replace",
    "/build/place",
    "/build/place/roadside",
    "/build/place/shoreline",
    "/build/road",
    "/build/road/connect",
    "/build/road/replace",
    "/build/specialized-area",
    "/build/upgrade",
    "/build/zone",
    "/camera/set",
    "/city/fees/set",
    "/city/loan/set",
    "/city/policies/set",
    "/city/service-budgets/set",
    "/city/taxes/resource",
    "/city/taxes/set",
    "/city/tiles/buy",
    "/district/policies/set",
    "/game/load",
    "/game/new",
    "/game/save",
    "/sim/control",
    "/sim/run",
    "/transit/lines/create",
    "/transit/lines/delete",
    "/transit/lines/policies/set",
    "/transit/lines/vehicles/set",
    "/transit/routes/create",
    "/transit/stops/place",
    "/ui/popups/dismiss",
    "/ui/popups/set",
})


class BridgeGuardError(RuntimeError):
    """Base error with a stable machine-readable code."""

    exit_code = 1

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class BridgeUrlError(BridgeGuardError):
    exit_code = 2


class BridgeAuthError(BridgeGuardError):
    exit_code = 3


class BridgeLockError(BridgeAuthError):
    exit_code = 3


class BridgePathError(BridgeGuardError):
    exit_code = 4


class BridgeMethodError(BridgeGuardError):
    exit_code = 4


class BridgeRequestError(BridgeGuardError):
    exit_code = 4


class BridgeTransportError(BridgeGuardError):
    exit_code = 5


def _parse_legacy_ipv4(host: str) -> int | None:
    """Parse inet_aton-style IPv4 forms (127.1, 127.0.1, 0x7f000001, 0177.0.0.1)."""
    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    values: list[int] = []
    for part in parts:
        if not part:
            return None
        if re.fullmatch(r"0[xX][0-9a-fA-F]+", part):
            value = int(part, 16)
        elif re.fullmatch(r"0[0-7]*", part) and len(part) > 1:
            value = int(part, 8)
        elif re.fullmatch(r"[0-9]+", part):
            value = int(part, 10)
        else:
            return None
        values.append(value)
    if len(values) == 1:
        return values[0] if values[0] <= 0xFFFFFFFF else None
    if any(value > 0xFF for value in values[:-1]):
        return None
    remaining = 4 - (len(values) - 1)
    if values[-1] >= (1 << (8 * remaining)):
        return None
    addr = 0
    for value in values[:-1]:
        addr = (addr << 8) | value
    return (addr << (8 * remaining)) | values[-1]


def _is_loopback_host(host: str) -> bool:
    if not isinstance(host, str) or not host or not host.isascii():
        return False
    lowered = host.lower()
    if lowered == "localhost":
        return True
    if "%" in lowered:
        return False
    try:
        addr = ipaddress.ip_address(lowered)
    except ValueError:
        addr = None
    if isinstance(addr, ipaddress.IPv4Address):
        return addr in ipaddress.ip_network("127.0.0.0/8")
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return addr.ipv4_mapped in ipaddress.ip_network("127.0.0.0/8")
        return addr.is_loopback
    legacy = _parse_legacy_ipv4(lowered)
    return legacy is not None and (legacy >> 24) == 127


def _split_host_port(netloc: str, scheme: str) -> tuple[str, int]:
    if not netloc or not netloc.isascii():
        raise BridgeUrlError("BRIDGE_URL_INVALID", "BRIDGE_URL has an invalid network location")
    if "[" in netloc or "]" in netloc:
        if not netloc.startswith("["):
            raise BridgeUrlError("BRIDGE_URL_INVALID", "malformed bracketed IPv6 host in BRIDGE_URL")
        end = netloc.find("]")
        if end < 0:
            raise BridgeUrlError("BRIDGE_URL_INVALID", "unclosed IPv6 bracket in BRIDGE_URL")
        host = netloc[1:end]
        rest = netloc[end + 1:]
        if rest == "":
            port_raw = None
        elif rest.startswith(":"):
            port_raw = rest[1:]
            if port_raw == "":
                raise BridgeUrlError("BRIDGE_PORT_FORBIDDEN", "BRIDGE_URL has an empty port")
        else:
            raise BridgeUrlError("BRIDGE_URL_INVALID", "malformed host/port in BRIDGE_URL")
        if "%" in host:
            raise BridgeUrlError("BRIDGE_URL_INVALID", "IPv6 zone identifiers are not allowed in BRIDGE_URL")
        try:
            ipaddress.IPv6Address(host)
        except ValueError as exc:
            raise BridgeUrlError("BRIDGE_URL_INVALID", "invalid IPv6 literal in BRIDGE_URL") from exc
    else:
        if netloc.count(":") > 1:
            raise BridgeUrlError("BRIDGE_URL_INVALID", "unbracketed IPv6 host in BRIDGE_URL")
        if ":" in netloc:
            host, port_raw = netloc.rsplit(":", 1)
            if not host:
                raise BridgeUrlError("BRIDGE_URL_INVALID", "BRIDGE_URL host is empty")
            if port_raw == "":
                raise BridgeUrlError("BRIDGE_PORT_FORBIDDEN", "BRIDGE_URL has an empty port")
        else:
            host, port_raw = netloc, None
    if port_raw is None:
        port = 80 if scheme == "http" else 443
    else:
        if not re.fullmatch(r"[0-9]{1,5}", port_raw):
            raise BridgeUrlError("BRIDGE_PORT_FORBIDDEN", "BRIDGE_URL port must be decimal digits")
        port = int(port_raw)
        if not 1 <= port <= 65535:
            raise BridgeUrlError("BRIDGE_PORT_FORBIDDEN", "BRIDGE_URL port is out of range")
    if port != EXPECTED_PORT:
        raise BridgeUrlError(
            "BRIDGE_PORT_FORBIDDEN",
            f"normalized BRIDGE_URL port must be {EXPECTED_PORT}, got {port}",
        )
    return host, port


def parse_bridge_url(
    url: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Strictly parse and normalize the bridge base URL.

    Returns ``{"scheme", "host", "port", "base_url", "source"}`` where
    ``host`` is canonicalized to ``127.0.0.1`` and ``port`` to ``8642``.
    """
    env = os.environ if environ is None else environ
    if url is None:
        if "CS2_BRIDGE_URL" in env:
            raw = env["CS2_BRIDGE_URL"]
            source = "CS2_BRIDGE_URL"
            if not isinstance(raw, str) or not raw:
                raise BridgeUrlError("BRIDGE_URL_INVALID", "CS2_BRIDGE_URL is empty")
        else:
            raw = DEFAULT_BRIDGE_URL
            source = "default"
    else:
        raw = url
        source = "argument"
    if not isinstance(raw, str) or not raw:
        raise BridgeUrlError("BRIDGE_URL_INVALID", "BRIDGE_URL must be a non-empty string")
    if any(ch.isspace() for ch in raw) or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise BridgeUrlError("BRIDGE_URL_INVALID", "BRIDGE_URL must not contain whitespace or control characters")
    if "\\" in raw:
        raise BridgeUrlError("BRIDGE_URL_INVALID", "BRIDGE_URL must not contain backslashes")
    try:
        parts = urllib.parse.urlsplit(raw)
    except ValueError as exc:
        raise BridgeUrlError("BRIDGE_URL_INVALID", "malformed BRIDGE_URL") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise BridgeUrlError("BRIDGE_URL_INVALID", "BRIDGE_URL scheme must be http or https")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise BridgeUrlError("BRIDGE_CREDENTIAL_FORBIDDEN", "credentials/userinfo in BRIDGE_URL are forbidden")
    if parts.query or parts.fragment or "?" in raw or "#" in raw:
        raise BridgeUrlError("BRIDGE_URL_INVALID", "BRIDGE_URL must not contain query or fragment")
    if parts.path not in ("", "/"):
        raise BridgeUrlError("BRIDGE_URL_INVALID", "BRIDGE_URL must not contain a path prefix")
    host, port = _split_host_port(parts.netloc, scheme)
    if not _is_loopback_host(host):
        raise BridgeUrlError("BRIDGE_HOST_FORBIDDEN", f"BRIDGE_URL host must be loopback, got {host!r}")
    return {
        "scheme": scheme,
        "host": "127.0.0.1",
        "port": port,
        "base_url": f"{scheme}://127.0.0.1:{port}",
        "source": source,
    }


def normalize_bridge_url(
    url: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    return str(parse_bridge_url(url, environ=environ)["base_url"])


def _validate_request_target(path: Any) -> str:
    if not isinstance(path, str) or not path:
        raise BridgePathError("BRIDGE_PATH_INVALID", "path must be a non-empty string")
    if len(path) > 8192:
        raise BridgePathError("BRIDGE_PATH_INVALID", "path is too long")
    if not path.startswith("/") or path.startswith("//"):
        raise BridgePathError("BRIDGE_PATH_INVALID", "path must start with a single '/'")
    if any(ch.isspace() for ch in path) or any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
        raise BridgePathError("BRIDGE_PATH_INVALID", "path must not contain whitespace or control characters")
    if "\\" in path or "#" in path:
        raise BridgePathError("BRIDGE_PATH_INVALID", "path must not contain backslashes or fragments")
    # An encoded slash can only disguise the route; in the query it is ordinary data such as a line name.
    if re.search(r"%(?:0d|0a|00)", path, re.I) or re.search(r"%(?:2f|5c)", path.partition("?")[0], re.I):
        raise BridgePathError("BRIDGE_PATH_INVALID", "encoded control/slash characters are not allowed in path")
    try:
        parts = urllib.parse.urlsplit(path)
    except ValueError as exc:
        raise BridgePathError("BRIDGE_PATH_INVALID", "malformed request path") from exc
    if parts.scheme or parts.netloc or parts.fragment:
        raise BridgePathError("BRIDGE_PATH_INVALID", "path must be an origin-relative bridge path")
    route = parts.path
    if not route or route == "/":
        raise BridgePathError("BRIDGE_PATH_INVALID", "bridge path route is empty")
    decoded_route = urllib.parse.unquote(route)
    for candidate in (route, decoded_route):
        if any(seg in (".", "..") for seg in candidate.split("/")):
            raise BridgePathError("BRIDGE_PATH_INVALID", "dot segments are not allowed in bridge path")
    return route


def validate_work_order_lock(
    lock_token: str | None,
    *,
    lock_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Validate the active work-order lock for builder-ops requests."""
    if not isinstance(lock_token, str) or not lock_token.strip():
        raise BridgeLockError(
            "BRIDGE_LOCK_TOKEN_REQUIRED",
            "builder-ops requires a token matching the active logs/work-order.lock",
        )
    path = DEFAULT_LOCK_PATH if lock_path is None else Path(lock_path)
    try:
        record = work_order_lock.read_lock(path)
    except work_order_lock.LockError as exc:
        raise BridgeLockError("BRIDGE_LOCK_INVALID", f"invalid work-order lock: {exc}") from exc
    except OSError as exc:
        raise BridgeLockError("BRIDGE_LOCK_INVALID", "cannot read work-order lock") from exc
    if record is None:
        raise BridgeLockError("BRIDGE_LOCK_NOT_HELD", f"work-order lock is not held: {path}")
    if record.get("owner") != WRITER_ROLE:
        raise BridgeLockError("BRIDGE_LOCK_INVALID", "work-order lock owner must be builder-ops")
    for field in ("token", "save_id", "run_id", "wo_id", "timestamp"):
        value = record.get(field)
        if not isinstance(value, str) or not value.strip():
            raise BridgeLockError("BRIDGE_LOCK_INVALID", f"work-order lock field {field} must be a non-empty string")
    if type(record.get("synthetic")) is not bool:
        raise BridgeLockError("BRIDGE_LOCK_INVALID", "work-order lock synthetic must be an explicit boolean")
    revision = record.get("revision")
    if type(revision) is not int or revision < 1:
        raise BridgeLockError("BRIDGE_LOCK_INVALID", "work-order lock revision must be a positive integer (>= 1)")
    if not isinstance(record.get("pid"), int) or isinstance(record.get("pid"), bool):
        raise BridgeLockError("BRIDGE_LOCK_INVALID", "work-order lock pid must be an integer")
    expected = record["token"].encode("utf-8")
    supplied = lock_token.encode("utf-8")
    if not hmac.compare_digest(expected, supplied):
        raise BridgeLockError("BRIDGE_LOCK_TOKEN_MISMATCH", "lock token does not match the active work-order lock")
    summary = {
        "owner": record["owner"],
        "save_id": record["save_id"],
        "run_id": record["run_id"],
        "wo_id": record["wo_id"],
        "synthetic": record["synthetic"],
        "revision": revision,
        "pid": record["pid"],
        "timestamp": record["timestamp"],
        "lock_path": str(path),
    }
    if work_order_lock.LOCAL_TRAFFIC_FIX in record:
        summary[work_order_lock.LOCAL_TRAFFIC_FIX] = record[work_order_lock.LOCAL_TRAFFIC_FIX]
    return summary


def _zones(route: str, target: str, body: Any) -> bool:
    """Whether a build request paints zoning; removing zoning (zone=None) does not count.

    The bridge matches query keys case-insensitively and lets /build/grid take its zones from the body.
    """
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(target).query, keep_blank_values=True)
    painted = [value for key, value in query if key.lower() == "zone" and value not in ("", "None")]
    dezone = any(key.lower() == "zone" and value == "None" for key, value in query)
    return (route == "/build/specialized-area" or route == "/build/zone" and (bool(painted) or not dezone)
            or route == "/build/grid" and (bool(painted) or body not in (None, "", b"")))


def _is_slot_save(target: str) -> bool:
    """存档名是否为回滚脚本管理的槽位。桥不分查询键大小写；重复的键只要有一个命中就算。"""
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(target).query)
    return any(key.lower() == "name" and work_order_lock.is_rollback_slot(value) for key, value in query)


def _rollback_check(route: str, target: str, lock: dict[str, Any], rollback: bool) -> None:
    """读档和槽位存档只能由 rollback_slots.py 发出；其余写请求在回滚没有收尾时一律不放行。"""
    if route == "/game/new":
        raise BridgePathError("BRIDGE_PATH_DENIED", "starting a new map is the mayor's decision; do it in the game's own menu")
    managed = route == "/game/load" or route == "/game/save" and _is_slot_save(target)
    if managed != rollback:
        raise BridgePathError("BRIDGE_ROLLBACK_ONLY", (
            "loading a save and writing pre_wo_slot_1..5 or pre_restore_hold go through scripts/rollback_slots.py"
            if managed else f"path {route!r} is not a rollback request"))
    blocked = None if rollback else work_order_lock.rollback_block(lock, work_order_lock.ledger_path(lock["lock_path"]))
    if blocked:
        raise BridgeLockError("BRIDGE_ROLLBACK_BLOCKED", blocked)


def _local_traffic_check(route: str, target: str, scope: dict[str, Any], body: Any, rollback: bool,
                         definition_baseline: str | None = None) -> None:
    if body is not None:
        raise BridgeRequestError("BRIDGE_BODY_NOT_ALLOWED", "local traffic work-order POST must not include a body")
    if rollback is True and target in {f"/game/save?name={slot}" for slot in work_order_lock.BASELINE_SLOTS}:
        return
    if rollback is False:
        if target == "/sim/control?paused=true":
            return
        if route in (LOCAL_TRAFFIC_PREVIEW, LOCAL_TRAFFIC_REPLACE):
            query = urllib.parse.urlsplit(target).query
            expected = {**scope, "invert": str(scope["invert"]).lower()}
            if definition_baseline is not None:
                expected[ZONE_DEFINITION_PARAM] = definition_baseline
            try:
                actual = urllib.parse.parse_qsl(query, keep_blank_values=True, strict_parsing=True,
                                               errors="strict", max_num_fields=len(expected))
            except ValueError as exc:
                raise BridgeLockError("BRIDGE_LOCAL_TRAFFIC_SCOPE", "invalid local traffic replacement query") from exc
            if len(actual) == len(expected) and dict(actual) == expected:
                return
    raise BridgeLockError("BRIDGE_LOCAL_TRAFFIC_SCOPE", "POST is outside this local traffic work-order's exact scope")


def _hub_joint_check(lock: dict[str, Any], identity: Mapping[str, Any] | None, body: Any) -> None:
    if work_order_lock.LOCAL_TRAFFIC_FIX in lock:
        raise BridgeLockError("BRIDGE_LOCAL_TRAFFIC_SCOPE", "hub preview cannot use a local traffic work-order lock")
    if lock["synthetic"]:
        raise BridgeLockError("BRIDGE_LOCK_SYNTHETIC", "hub preview requires a formal work-order lock with synthetic=false")
    fields = {"save_id", "run_id", "wo_id", "synthetic", "revision"}
    if (not isinstance(identity, Mapping) or identity.keys() != fields
            or any(type(identity[key]) is not type(lock[key]) or identity[key] != lock[key] for key in fields)):
        raise BridgeLockError("BRIDGE_HUB_JOINT_IDENTITY", "hub preview identity must exactly match the active work-order lock")
    if not isinstance(body, dict):
        raise BridgeRequestError("BRIDGE_BODY_INVALID", "hub preview requires a JSON object body")


@dataclass
class _ScopedZoneDispatch:
    token: str
    target: str
    audit_hash: str
    attempt: Path
    attempt_hash: str | None
    used: bool = False
    reserve_ordinary: Callable[[], None] | None = None


ZONE_DEFINITION_PARAM = "approvedDefinitionBaseline"


_SCOPED_ZONE_DISPATCH: ContextVar[_ScopedZoneDispatch | None] = ContextVar("scoped_zone_dispatch", default=None)


def _pilot_reject(reason: str) -> BridgeLockError:
    return BridgeLockError("BRIDGE_PILOT_SCOPE", reason)


def _isolated_zone_reject(reason: str) -> BridgeLockError:
    return BridgeLockError("BRIDGE_ZONE_SCOPE", reason)


@contextmanager
def _scoped_zoning_dispatch(token, binding, details, full, plan_path, approval_path, zones_path, *, admission):
    """Validate the original local pilot and reserve one exact zone request."""
    import city_plan
    import definition_evidence as definitions
    import order_scope
    import plan_rework
    import zoning_pilot as zp

    if _SCOPED_ZONE_DISPATCH.get() is not None:
        raise _pilot_reject("a scoped zoning dispatch is already active")
    baseline = details.get("definition_baseline")
    if admission is None:
        if baseline is None:
            raise _pilot_reject("a scoped live admission or a native zone definition baseline is required")
    elif type(admission) is not order_scope.ScopedZoneAdmission or not admission.matches(full, binding):
        raise _pilot_reject("a matching process-local live admission is required")
    receipt = admission.record if admission is not None else None
    root = DEFAULT_LOCK_PATH.parent.resolve()
    try:
        lock = validate_work_order_lock(token)
        lock_keys = ("save_id", "synthetic", "revision", "run_id", "wo_id")
        if (binding.get("synthetic") is not False or any(lock[k] != binding[k] for k in lock_keys)
                or plan_path.resolve().parent != root / "plans"
                or not zones_path.resolve().is_relative_to(root)):
            raise _pilot_reject("lock or official input paths do not match the authorized pilot")
        plan = plan_rework.expanded(city_plan.load_plan(plan_path))
        proposal = plan["proposal_id"]
        if (plan["save_id"] != binding["save_id"] or plan.get("synthetic") is not False
                or city_plan.plan_sha256(plan) != binding["plan_sha256"]
                or plan_path.resolve() != root / "plans" / f"{proposal}.json"
                or approval_path.resolve() != root / "plans" / f"{proposal}.approval.json"):
            raise _pilot_reject("official plan or approval does not match the approved proposal and save")
        if zp.sha(approval_path) != binding["approval_sha256"] or zp.sha(zones_path) != binding["list_sha256"]:
            raise _pilot_reject("official pilot approval or list changed before dispatch")
        approval = json.loads(approval_path.read_text(encoding="utf-8-sig"))
        first = json.loads(zones_path.read_text(encoding="utf-8-sig"))["batches"][0]
        batch, op = binding["batch_id"], binding["step_id"]
        if (str(first["no"]) != batch or first["zones"] != [op]
                or binding["wo_id"] != f"{proposal}-zones-{zones_path.stem}-{batch}"):
            raise _pilot_reject("official list and lock do not match the authorized single frame")
        zone = next(row for row in plan["zones"] if row["id"] == op)
        phase = zone["phase"]
        if (city_plan.check_approval(plan, approval, phase)
                or receipt is not None and not zone["zone"].casefold().endswith("residential low")):
            raise _pilot_reject("operation is not an approved pilot frame for this audit scope")
        zp.scope(approval, approval_path=approval_path, proposal=proposal, first=(batch, {op: None}),
                 phase=phase, plan_sha=binding["plan_sha256"], list_sha=binding["list_sha256"])
        rect = list(map(city_plan._r, city_plan._rect(zone["rect"])))
        if details["rect"] != rect or details["zone"] != zone["zone"]:
            raise _pilot_reject("zoning operation differs from the approved plan")
        audit_bytes = work_order_lock.DEFAULT_AUDIT_SUMMARY.read_bytes()
        stamp = details["native_send_stamp"]
        if (stamp.get("frame") != binding["frame"] or not isinstance(binding.get("snapshot_sha256"), str)
                or full.get("source_snapshot_sha256") != binding["snapshot_sha256"] or json.loads(audit_bytes) != full):
            raise _pilot_reject("scoped live evidence or matching full audit is missing")
        if receipt is None:
            if blocked := work_order_lock.zoning_block(lock):
                raise BridgeLockError("BRIDGE_BUILD_SCOPE", blocked)
        elif (receipt.get("step") != op or receipt.get("frame") != binding["frame"]
              or not order_scope.zone_candidate(full, {**binding, "run_id": binding["snapshot_run_id"]})):
            raise _pilot_reject("scoped live evidence does not match the approved step and current audit")
        params = {"zone": zone["zone"], **dict(zip(("x1", "z1", "x2", "z2"), rect)), "overwrite": "false"}
        if baseline is not None:
            native_stamp = {"sessionGuid": stamp["session_id"], "loadGeneration": stamp["load_generation"],
                            "frameIndex": stamp["frame"], "editsSinceCheckpoint": stamp["edit_count"]}
            if (not zp.approved_definition_baseline(baseline)
                    or definitions.scene_stamp(baseline) != native_stamp):
                raise _pilot_reject("the native definition baseline does not match the reserved pilot scene")
            params[ZONE_DEFINITION_PARAM] = baseline["sha256"]
        query = urllib.parse.urlencode(params)
        attempt = zp.fence_path(DEFAULT_LOCK_PATH, binding, proposal)
        zp.claim(attempt, DEFAULT_LOCK_PATH, token, binding, {**details, **({"order_scope": receipt} if receipt else {})})
        dispatch = _ScopedZoneDispatch(token, f"/build/zone?{query}", hashlib.sha256(audit_bytes).hexdigest(),
                                       attempt, zp.sha(attempt))
    except BridgeGuardError:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError, StopIteration) as exc:
        raise _pilot_reject(f"could not verify the official scoped zoning attempt: {exc}") from exc
    mark = _SCOPED_ZONE_DISPATCH.set(dispatch)
    try:
        yield
    finally:
        _SCOPED_ZONE_DISPATCH.reset(mark)


def _verify_isolated_dezone_cells(read, expect, baseline) -> dict[str, Any]:
    """Re-read the original approved zone types and unoccupied cells at the dispatch boundary."""
    import definition_evidence as definitions
    import plan_executor as pe
    import zoning_pilot as zp
    from zoning_grid import Grid

    try:
        before = read("/state")
        cells = read("/city/zoning/cells")
        after = read("/state")
        if (zp.paused_stamp(before) != zp.paused_stamp(after)
                or definitions.scene_stamp(before) != definitions.scene_stamp(baseline)):
            raise _isolated_zone_reject("the dezone load, pause, frame or edit count changed before dispatch")
        if (type(cells.get("cellSize")) not in (int, float) or cells["cellSize"] != 8
                or cells.get("stalenessWarning") or cells.get("area") is not None
                or cells.get("truncated", False) is not False):
            raise _isolated_zone_reject("the live dezone grid is incomplete, stale or filtered")
        grid = Grid(cells, validate=True)
        allowed = {name.casefold() for name in expect["from"]}
        x0, z0, x1, z1 = expect["rect"]
        # The bridge reports whole metres. Every cell within the half-metre
        # uncertainty band may be selected by the native full-precision tool.
        possible = grid.inside((x0 - 0.5, z0 - 0.5, x1 + 0.5, z1 + 0.5))
        affected = [cell for cell in possible if cell[2] >= 0]
        if not affected or any(grid.names[cell[2]].casefold() not in allowed for cell in affected):
            raise BridgeLockError("DEZONE_MISMATCH", "a possibly selected cell has an unapproved source zone, or no approved source cells are evidenced")
        if any(cell[3] for cell in possible):
            raise BridgeLockError("NEEDS_APPROVAL", "a possibly selected dezone cell is still occupied")
        certain_count = sum(x0 + 0.5 <= x <= x1 - 0.5 and z0 + 0.5 <= z <= z1 - 0.5
                            for x, z, _, _ in affected)
        return {"frame": baseline["frameIndex"], "certainCells": certain_count, "possibleCells": len(affected),
                "from": sorted({grid.names[cell[2]] for cell in affected})}
    except pe.Halt as exc:
        raise BridgeLockError(exc.code, str(exc.reason)) from exc
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        raise _isolated_zone_reject(f"could not independently verify the live dezone cells: {exc}") from exc


@contextmanager
def _isolated_zone_dispatch(token, order, step, params, *, baseline, summary, lock_order=None, read=None):
    """Reserve only a normal green-audit zone request from the ordinary executor."""
    import jam_tolerance
    import plan_executor as pe
    import zoning_pilot as zp

    if _SCOPED_ZONE_DISPATCH.get() is not None:
        raise _isolated_zone_reject("another isolated zoning dispatch is active")
    try:
        lock = validate_work_order_lock(token)
        expected = order if lock_order is None else lock_order
        identity_keys = ("save_id", "synthetic", "revision", "run_id")
        if (lock["synthetic"] is not False or any(order[k] != lock[k] or expected[k] != lock[k] for k in identity_keys)
                or expected["wo_id"] != lock["wo_id"]
                or order["wo_id"] != lock["wo_id"] and not lock["wo_id"].startswith(f"{order['proposal_id']}-zones-")):
            raise _isolated_zone_reject("the ordinary zone and its active phase or campaign lock disagree")
        _, held = pe._check_order(order)
        if step["source"] in held:
            raise BridgeLockError(pe.MAYOR_HOLD, held[step["source"]])
        kind = step["expect"].get("kind")
        dezone = kind == "dezone"
        if (step is not next((row for row in order["steps"] if row["op_id"] == step["op_id"]), None)
                or step.get("route") != "/build/zone" or kind not in ("zone", "dezone")
                or (step["params"].get("zone") == "None") != dezone
                or dezone and (order["wo_id"] != lock["wo_id"] or read is None
                               or step.get("resolve") != {"kind": "dezone"}
                               or set(step["params"]) != {"zone", "x1", "z1", "x2", "z2"})
                or step.get("state") != "sent" or not zp.approved_definition_baseline(baseline)
                or params != {**step["params"], ZONE_DEFINITION_PARAM: baseline["sha256"]}):
            raise _isolated_zone_reject("the isolated ordinary request differs from its approved zone step")
        audit_bytes = work_order_lock.DEFAULT_AUDIT_SUMMARY.read_bytes()
        audit = json.loads(audit_bytes)
        if (audit.get("audit_scope") != "full" or audit.get("build_scope") != "NORMAL"
                or audit.get("build_allowed") is not True or jam_tolerance.narrow(audit, order) != summary
                or work_order_lock.zoning_block(lock)):
            raise BridgeLockError("BRIDGE_BUILD_SCOPE", "ordinary isolated zoning requires its current green full audit")
        if zp.step_fenced(DEFAULT_LOCK_PATH, order, order["proposal_id"], step):
            raise _isolated_zone_reject("the zone overlaps an unresolved dispatch or a one-shot pilot")
        attempt = zp.isolated_zone_attempt_path(DEFAULT_LOCK_PATH, order, step)
        lock_binding = {key: lock[key] for key in (*identity_keys, "wo_id")}

        def reserve() -> None:
            if zp.isolated_zone_resolved_path(attempt).exists():
                raise _isolated_zone_reject("this exact approved zone attempt was already completed")
            dezone_cells = _verify_isolated_dezone_cells(read, step["expect"], baseline) if dezone else None
            zp.claim(attempt, DEFAULT_LOCK_PATH, token, lock_binding, {
                "proposal_id": order["proposal_id"], "step_id": step["op_id"], "rect": step["expect"]["rect"],
                "plan_sha256": order["plan_sha256"], "phase_wo_id": order["wo_id"],
                "approval_sha256": zp.sha(Path(order["approval"])), "definition_baseline": baseline,
                **({"dezone_cells": dezone_cells,
                    "dezone_approved_from": step["expect"]["from"]} if dezone_cells is not None else {})})

        query = urllib.parse.urlencode({key: str(value).lower() if isinstance(value, bool) else value
                                       for key, value in params.items()})
        dispatch = _ScopedZoneDispatch(token, f"/build/zone?{query}", hashlib.sha256(audit_bytes).hexdigest(),
                                       attempt, None, reserve_ordinary=reserve)
    except pe.Halt as exc:
        raise BridgeLockError(exc.code, str(exc.reason)) from exc
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise _isolated_zone_reject(f"could not verify the official ordinary zone attempt: {exc}") from exc
    mark = _SCOPED_ZONE_DISPATCH.set(dispatch)
    try:
        yield
    finally:
        _SCOPED_ZONE_DISPATCH.reset(mark)


def _ordinary_zone_settlement_lock(order: dict, lock_order: dict | None) -> bool:
    lock = work_order_lock.read_lock(DEFAULT_LOCK_PATH)
    expected = order if lock_order is None else lock_order
    scope = ("save_id", "synthetic", "revision")
    return (lock is not None and all(lock.get(k) == order.get(k) for k in scope)
            and all(lock.get(k) == expected.get(k) for k in (*scope, "run_id", "wo_id"))
            and (lock["wo_id"] == order["wo_id"] or lock["wo_id"].startswith(f"{order['proposal_id']}-zones-")))


def _ordinary_zone_attempt_matches(mark: dict, order: dict, step: dict, *, pending: bool = True) -> bool:
    import definition_evidence as definitions
    import zoning_pilot as zp

    bound = mark["bindings"]
    approval_hash = mark.get("approval_sha256")
    return (isinstance(approval_hash, str) and re.fullmatch(r"[0-9a-f]{64}", approval_hash) is not None
            and (not pending or approval_hash == zp.sha(Path(order["approval"])))
            and all(bound.get(k) == order.get(k) for k in ("save_id", "synthetic", "revision", "run_id"))
            and (bound.get("wo_id") == order["wo_id"]
                 or str(bound.get("wo_id", "")).startswith(f"{order['proposal_id']}-zones-"))
            and (mark.get("proposal_id"), mark.get("step_id"), mark.get("rect")) == (
                order["proposal_id"], step["op_id"], step["expect"]["rect"])
            and (mark.get("phase_wo_id"), mark.get("plan_sha256")) == (order["wo_id"], order["plan_sha256"])
            and definitions.same_baseline(mark.get("definition_baseline"), step["result"].get("placement_definition_baseline")))


def complete_isolated_zone(order: dict, step: dict, *, read, lock_order: dict | None = None) -> bool:
    """Archive the one-shot marker only from complete original proof in the active load."""
    import definition_evidence as definitions
    import plan_executor as pe
    import zoning_pilot as zp

    result = step.get("result") or {}
    readback = result.get("placement_definition_readback") or {}
    if (step.get("state") != "ok" or result.get("isolated_zone_dispatch") is not True
            or not _ordinary_zone_settlement_lock(order, lock_order)):
        return False
    path = zp.isolated_zone_attempt_path(DEFAULT_LOCK_PATH, order, step)
    resolved = zp.isolated_zone_resolved_path(path)
    try:
        pending = path.is_file()
        mark = zp.read_attempt(path if pending else resolved)
        if mark is None or not _ordinary_zone_attempt_matches(mark, order, step, pending=pending):
            return False
        baseline = mark["definition_baseline"]
        response = result.get("response")
        if step["expect"].get("kind") == "dezone":
            cells = mark.get("dezone_cells") or {}
            body = response.get("body") if isinstance(response, dict) else None
            changed = body.get("changedCellCount") if isinstance(body, dict) else None
            if (mark.get("dezone_approved_from") != step["expect"]["from"] or cells.get("frame") != baseline["frameIndex"]
                    or not isinstance(cells.get("from"), list) or not cells["from"]
                    or not all(isinstance(zone, str) and zone.casefold() in {name.casefold() for name in step["expect"]["from"]}
                               for zone in cells["from"])
                    or type(cells.get("certainCells")) is not int or type(cells.get("possibleCells")) is not int
                    or not 0 <= cells["certainCells"] <= cells["possibleCells"]
                    or type(changed) is not int or not 0 < changed <= cells["possibleCells"]):
                return False
        if ((result.get("sent_revision"), result.get("sent_frame")) != (order["revision"], baseline["frameIndex"])
                or not zp._zone_result_matches(response, step["expect"]) or response["body"].get("applied") is not True
                or definitions.operation_scope(response["body"], before=baseline) is None
                or not definitions.same_baseline(baseline, readback.get("definition_scope"))
                or not definitions.same_baseline(baseline, readback.get("tools_baseline"), edit_delta=1)):
            return False
        original_after = definitions.scene_stamp(readback.get("tools_baseline"))
        recorded_after = definitions.scene_stamp(readback.get("scene"))
        if original_after != recorded_after:
            return False
        if not pending:
            return True  # This verified original is already archived. No live-load rebinding is necessary.
        live = definitions.scene_stamp(read("/state"))
        if (live is None or any(live[k] != original_after[k] for k in ("sessionGuid", "loadGeneration"))
                or any(live[k] < original_after[k] for k in ("frameIndex", "editsSinceCheckpoint"))):
            return False
        resolved.parent.mkdir(parents=True, exist_ok=True)
        if resolved.exists():
            raise _isolated_zone_reject("the ordinary zone resolution already exists")
        path.rename(resolved)
        return True
    except (OSError, ValueError, TypeError, KeyError, pe.Halt) as exc:
        raise _isolated_zone_reject(f"could not verify or archive the isolated zone settlement: {exc}") from exc


def refuse_isolated_zone(order: dict, step: dict, *, read, handshake: dict, lock_order: dict | None = None) -> bool:
    """Archive an exact native pre-Apply rejection when independent same-scene proof is complete."""
    import definition_evidence as definitions
    import plan_executor as pe
    import zoning_pilot as zp

    result = step.get("result") or {}
    response = result.get("response") or {}
    body = response.get("body")
    if (step.get("state") != "pending" or result.get("isolated_zone_dispatch") is not True
            or response.get("status") != 409 or not isinstance(body, dict) or body.get("applied") is not False
            or body.get("error") != "scoped_creation_definitions_refused"
            or not _ordinary_zone_settlement_lock(order, lock_order)):
        return False
    path = zp.isolated_zone_attempt_path(DEFAULT_LOCK_PATH, order, step)
    try:
        mark = zp.read_attempt(path)
        if mark is None or not _ordinary_zone_attempt_matches(mark, order, step):
            return False
        before = read("/state")
        tools = read("/build/tools/status", sample="cleanup")
        after = read("/state")
        baseline = mark["definition_baseline"]
        if (not definitions.same_baseline(baseline, definitions.tool_baseline(tools, state=before, handshake=handshake))
                or not definitions.same_baseline(baseline, definitions.tool_baseline(tools, state=after, handshake=handshake))):
            return False
        archive = path.parent.parent / "refused" / (path.name + "-" + zp.sha(path))
        archive.parent.mkdir(parents=True, exist_ok=True)
        if archive.exists():
            raise _isolated_zone_reject("the ordinary zone refusal archive already exists")
        path.rename(archive)
        return True
    except (OSError, ValueError, TypeError, KeyError, pe.Halt) as exc:
        raise _isolated_zone_reject(f"could not verify or archive the isolated zone refusal: {exc}") from exc


def _validate_scoped_zone(dispatch: _ScopedZoneDispatch, path: str, body: Any, lock: dict, token: str | None,
                          audit_summary: str | os.PathLike[str] | None) -> None:
    from zoning_pilot import sha

    reject = _isolated_zone_reject if dispatch.reserve_ordinary is not None else _pilot_reject

    if (dispatch.used or token is None or not hmac.compare_digest(dispatch.token, token)
            or path != dispatch.target or body is not None or audit_summary is not None
            or Path(lock["lock_path"]).resolve() != DEFAULT_LOCK_PATH.resolve() or lock["synthetic"] is not False):
        raise reject("the exact reserved scoped zoning request is unavailable or already used")
    try:
        if (dispatch.attempt_hash is not None and sha(dispatch.attempt) != dispatch.attempt_hash
                or sha(work_order_lock.DEFAULT_AUDIT_SUMMARY) != dispatch.audit_hash):
            raise reject("scoped attempt record or full audit changed before transport")
    except (OSError, ValueError) as exc:
        raise reject(f"could not re-read the scoped attempt record and full audit: {exc}") from exc


def authorize_request(
    method: Any,
    path: Any,
    *,
    role: Any,
    lock_token: str | None = None,
    lock_path: str | os.PathLike[str] | None = None,
    bridge_url: str | None = None,
    environ: Mapping[str, str] | None = None,
    terraform_candidate: bool = False,
    audit_summary: str | os.PathLike[str] | None = None,
    body: Any = None,
    rollback: bool = False,
    local_traffic_execution: bool = False,
    local_traffic_definition_baseline: str | None = None,
    hub_joint_preview: bool = False,
    hub_joint_identity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and authorize a bridge request without performing network I/O.

    ``rollback=True`` is only for scripts/rollback_slots.py; the CLI does not offer it.
    ``local_traffic_execution=True`` is only for the dedicated local traffic runner;
    the CLI does not offer it.
    ``hub_joint_preview=True`` is only for scripts/hub_joint_preview.py and
    requires the runner's matching work-order identity.
    """
    endpoint = parse_bridge_url(bridge_url, environ=environ)
    if not isinstance(method, str) or method not in ("GET", "POST"):
        raise BridgeMethodError("BRIDGE_METHOD_DENIED", f"method must be GET or POST, got {method!r}")
    route = _validate_request_target(path)
    if route == HUB_JOINT_PREVIEW:
        if method != "POST":
            raise BridgeMethodError("BRIDGE_METHOD_DENIED", "hub preview requires POST")
        if path != HUB_JOINT_PREVIEW:
            raise BridgePathError("BRIDGE_PATH_DENIED", "hub preview does not accept a query string")
        if hub_joint_preview is not True:
            raise BridgePathError("BRIDGE_HUB_JOINT_RUNNER_REQUIRED", "use the dedicated hub preview runner")
    elif hub_joint_preview is not False or hub_joint_identity is not None:
        raise BridgePathError("BRIDGE_PATH_DENIED", "hub preview authorization is only for the exact hub preview route")
    if route == ROAD_UTILITY_EVIDENCE:
        if method != "GET":
            raise BridgeMethodError("BRIDGE_METHOD_DENIED", "road utility evidence requires GET")
        if role != "snapshot-analyst":
            raise BridgeAuthError("BRIDGE_ROLE_DENIED", "road utility evidence is only available to snapshot-analyst")
        fields = [field.partition("=") for field in path.partition("?")[2].split("&")]
        if (len(fields) != 2 or {key for key, _, _ in fields} != {"index", "version"}
                or any(not re.fullmatch(r"[1-9][0-9]{0,9}", value) or int(value) > 2147483647
                       for _, _, value in fields)):
            raise BridgeRequestError("BRIDGE_QUERY_INVALID", "road utility evidence requires exactly two positive int32 values: index and version")
    is_traffic_replacement = method == "POST" and route in (LOCAL_TRAFFIC_PREVIEW, LOCAL_TRAFFIC_REPLACE)
    if local_traffic_definition_baseline is not None and (
            local_traffic_execution is not True or method != "POST" or route != LOCAL_TRAFFIC_REPLACE
            or not isinstance(local_traffic_definition_baseline, str)
            or re.fullmatch(r"[0-9a-f]{64}", local_traffic_definition_baseline) is None):
        raise BridgeLockError("BRIDGE_LOCAL_TRAFFIC_SCOPE", "definition baseline requires the exact local replacement runner and SHA-256")
    if local_traffic_execution is True and not is_traffic_replacement:
        raise BridgePathError("BRIDGE_LOCAL_TRAFFIC_SCOPE", "local execution only applies to the road replacement and its preview")
    if terraform_candidate and (method != "POST" or path != TERRAFORM_CANDIDATE_PATH):
        raise BridgePathError("BRIDGE_PATH_DENIED", "terraform candidate only permits POST /build/terraform")
    if not isinstance(role, str) or role not in ALLOWED_ROLES:
        raise BridgeAuthError(
            "BRIDGE_ROLE_DENIED",
            f"role {role!r} is not authorized for bridge HTTP; allowed: "
            f"{sorted(READ_ONLY_ROLES)} for read-only GET and {WRITER_ROLE} for locked POST",
        )
    lock_summary: dict[str, Any] | None = None
    if method == "GET":
        if role not in READ_ONLY_ROLES:
            if lock_token is None:
                raise BridgeAuthError(
                    "BRIDGE_ROLE_DENIED",
                    "GET is allowed only to authorized read-only roles: " + ", ".join(sorted(READ_ONLY_ROLES))
                    + f"; {WRITER_ROLE} must present its work-order lock token",
                )
            lock_summary = validate_work_order_lock(lock_token, lock_path=lock_path)
        if route not in READ_ONLY_GET_PATHS:
            if route in MUTATING_POST_PATHS:
                raise BridgeMethodError(
                    "BRIDGE_METHOD_DENIED",
                    f"mutating path {route!r} requires POST by builder-ops under work-order lock",
                )
            raise BridgePathError("BRIDGE_PATH_DENIED", f"path {route!r} is not in the read-only GET whitelist")
        authorization = "builder_locked_get" if lock_summary else "read_only_get"
    else:  # POST
        if role != WRITER_ROLE:
            raise BridgeAuthError(
                "BRIDGE_ROLE_DENIED",
                f"POST to bridge is allowed only to {WRITER_ROLE} under work-order lock",
            )
        if route not in MUTATING_POST_PATHS and route != HUB_JOINT_PREVIEW and not terraform_candidate:
            raise BridgePathError("BRIDGE_PATH_DENIED", f"path {route!r} is not in the known mutating POST whitelist")
        lock_summary = validate_work_order_lock(lock_token, lock_path=lock_path)
        if route == HUB_JOINT_PREVIEW:
            _hub_joint_check(lock_summary, hub_joint_identity, body)
        scope = lock_summary.get(work_order_lock.LOCAL_TRAFFIC_FIX)
        if scope is not None:
            if is_traffic_replacement and local_traffic_execution is not True:
                raise BridgeLockError("BRIDGE_LOCAL_TRAFFIC_EXECUTION_REQUIRED", "use the dedicated local traffic runner for preview and replacement")
            _local_traffic_check(route, path, scope, body, rollback, local_traffic_definition_baseline)
        elif local_traffic_execution is True:
            raise BridgeLockError("BRIDGE_LOCAL_TRAFFIC_SCOPE", "local traffic execution requires a scoped work-order lock")
        _rollback_check(route, path, lock_summary, rollback)
        dispatch = _SCOPED_ZONE_DISPATCH.get() if route == "/build/zone" else None
        authorization = "builder_locked_post"
        if dispatch is not None:
            _validate_scoped_zone(dispatch, path, body, lock_summary, lock_token, audit_summary)
            authorization = "builder_isolated_zone_post" if dispatch.reserve_ordinary is not None else "builder_scoped_pilot_post"
        else:
            if route == "/build/zone" and any(key.casefold() == ZONE_DEFINITION_PARAM.casefold() for key, _ in
                                              urllib.parse.parse_qsl(urllib.parse.urlsplit(path).query, keep_blank_values=True)):
                raise _isolated_zone_reject("the native definition baseline is only accepted for its reserved zoning dispatch")
            blocked = work_order_lock.zoning_block(lock_summary, audit_summary) if _zones(route, path, body) else None
            if blocked:
                raise BridgeLockError("BRIDGE_BUILD_SCOPE", blocked)
        if terraform_candidate and lock_summary["synthetic"]:
            raise BridgeLockError("BRIDGE_LOCK_SYNTHETIC", "terraform candidate requires a formal work-order lock with synthetic=false")
    return {
        "allowed": True,
        "role": role,
        "method": method,
        "path": path,
        "route": route,
        "url": f"{endpoint['base_url']}{path}",
        "bridge": {"scheme": endpoint["scheme"], "host": endpoint["host"], "port": endpoint["port"]},
        "authorization": authorization,
        "lock": lock_summary,
    }


def _serialize_body(body: Any) -> tuple[bytes | None, str | None]:
    if body is None:
        return None, None
    if isinstance(body, (dict, list)):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        content_type = "application/json"
    elif isinstance(body, str):
        data = body.encode("utf-8")
        content_type = "application/json" if body.lstrip().startswith(("{", "[")) else "text/plain; charset=utf-8"
    elif isinstance(body, (bytes, bytearray)):
        data = bytes(body)
        content_type = "application/octet-stream"
    else:
        raise BridgeRequestError("BRIDGE_BODY_INVALID", "request body must be str, bytes, dict, list, or None")
    if len(data) > MAX_BODY_BYTES:
        raise BridgeRequestError("BRIDGE_BODY_TOO_LARGE", f"request body exceeds {MAX_BODY_BYTES} bytes")
    return data, content_type


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        raise BridgeTransportError("BRIDGE_REDIRECT_BLOCKED", "bridge redirects are not allowed")


def _urllib_transport(
    *,
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: bytes | None,
    timeout: float,
    preserve_http_error: bool = False,
) -> dict[str, Any]:
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    # Disable environment proxies and redirects so loopback/token traffic never leaks.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
    try:
        try:
            response = opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if not preserve_http_error:
                exc.close()
                raise BridgeTransportError("BRIDGE_HTTP_ERROR", f"bridge returned HTTP {exc.code}") from exc
            response = exc
        with response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                # A cut-off body would look like a complete but malformed answer.
                raise BridgeTransportError(
                    "BRIDGE_RESPONSE_TOO_LARGE", f"bridge response exceeds {MAX_RESPONSE_BYTES} bytes")
            return {"status": int(response.status), "body": raw.decode("utf-8", "replace")}
    except urllib.error.URLError as exc:
        raise BridgeTransportError("BRIDGE_UNREACHABLE", f"cannot reach bridge: {exc.reason}") from exc
    except TimeoutError as exc:
        raise BridgeTransportError("BRIDGE_TIMEOUT", "bridge request timed out") from exc
    except (http.client.HTTPException, OSError) as exc:
        # The game quit after accepting the connection; urllib leaves these unwrapped.
        raise BridgeTransportError("BRIDGE_UNREACHABLE", f"bridge dropped the connection: {exc!r}") from exc


def guarded_request(
    method: Any,
    path: Any,
    *,
    role: Any,
    lock_token: str | None = None,
    lock_path: str | os.PathLike[str] | None = None,
    bridge_url: str | None = None,
    body: Any = None,
    timeout: float = 12.0,
    transport: Callable[..., Any] | None = None,
    environ: Mapping[str, str] | None = None,
    terraform_candidate: bool = False,
    return_http_error: bool = False,
    rollback: bool = False,
    local_traffic_execution: bool = False,
    local_traffic_definition_baseline: str | None = None,
    hub_joint_preview: bool = False,
    hub_joint_identity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Authorize and optionally execute a bridge request via the given transport.

    By default an HTTP error status raises ``BRIDGE_HTTP_ERROR`` without the body.
    ``return_http_error=True`` returns its status and body instead, so the caller can
    see why the bridge refused.

    Tests must pass a fake ``transport`` (or use ``authorize_request``) so no
    real machine request is made. The default transport is urllib restricted to
    the normalized loopback URL with proxies and redirects disabled.
    """
    auth = authorize_request(
        method,
        path,
        role=role,
        lock_token=lock_token,
        lock_path=lock_path,
        bridge_url=bridge_url,
        environ=environ,
        terraform_candidate=terraform_candidate,
        body=body,
        rollback=rollback,
        local_traffic_execution=local_traffic_execution,
        local_traffic_definition_baseline=local_traffic_definition_baseline,
        hub_joint_preview=hub_joint_preview,
        hub_joint_identity=hub_joint_identity,
    )
    if (transport is None and auth["route"] == HUB_JOINT_PREVIEW
            and Path(auth["lock"]["lock_path"]).resolve() != DEFAULT_LOCK_PATH.resolve()):
        raise BridgeLockError("BRIDGE_LOCK_INVALID", "hub preview against the game requires the repository work-order lock")
    if transport is None and auth["route"] in ("/game/save", "/game/load") and auth["lock"]["synthetic"]:
        raise BridgeLockError("BRIDGE_LOCK_SYNTHETIC", "a synthetic work order must not save or load the real game")
    local_traffic_scope = (auth["lock"] or {}).get(work_order_lock.LOCAL_TRAFFIC_FIX)
    if transport is None and local_traffic_scope is not None and method == "POST" and auth["lock"]["synthetic"]:
        raise BridgeLockError("BRIDGE_LOCK_SYNTHETIC", "a synthetic local traffic work order must not write to the real game")
    if method == "GET":
        if body is not None:
            raise BridgeRequestError("BRIDGE_BODY_NOT_ALLOWED", "GET request must not include a body")
        data, content_type = None, None
    else:
        if terraform_candidate and not isinstance(body, dict):
            raise BridgeRequestError("BRIDGE_BODY_INVALID", "terraform candidate requires a JSON object body")
        data, content_type = _serialize_body(body)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < float(timeout) <= 120:
        raise BridgeRequestError("BRIDGE_TIMEOUT_INVALID", "timeout must be a number in (0, 120] seconds")
    headers: dict[str, str] = {"Accept": "application/json"}
    if content_type:
        headers["Content-Type"] = content_type
    env = os.environ if environ is None else environ
    bridge_token = env.get("CS2MCP_TOKEN")
    if isinstance(bridge_token, str) and bridge_token.strip():
        headers["X-CS2MCP-Token"] = bridge_token.strip()
    request = dict(method=method, url=auth["url"], headers=headers, body=data, timeout=float(timeout))
    if local_traffic_scope is not None and auth["route"] == LOCAL_TRAFFIC_REPLACE:
        try:
            work_order_lock.claim_local_traffic_replace(lock_token, local_traffic_scope, lock_path=auth["lock"]["lock_path"])
        except work_order_lock.LocalTrafficReplaceUsedError as exc:
            raise BridgeLockError("BRIDGE_LOCAL_TRAFFIC_ALREADY_ATTEMPTED", str(exc)) from exc
        except work_order_lock.LockError as exc:
            raise BridgeLockError("BRIDGE_LOCK_INVALID", str(exc)) from exc
    if auth["authorization"] in ("builder_scoped_pilot_post", "builder_isolated_zone_post"):
        dispatch = _SCOPED_ZONE_DISPATCH.get()
        _validate_scoped_zone(dispatch, path, body, validate_work_order_lock(lock_token), lock_token, None)
        try:
            if dispatch.reserve_ordinary is not None:
                dispatch.reserve_ordinary()
            else:
                fd = os.open(dispatch.attempt.with_suffix(".sent"), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
        except (OSError, ValueError) as exc:
            reject = _isolated_zone_reject if dispatch.reserve_ordinary is not None else _pilot_reject
            raise reject("the reserved zoning dispatch was already used or could not be recorded") from exc
        dispatch.used = True
    if transport is None:
        response = _urllib_transport(**request, preserve_http_error=terraform_candidate or return_http_error)
    else:
        response = transport(**request)
    result: dict[str, Any] = {"executed": True, "authorization": auth}
    if isinstance(response, dict):
        result.update(response)
    else:
        result["response"] = response
    return result


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Controlled CS2 bridge HTTP guard (cooperative execution boundary; validate-only by default)"
    )
    parser.add_argument("--role", required=True, help="snapshot-analyst | carto-visual-inspector | builder-ops")
    parser.add_argument("--method", required=True, help="GET or POST")
    parser.add_argument("--path", required=True, help="bridge path, e.g. /city/overview or /sim/control?speed=0")
    parser.add_argument("--lock-token", default=None, help="active work-order lock token (required for builder-ops POST)")
    parser.add_argument("--body", default=None, help="POST body (JSON string or text); GET must not have a body")
    parser.add_argument("--timeout", type=float, default=12.0, help="request timeout seconds in (0, 120]")
    parser.add_argument("--execute", action="store_true", help="send the HTTP request after authorization (default: no network)")
    parser.add_argument("--terraform-candidate", action="store_true",
                        help="authorize only POST /build/terraform; read lock_token and body as JSON on stdin")
    return parser


def _terraform_stdin() -> tuple[str, dict[str, Any]]:
    max_input = MAX_BODY_BYTES + 1024
    data = sys.stdin.buffer.read(max_input + 1)
    if len(data) > max_input:
        raise BridgeRequestError("BRIDGE_BODY_TOO_LARGE", "terraform candidate stdin exceeds the input limit")
    try:
        payload = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise BridgeRequestError("BRIDGE_BODY_INVALID", "terraform candidate stdin must contain UTF-8 JSON") from exc
    if (not isinstance(payload, dict) or set(payload) != {"lock_token", "body"}
            or not isinstance(payload["lock_token"], str) or not isinstance(payload["body"], dict)):
        raise BridgeRequestError("BRIDGE_BODY_INVALID", "terraform candidate stdin requires lock_token and an object body")
    return payload["lock_token"], payload["body"]


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        lock_token, body = args.lock_token, args.body
        if args.terraform_candidate:
            if lock_token is not None or body is not None:
                raise BridgeRequestError("BRIDGE_BODY_INVALID", "terraform candidate accepts lock_token and body only on stdin")
            lock_token, body = _terraform_stdin()
        if args.execute:
            result = guarded_request(
                args.method,
                args.path,
                role=args.role,
                lock_token=lock_token,
                body=body,
                timeout=args.timeout,
                terraform_candidate=args.terraform_candidate,
            )
            if args.terraform_candidate:
                result = {"http_status": result["status"], "body": result["body"], "request_sent": True}
        else:
            auth = authorize_request(
                args.method,
                args.path,
                role=args.role,
                lock_token=lock_token,
                terraform_candidate=args.terraform_candidate,
                body=body,
            )
            if args.method == "GET" and body is not None:
                raise BridgeRequestError("BRIDGE_BODY_NOT_ALLOWED", "GET request must not include a body")
            if args.method == "POST":
                _serialize_body(body)
                if isinstance(args.timeout, bool) or not 0 < float(args.timeout) <= 120:
                    raise BridgeRequestError("BRIDGE_TIMEOUT_INVALID", "timeout must be a number in (0, 120] seconds")
            result = {"dry_run": True, "executed": False, **auth}
        print(json.dumps(result, ensure_ascii=args.terraform_candidate, indent=None if args.terraform_candidate else 2))
        return 0
    except BridgeGuardError as exc:
        result = {"error": exc.code, "detail": str(exc)}
        if args.terraform_candidate:
            result.update(http_status=None, request_sent=None if isinstance(exc, BridgeTransportError) else False)
            print(json.dumps(result))
        else:
            print(json.dumps(result, ensure_ascii=False), file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # fail closed without echoing input/tokens
        result = {"error": "BRIDGE_GUARD_INTERNAL_ERROR", "detail": type(exc).__name__}
        if args.terraform_candidate:
            result.update(http_status=None, request_sent=None)
            print(json.dumps(result))
        else:
            print(json.dumps(result, ensure_ascii=False), file=sys.stderr)
        return 1


__all__ = [
    "ALLOWED_ROLES",
    "BridgeAuthError",
    "BridgeGuardError",
    "BridgeLockError",
    "BridgeMethodError",
    "BridgePathError",
    "BridgeRequestError",
    "BridgeTransportError",
    "BridgeUrlError",
    "DEFAULT_BRIDGE_URL",
    "DEFAULT_LOCK_PATH",
    "EXPECTED_PORT",
    "HUB_JOINT_PREVIEW",
    "MUTATING_POST_PATHS",
    "PREVIEW_POST_PATHS",
    "READ_ONLY_GET_PATHS",
    "READ_ONLY_ROLES",
    "TERRAFORM_CANDIDATE_PATH",
    "WRITER_ROLE",
    "authorize_request",
    "guarded_request",
    "main",
    "normalize_bridge_url",
    "parse_bridge_url",
    "validate_work_order_lock",
]

if __name__ == "__main__":
    raise SystemExit(main())
