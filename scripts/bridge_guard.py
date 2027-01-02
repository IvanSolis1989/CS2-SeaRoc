#!/usr/bin/env python3
"""Controlled HTTP wrapper for the local CS2MCP bridge.

This module is the single sanctioned HTTP path for cooperative project roles:

- Read-only GET: explicit whitelist for authorized read-only roles
  (``snapshot-analyst`` and ``carto-visual-inspector``). ``builder-ops`` may read the
  same whitelist only while it holds the work-order lock and presents its token, so a
  running work order can check what the game actually built.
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
import functools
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
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple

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

TRAFFIC_CONTROLS = ("lanes", "signals")
TRAFFIC_GET_PATHS = frozenset(f"/next/traffic/{control}" for control in TRAFFIC_CONTROLS)
TRAFFIC_PREVIEW_PATHS = frozenset(f"/build/preview/traffic/{control}" for control in TRAFFIC_CONTROLS)
TRAFFIC_APPLY_PATHS = frozenset(f"/build/traffic/{control}" for control in TRAFFIC_CONTROLS)
TRAFFIC_UNDO_PATHS = frozenset(f"{path}/undo" for path in TRAFFIC_APPLY_PATHS)
TRAFFIC_REFRESH_PATHS = frozenset({"/build/traffic/lanes/refresh"})
# 都会改动路口或重算车道：只放行本次选中的已批步骤。
TRAFFIC_STEP_PATHS = TRAFFIC_APPLY_PATHS | TRAFFIC_UNDO_PATHS | TRAFFIC_REFRESH_PATHS
NEXT_FEED_GET_PATHS = frozenset({"/next/entities", "/next/changes", "/next/design-prefabs"})
NEXT_READ_ONLY_GET_PATHS = NEXT_FEED_GET_PATHS | TRAFFIC_GET_PATHS

# Read-only GET routes from the CS2MCP bridge route table (RequestHandlers.cs).
READ_ONLY_GET_PATHS = NEXT_READ_ONLY_GET_PATHS | frozenset({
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
    "/city/loan",
    "/city/fees",
    "/city/objects",
    "/city/decor",
    # Only the candidate bridge serves the Placemaker readbacks; others answer 404.
    "/placemaker/status",
    "/placemaker/recipes",
    "/placemaker/groups",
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
    "/build/batch/status",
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
    "/city/households/move-out",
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
PREVIEW_POST_PATHS = TRAFFIC_PREVIEW_PATHS | frozenset({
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
    "/build/preview/zone/batch",
})

# 整批作业：一批已批步骤在桥内逐件连着做。预演和正式都只放行绑定过的正文；取消只会少做，持锁就能发。
BUILD_BATCH_PATH = "/build/batch"
BUILD_BATCH_PREVIEW_PATH = "/build/preview/batch"
BUILD_BATCH_STATUS_PATH = "/build/batch/status"
BUILD_BATCH_CANCEL_PATH = "/build/batch/cancel"
BUILD_BATCH_PATHS = frozenset({BUILD_BATCH_PATH, BUILD_BATCH_PREVIEW_PATH})
HOUSEHOLD_MOVE_OUT_PATH = "/city/households/move-out/set"  # 离家空房门槛，只准 household_release.py 写

# 小品和铺面的整批放置与撤除：预演和正式都只放行 scripts/decor.py 按正文绑定过的请求。
DECOR_PLACE_PATH = "/build/decor/batch"
DECOR_PLACE_PREVIEW_PATH = "/build/preview/decor/batch"
DECOR_REMOVE_PATH = "/build/decor/remove"
DECOR_REMOVE_PREVIEW_PATH = "/build/preview/decor/remove"
# 桥直接驱动 Placemaker 的四条写路由走同一种正文绑定。
PLACEMAKER_PREVIEW_PATH = "/build/preview/placemaker"
PLACEMAKER_CONFIRM_PATH = "/build/placemaker/confirm"
PLACEMAKER_CANCEL_PATH = "/build/placemaker/cancel"
PLACEMAKER_REMOVE_PATH = "/build/placemaker/remove"
PLACEMAKER_PATHS = frozenset({PLACEMAKER_PREVIEW_PATH, PLACEMAKER_CONFIRM_PATH, PLACEMAKER_CANCEL_PATH,
                              PLACEMAKER_REMOVE_PATH})
DECOR_PATHS = frozenset({DECOR_PLACE_PATH, DECOR_PLACE_PREVIEW_PATH, DECOR_REMOVE_PATH,
                         DECOR_REMOVE_PREVIEW_PATH}) | PLACEMAKER_PATHS

# Known mutating POST routes (must match IsMutatingPath / RequestHandlers.cs).
MUTATING_POST_PATHS = PREVIEW_POST_PATHS | TRAFFIC_STEP_PATHS | BUILD_BATCH_PATHS | DECOR_PATHS | frozenset({
    BUILD_BATCH_CANCEL_PATH,
    HOUSEHOLD_MOVE_OUT_PATH,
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
    "/build/zone/batch",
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
    return {
        "owner": record["owner"],
        "save_id": record["save_id"],
        "run_id": record["run_id"],
        "wo_id": record["wo_id"],
        "synthetic": record["synthetic"],
        "revision": revision,
        "pid": record["pid"],
        "timestamp": record["timestamp"],
        "lock_path": str(path),
        **({"traffic_test": True} if record.get("traffic_test") is True else {}),
    }


def _zones(route: str, target: str, body: Any) -> bool:
    """Whether a build request paints zoning; removing zoning (zone=None) does not count.

    The bridge matches query keys case-insensitively and lets /build/grid take its zones from the body.
    /build/zone/batch cannot remove zoning at all.
    """
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(target).query, keep_blank_values=True)
    painted = [value for key, value in query if key.lower() == "zone" and value not in ("", "None")]
    dezone = any(key.lower() == "zone" and value == "None" for key, value in query)
    return (route in ("/build/specialized-area", ZONE_BATCH_PATH) or route == "/build/zone" and (bool(painted) or not dezone)
            or route == "/build/grid" and (bool(painted) or body not in (None, "", b"")))


def _job_zone(name: str) -> bool:
    folded = name.casefold()
    words = set(re.findall(r"[a-z]+", folded))
    return bool(words & {"industrial", "commercial"}) and not any(
        kind in folded for kind in ("residential", "housing", "office", "mixed"))


def _audited_zone(name: str) -> bool:
    """高层办公、各档密度的住宅和混合住宅：绑了已批步骤也仍核体检的采集。低密办公和廉租不算。"""
    words = set(re.findall(r"[a-z]+", name.casefold()))
    density = words & {"high", "medium", "low", "mixed"}
    return "lowrent" not in words and (
        "residential" in words and len(density) == 1 or "office" in words and density == {"high"})


def _approved_zone(name: str) -> bool:
    """能凭已批方案的步骤绑定的分区。"""
    return _job_zone(name) or _audited_zone(name)


_EXTRACTION_ROUTE = "/build/specialized-area"
_EXTRACTION_RESOLUTION = {
    ("extractor", "lot_road"): frozenset({"road", "side", "t"}),
    ("extractor_area", "extractor"): frozenset({"building"}),
}


def _extraction_resolution(step: dict[str, Any]) -> frozenset[str]:
    if step["route"] != _EXTRACTION_ROUTE:
        return frozenset()
    return _EXTRACTION_RESOLUTION.get((step["expect"]["kind"], (step.get("resolve") or {}).get("kind")), frozenset())


def _plan_zone_step(step: dict[str, Any]) -> bool:
    """可由批准工单绑定的商工、高层办公、住宅划区或专门化工业步骤。"""
    return (step["route"] == "/build/zone" and step["expect"]["kind"] == "zone"
            and _approved_zone(step["expect"]["zone"])) or bool(_extraction_resolution(step))


def _audited_zone_step(step: dict[str, Any]) -> bool:
    return step["expect"]["kind"] == "zone" and _audited_zone(step["expect"]["zone"])


class _PlanZoneStep(NamedTuple):
    op_id: str
    route: str
    params: tuple[tuple[str, str], ...]
    resolve_keys: frozenset[str]
    resolved: tuple[tuple[str, str], ...] = ()


class _PlanZoneScope(NamedTuple):
    lock: tuple[tuple[str, Any], ...]
    token_fingerprint: bytes
    steps: tuple[_PlanZoneStep, ...]


class _PlanZoneRequest(NamedTuple):
    scope: _PlanZoneScope
    op_id: str | tuple[str, ...]  # 整批划区给出正文里的全部步骤编号，次序相同
    target: str


def _token_fingerprint(lock_token: str | None) -> bytes:
    return hashlib.sha256((lock_token or "").encode("utf-8")).digest()


def _plan_zone_scope(lock: dict[str, Any], fixed: list[dict[str, Any]], op_ids: frozenset[str],
                     lock_token: str | None) -> _PlanZoneScope:
    """只从计划执行器已经核过批准和写锁的原始步骤生成进程内绑定。"""
    return _PlanZoneScope(tuple(sorted(lock.items())), _token_fingerprint(lock_token), tuple(
        _PlanZoneStep(step["op_id"], step["route"], tuple(sorted((key, str(value)) for key, value in step["params"].items())),
                      _extraction_resolution(step))
        for step in fixed if step["op_id"] in op_ids and _plan_zone_step(step)))


def _bind_plan_zone_resolution(scope: _PlanZoneScope, op_id: str, resolved: dict[str, Any]) -> _PlanZoneScope:
    """绑定同一步现地解析的版本化实体和位置参数，禁止用它替换原批参数。"""
    steps = []
    for step in scope.steps:
        if step.op_id == op_id and step.resolve_keys:
            exact = resolved.keys() == step.resolve_keys and step.resolve_keys.isdisjoint(dict(step.params))
            step = step._replace(resolved=tuple(sorted((key, str(value)) for key, value in resolved.items())) if exact else ())
        steps.append(step)
    return scope._replace(steps=tuple(steps))


ZONE_BATCH_PATH = "/build/zone/batch"
ZONE_BATCH_MAX = 500  # 桥最多收 2000；结果不明时整批都要人工对账，先少发些
_ZONE_BATCH_KEYS = {"x0": "x1", "z0": "z1", "x1": "x2", "z1": "z2"}  # 整批正文的坐标名 → 单框请求的参数名


def zone_batch_body(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """整批划区的规范正文，只由步骤参数生成；守卫按同一写法逐项核对。"""
    return {"zones": [{"op": step["op_id"], "zone": step["params"]["zone"],
                       **{key: step["params"][name] for key, name in _ZONE_BATCH_KEYS.items()}} for step in steps]}


def _matches_zone_batch(request: _PlanZoneRequest, target: str, body: Any) -> bool:
    """正文每一项都要和绑定的同编号步骤逐字段相同；有一项对不上，整批不算。"""
    rows = body.get("zones") if isinstance(body, dict) and body.keys() == {"zones"} else None
    if target != ZONE_BATCH_PATH or not isinstance(rows, list) or not 1 <= len(rows) <= ZONE_BATCH_MAX:
        return False
    bound = {step.op_id: step.params for step in request.scope.steps if step.route == "/build/zone"}
    for row in rows:
        if (not isinstance(row, dict) or row.keys() != {"op", "zone", *_ZONE_BATCH_KEYS}
                or type(row["op"]) is not str or type(row["zone"]) is not str or not _approved_zone(row["zone"])
                or any(type(row[key]) not in (int, float) for key in _ZONE_BATCH_KEYS)):
            return False
        actual = {"zone": row["zone"], **{name: str(row[key]) for key, name in _ZONE_BATCH_KEYS.items()}}
        if bound.get(row["op"]) != tuple(sorted(actual.items())):
            return False
    ops = tuple(row["op"] for row in rows)
    return len(set(ops)) == len(ops) and request.op_id == ops


def _matches_plan_zone(request: _PlanZoneRequest | None, route: str, target: str, body: Any, lock: dict[str, Any],
                       lock_token: str | None) -> bool:
    if (type(request) is not _PlanZoneRequest or type(request.scope) is not _PlanZoneScope
            or request.target != target
            or request.scope.lock != tuple(sorted(lock.items()))
            or not hmac.compare_digest(request.scope.token_fingerprint, _token_fingerprint(lock_token))):
        return False
    if route == ZONE_BATCH_PATH:
        return _matches_zone_batch(request, target, body)
    if body is not None:
        return False
    matched = [step for step in request.scope.steps if step.op_id == request.op_id and step.route == route]
    if len(matched) != 1:
        return False
    [step] = matched
    if step.resolve_keys and not step.resolved:
        return False
    actual = urllib.parse.parse_qsl(urllib.parse.urlsplit(target).query, keep_blank_values=True)
    # 专门化工业沿用同路由原生预演，允许的执行器选项不参与方案参数比较。
    if route == _EXTRACTION_ROUTE and ("dryRun", "true") in actual:
        actual.remove(("dryRun", "true"))
    elif ("allowDemolish", "true") in actual:
        actual.remove(("allowDemolish", "true"))
    return sorted(actual) == sorted((*step.params, *step.resolved)) and (route != "/build/zone" or any(
        key == "zone" and _approved_zone(value) for key, value in actual))


class _DecorRequest(NamedTuple):
    lock: tuple[tuple[str, Any], ...]
    token_fingerprint: bytes
    target: str
    body_digest: bytes


def _body_digest(body: Any) -> bytes:
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).digest()


def _decor_request(lock: dict[str, Any], lock_token: str | None, target: str, body: Any) -> _DecorRequest:
    """只给 scripts/decor.py 用：正文由它从装饰文件或账本生成，绑定本次写锁、路由和正文全文。"""
    return _DecorRequest(tuple(sorted(lock.items())), _token_fingerprint(lock_token), target, _body_digest(body))


def _matches_decor(request: _DecorRequest | None, route: str, target: str, body: Any, lock: dict[str, Any],
                   lock_token: str | None) -> bool:
    # target 必须就是路由本身：桥认 force、ignoreErrors 这类查询参数，一律不放行。
    if (type(request) is not _DecorRequest or route != target or request.target != target or not isinstance(body, dict)
            or request.lock != tuple(sorted(lock.items()))
            or not hmac.compare_digest(request.token_fingerprint, _token_fingerprint(lock_token))):
        return False
    try:
        digest = _body_digest(body)
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(request.body_digest, digest)


def _zoning_refusal(route: str, target: str, body: Any, plan_zone: _PlanZoneRequest | None, lock: dict[str, Any],
                    lock_token: str | None, audit_summary: str | os.PathLike[str] | None) -> str | None:
    """划区为什么不放行，或 None。体检结论不拦；已批的商工和开采区步骤不看体检，其余仍要本存档本 revision 的体检，没有居民的新图仍先建水电。"""
    if not _zones(route, target, body):
        return None
    if route == _EXTRACTION_ROUTE and plan_zone is None and lock["synthetic"] is False:  # 市长 2027-01-02「没批过，去掉」：开采区不看全城体检
        return None
    if not _matches_plan_zone(plan_zone, route, target, body, lock, lock_token):
        return work_order_lock.zoning_block(lock, audit_summary)
    names = ([row["zone"] for row in body["zones"]] if route == ZONE_BATCH_PATH else
             [value for key, value in urllib.parse.parse_qsl(urllib.parse.urlsplit(target).query) if key == "zone"])
    return work_order_lock.zoning_block(lock, audit_summary) if any(map(_audited_zone, names)) else None


# 整批作业收的步骤种类。划区和交通控制有各自的绑定和门禁，路网有成片接口，都不进这里；买地、立交和开采区仍逐件。
_BUILD_BATCH_STEPS = frozenset({
    ("/build/place", "building"), ("/build/place/shoreline", "building"), ("/build/building-upgrade", "building_upgrade"),
    ("/transit/stops/place", "transit_stop"), ("/build/junction", "junction"),
    ("/build/upgrade", "upgrade"), ("/build/road/replace", "approach"), ("/build/road/replace", "roadwork_replace"),
    ("/build/net/replace", "roadwork_replace"), ("/build/demolish", "roadwork_demolish"), ("/build/demolish", "dezone_demolish"),
    ("/transit/lines/create", "transit_line"), ("/transit/routes/create", "transit_line"), ("/transit/lines/delete", "line_removed"),
    ("/transit/lines/policies/set", "line_setting"), ("/transit/lines/vehicles/set", "line_setting"),
    ("/build/district", "district"), ("/district/policies/set", "district_policy"), ("/build/district/reshape", "district_shape"),
    ("/build/district/rename", "district_renamed"), ("/build/district/delete", "district_removed"),
    ("/city/taxes/set", "setting"), ("/city/taxes/resource", "setting"), ("/city/service-budgets/set", "setting"),
    ("/city/fees/set", "setting"), ("/city/policies/set", "setting"),
    (TERRAFORM_CANDIDATE_PATH, "terrain"),
})
LINE_POLICIES = {"fare": "Route Ticket Price", "vehicle_adjustment": "Route Vehicle Count"}  # 线路面板的票价和车辆数滑块
TERRAIN_POINTS_MAX = 64  # TerraformParameters.cs 的 MaxPoints：一件地形最多这么多刷点
BUILD_BATCH_MAX = 500  # BuildBatchRequest.cs 的 MaxItems
BUILD_BATCH_DEMOLISH_MAX = 200  # 桥的预演回执最多列这么多，超过就看不全


class _PlanBatchStep(NamedTuple):
    op_id: str
    route: str
    params: tuple[tuple[str, str], ...]
    resolve_keys: frozenset[str]
    sides: tuple[str, ...] = ()  # 道路升级的 side 随现场路段的走向换左右，只许取这几个
    bodies: tuple[dict[str, Any], ...] = ()  # 地形步骤的正文，每份一件


class _PlanBatchScope(NamedTuple):
    lock: tuple[tuple[str, Any], ...]
    token_fingerprint: bytes
    steps: tuple[_PlanBatchStep, ...]


class BuildBatchItem(NamedTuple):
    """一件里除批准参数以外的部分：现场解析的参数、预演认过的拆除清单、要不要带 allowDemolish。"""
    op_id: str
    resolved: tuple[tuple[str, str], ...] = ()
    demolish: tuple[tuple[int, int], ...] = ()
    allow_demolish: bool = False


class _PlanBatchRequest(NamedTuple):
    scope: _PlanBatchScope
    items: tuple[BuildBatchItem, ...]


def _query_text(value: Any) -> str:
    """参数在查询串里的写法，与执行器单件发送时相同。"""
    return str(value).lower() if isinstance(value, bool) else str(value)


def query_pairs(params: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((key, _query_text(value)) for key, value in params.items()))


def terrain_bodies(params: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    """地形一步的全部正文。刷点由 city_plan.terrain_params 按批准的框和标高布好，这里只按桥的上限分件。"""
    points = params["points"]
    return tuple({"points": points[i:i + TERRAIN_POINTS_MAX], **{key: params[key] for key in ("size", "strength", "frames")}}
                 for i in range(0, len(points), TERRAIN_POINTS_MAX))


def _batch_resolution(step: dict[str, Any]) -> frozenset[str]:
    """这一步要看现场才知道的参数名，只由批准的步骤决定；多一个少一个都不放行。"""
    expect, keys = step["expect"], {"index", "version"}
    kind = expect["kind"]
    if kind == "building_upgrade":
        return frozenset(keys | ({"x", "z", "rotation"} if "offset" in expect else set()))
    if kind == "junction":
        specs = expect.get("approaches") or []
        return frozenset(keys | ({"bans"} if any(spec.get("ban") is not None for spec in specs) else set())
                         | ({"crosswalks"} if any(spec.get("crosswalk") for spec in specs) else set()))
    if kind == "upgrade":
        return frozenset(keys | {"side"})
    if kind in ("roadwork_replace", "approach"):
        return frozenset({"nets" if step["route"] == "/build/net/replace" else "roads", "invert"})
    if step["route"] == "/transit/routes/create":
        return frozenset({"stops"})
    if kind in ("district_shape", "district_renamed", "district_removed"):
        return frozenset({"district"})
    return frozenset(keys if kind in ("roadwork_demolish", "dezone_demolish", "line_removed", "line_setting", "district_policy") else ())


def _batch_step(step: dict[str, Any]) -> _PlanBatchStep | None:
    """一个已批步骤在整批里的绑定；不进整批的返回 None。"""
    expect, route, params = step["expect"], step["route"], step["params"]
    if (route, expect["kind"]) not in _BUILD_BATCH_STEPS:
        return None
    bound = functools.partial(_PlanBatchStep, step["op_id"], route, resolve_keys=_batch_resolution(step))
    if expect["kind"] == "terrain":
        return bound(params=(), bodies=terrain_bodies(params))
    if expect["kind"] == "upgrade":
        side = params["side"]
        return bound(params=query_pairs({key: value for key, value in params.items() if key != "side"}),
                     sides=(side,) if side == "both" else ("left", "right"))
    if expect["kind"] == "line_setting":  # 批准的步骤只写了要改成什么，请求里除线路编号外都由它定
        field, value = expect["setting"], expect["value"]
        if field == "schedule":  # 要发两次请求
            return None
        params = ({"primary": value, **({"secondary": expect["carriage"]} if expect.get("carriage") else {})} if field == "vehicle" else
                  {"name": LINE_POLICIES[field], "active": field != "fare" or value != 0, "adjustment": value})
    return bound(params=query_pairs(params))


def _plan_batch_scope(lock: dict[str, Any], fixed: list[dict[str, Any]], op_ids: frozenset[str],
                      lock_token: str | None) -> _PlanBatchScope:
    """只从计划执行器已经核过批准和写锁的原始步骤生成进程内绑定。"""
    return _PlanBatchScope(tuple(sorted(lock.items())), _token_fingerprint(lock_token), tuple(
        bound for step in fixed if step["op_id"] in op_ids and (bound := _batch_step(step)) is not None))


def build_batch_body(job: str, frame: int, scope: _PlanBatchScope, items: tuple[BuildBatchItem, ...]) -> dict[str, Any]:
    """整批作业的规范正文。批准参数一律取自绑定，不取调用方手里的；守卫用同一函数重算后逐字段比对。

    地形一步按刷点数分成几件，编号 <步骤>/<序号>。
    """
    bound, rows = {step.op_id: step for step in scope.steps}, []
    for item in items:
        step = bound[item.op_id]
        rows += [{"id": f"{item.op_id}/{i}", "route": step.route, "body": body} for i, body in enumerate(step.bodies, 1)] or [{
            "id": item.op_id, "route": step.route,
            "params": {**dict(step.params), **dict(item.resolved), **({"allowDemolish": "true"} if item.allow_demolish else {})},
            **({"demolish": [{"index": index, "version": version} for index, version in item.demolish]} if item.demolish else {})}]
    return {"job": job, "expectFrame": frame, "items": rows}


def _matches_plan_batch(request: _PlanBatchRequest | None, route: str, target: str, body: Any, lock: dict[str, Any],
                        lock_token: str | None) -> bool:
    """整批正文要和绑定的步骤逐字段相同，有一件对不上整批不放行。"""
    if (type(request) is not _PlanBatchRequest or type(request.scope) is not _PlanBatchScope or target != route
            or request.scope.lock != tuple(sorted(lock.items()))
            or not hmac.compare_digest(request.scope.token_fingerprint, _token_fingerprint(lock_token))
            or not isinstance(body, dict) or not isinstance(body.get("job"), str) or not body["job"]
            or type(body.get("expectFrame")) is not int or not 1 <= len(request.items) <= BUILD_BATCH_MAX):
        return False
    bound = {step.op_id: step for step in request.scope.steps}
    place = {op_id: index for index, op_id in enumerate(bound)}
    order = [place.get(item.op_id, -1) for item in request.items]
    if any(later <= earlier for earlier, later in zip(order, order[1:])):  # 次序同工单，编号不重复
        return False
    for item in request.items:
        step = bound.get(item.op_id)
        if (step is None or dict(item.resolved).keys() != step.resolve_keys or step.resolve_keys & dict(step.params).keys()
                or len(item.demolish) > BUILD_BATCH_DEMOLISH_MAX or any(type(n) is not int for entity in item.demolish for n in entity)
                or item.allow_demolish and not item.demolish  # 放行拆除必须说清拆哪些
                or step.sides and dict(item.resolved)["side"] not in step.sides
                or step.bodies and item.demolish  # 地形件没有拆除这一说
                or route == BUILD_BATCH_PREVIEW_PATH and (item.demolish or item.allow_demolish)):
            return False
    return body == build_batch_body(body["job"], body["expectFrame"], request.scope, request.items)


class _PlanTrafficStep(NamedTuple):
    op_id: str
    route: str
    params: str


class _PlanTrafficScope(NamedTuple):
    lock: tuple[tuple[str, Any], ...]
    token_fingerprint: bytes
    steps: tuple[_PlanTrafficStep, ...]


class _PlanTrafficRequest(NamedTuple):
    scope: _PlanTrafficScope
    op_id: str


def _traffic_params(params: dict[str, Any]) -> str:
    return json.dumps(params, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _plan_traffic_scope(lock: dict[str, Any], fixed: list[dict[str, Any]], op_ids: frozenset[str],
                        lock_token: str | None) -> _PlanTrafficScope:
    """Bind only selected, canonical steps after the plan executor verifies the real approval."""
    return _PlanTrafficScope(tuple(sorted(lock.items())), _token_fingerprint(lock_token), tuple(
        _PlanTrafficStep(step["op_id"], step["route"], _traffic_params(step["params"]))
        for step in fixed if step["op_id"] in op_ids and step["route"] in TRAFFIC_APPLY_PATHS
        and step["expect"].get("kind") == "traffic_control"))


def _matches_plan_traffic(request: _PlanTrafficRequest | None, route: str, target: str, body: Any,
                          lock: dict[str, Any], lock_token: str | None) -> bool:
    if (type(request) is not _PlanTrafficRequest or type(request.scope) is not _PlanTrafficScope
            or target != route or not isinstance(body, dict)
            or request.scope.lock != tuple(sorted(lock.items()))
            or not hmac.compare_digest(request.scope.token_fingerprint, _token_fingerprint(lock_token))):
        return False
    action = ("undo" if route in TRAFFIC_UNDO_PATHS else "refresh" if route in TRAFFIC_REFRESH_PATHS else None)
    base = route.removesuffix(f"/{action}") if action else route
    matched = [step for step in request.scope.steps if step.op_id == request.op_id and step.route == base]
    if len(matched) != 1:
        return False
    texts = {"undo": ("scene", "undoId"), "refresh": ("scene",)}.get(action, ("scene", "previewToken"))
    if body.keys() != {"node", *texts, *(() if action else ("changes",))} or any(
            not isinstance(body[key], str) or not body[key] for key in texts):
        return False
    if action:
        return body["node"] == json.loads(matched[0].params)["node"]
    try:
        return matched[0].params == _traffic_params({"node": body["node"], "changes": body["changes"]})
    except (TypeError, ValueError, RecursionError):
        return False


def _is_slot_save(target: str) -> bool:
    """存档名是否为回滚脚本管理的槽位。桥不分查询键大小写；重复的键只要有一个命中就算。"""
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(target).query)
    return any(key.lower() == "name" and work_order_lock.is_rollback_slot(value) for key, value in query)


ARCHIVE_SAVE_NAME = re.compile(r"post-wo-r[1-9][0-9]*-f[0-9]+-[0-9]{20}")
TRAFFIC_ARCHIVE_SAVE_NAME = re.compile(r"post-traffic-r[1-9][0-9]{0,9}-f[0-9]{1,10}-[0-9]{20}")
TRAFFIC_SAVE_FIELDS = frozenset({"expectTrafficScene", "expectSession", "expectLoadGeneration"})
TRAFFIC_SLOT_CHECKPOINT_FIELD = "expectCheckpointGuid"
TRAFFIC_SAVE_CONDITIONS = TRAFFIC_SAVE_FIELDS | {TRAFFIC_SLOT_CHECKPOINT_FIELD}
TRAFFIC_LOAD_FIELDS = frozenset({"slot", "expectSavedAt", "expectSession", "expectFrame", "expectEdits",
                                 "expectTrafficScene", "expectLoadGeneration", "expectCheckpointGuid"})


def _pending_save(lock: dict[str, Any]) -> dict[str, Any]:
    try:
        ledger = work_order_lock.read_ledger(work_order_lock.ledger_path(lock["lock_path"], traffic_test=lock.get("traffic_test") is True))
    except work_order_lock.LockError as exc:
        raise BridgeLockError("BRIDGE_ROLLBACK_BLOCKED", str(exc)) from exc
    return (ledger or {}).get("pending") or {}


def _save_matches_lock(pending: dict[str, Any], name: str, lock: dict[str, Any]) -> bool:
    record = pending.get("record")
    return (pending.get("kind") == "save" and pending.get("slot") == name and isinstance(record, dict)
            and all(type(record.get(key)) is type(lock[key]) and record[key] == lock[key]
                    for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")))


def _isolated_traffic_save_query(query: list[tuple[str, str]], pending: dict[str, Any], lock: dict[str, Any]) -> bool:
    params = dict(query)
    expected = pending.get("traffic_save")
    if not isinstance(expected, dict) or expected.keys() not in (TRAFFIC_SAVE_FIELDS, TRAFFIC_SAVE_CONDITIONS):
        return False
    if TRAFFIC_SLOT_CHECKPOINT_FIELD in expected and not (
            lock.get("traffic_test") is True and work_order_lock.is_traffic_rollback_slot(params.get("name"))):
        return False
    return (len(query) == len(params) and params.keys() == expected.keys() | {"name"}
            and {key: params[key] for key in expected} == expected and _save_matches_lock(pending, params["name"], lock))


def _archive_save_check(target: str, lock: dict[str, Any], rollback: bool) -> bool:
    """批尾存档名专用，只有当前工单已经登记待定保存时才发送。"""
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(target).query, keep_blank_values=True)
    aliases = [work_order_lock.canonical_save_name(value) for key, value in query if key.lower() == "name"]
    if not any(ARCHIVE_SAVE_NAME.fullmatch(value) or TRAFFIC_ARCHIVE_SAVE_NAME.fullmatch(value) for value in aliases):
        return False
    traffic_test = lock.get("traffic_test") is True
    archive_format = TRAFFIC_ARCHIVE_SAVE_NAME if traffic_test else ARCHIVE_SAVE_NAME
    names = [value for key, value in query if key == "name"]
    if not rollback or len(names) != 1 or not archive_format.fullmatch(names[0]):
        raise BridgePathError("BRIDGE_ROLLBACK_ONLY", "batch archives require one canonical name through scripts/rollback_slots.py")
    scoped = any(key in TRAFFIC_SAVE_CONDITIONS for key, _ in query)
    if not scoped and len(query) != 1 or traffic_test and not scoped:
        raise BridgePathError("BRIDGE_ROLLBACK_ONLY", "batch archives require one canonical name through scripts/rollback_slots.py")
    pending = _pending_save(lock)
    if (pending.get("archive") is not True or not _save_matches_lock(pending, names[0], lock)
            or (scoped or pending.get("traffic_save") is not None) and not _isolated_traffic_save_query(query, pending, lock)):
        raise BridgeLockError("BRIDGE_ROLLBACK_BLOCKED", "batch archive must match the active lock and pending archive save")
    return True


def _rollback_check(route: str, target: str, lock: dict[str, Any], rollback: bool) -> None:
    """读档和槽位存档只能由 rollback_slots.py 发出；其余写请求在回滚没有收尾时一律不放行。"""
    if route == "/game/new":
        raise BridgePathError("BRIDGE_PATH_DENIED", "starting a new map is the mayor's decision; do it in the game's own menu")
    if route == "/game/save" and _archive_save_check(target, lock, rollback):
        return
    managed = route == "/game/load" or route == "/game/save" and _is_slot_save(target)
    if managed != rollback:
        raise BridgePathError("BRIDGE_ROLLBACK_ONLY", (
            "loading a save and writing pre_wo_slot_1..5 or pre_restore_hold go through scripts/rollback_slots.py"
            if managed else f"path {route!r} is not a rollback request"))
    traffic_test = lock.get("traffic_test") is True
    if route in ("/game/save", "/game/load"):
        query = urllib.parse.parse_qsl(urllib.parse.urlsplit(target).query, keep_blank_values=True)
        params = dict(query)
        key = "name" if route == "/game/save" else "slot"
        names = [work_order_lock.canonical_save_name(value) for field, value in query if field.casefold() == key]
        if route == "/game/save" and any(name in work_order_lock.PROTECTED_TRAFFIC_SAVES for name in names):
            raise BridgePathError("BRIDGE_ROLLBACK_ONLY", "the three selected checkpoints must not be overwritten")
        if (not traffic_test and any(work_order_lock.is_traffic_rollback_slot(name) for name in names)
                or traffic_test and (len(names) != 1 or params.get(key) != names[0]
                                     or not work_order_lock.is_traffic_rollback_slot(names[0]))):
            raise BridgePathError("BRIDGE_ROLLBACK_ONLY", "traffic test and production use separate physical rollback slots")
        if route == "/game/save" and (traffic_test or any(field in TRAFFIC_SAVE_CONDITIONS for field, _ in query)):
            if not rollback or not _isolated_traffic_save_query(query, _pending_save(lock), lock):
                raise BridgeLockError("BRIDGE_ROLLBACK_BLOCKED", "isolated save must match the pending guarded save")
        if route == "/game/load" and traffic_test:
            pending = _pending_save(lock)
            record = pending.get("lock") or {}
            expected = pending.get("traffic_load")
            if not (rollback and pending.get("kind") == "restore" and pending.get("slot") == names[0]
                    and all(type(record.get(k)) is type(lock[k]) and record[k] == lock[k]
                            for k in ("save_id", "run_id", "wo_id", "synthetic", "revision"))
                    and len(query) == len(params) and params.keys() == TRAFFIC_LOAD_FIELDS and params == expected):
                raise BridgeLockError("BRIDGE_ROLLBACK_BLOCKED", "isolated load must match the pending guarded restore")
    blocked = None if rollback else work_order_lock.rollback_block(
        lock, work_order_lock.ledger_path(lock["lock_path"], traffic_test=traffic_test))
    if blocked:
        raise BridgeLockError("BRIDGE_ROLLBACK_BLOCKED", blocked)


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
    plan_zone: _PlanZoneRequest | None = None,
    plan_traffic: _PlanTrafficRequest | None = None,
    plan_batch: _PlanBatchRequest | None = None,
    household_release: bool = False,
    decor: _DecorRequest | None = None,
) -> dict[str, Any]:
    """Validate and authorize a bridge request without performing network I/O.

    ``rollback=True`` is only for scripts/rollback_slots.py and ``household_release=True`` only for
    scripts/household_release.py; the CLI offers neither.
    """
    endpoint = parse_bridge_url(bridge_url, environ=environ)
    if not isinstance(method, str) or method not in ("GET", "POST"):
        raise BridgeMethodError("BRIDGE_METHOD_DENIED", f"method must be GET or POST, got {method!r}")
    route = _validate_request_target(path)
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
        if route in NEXT_FEED_GET_PATHS and role != "snapshot-analyst":
            raise BridgeAuthError("BRIDGE_ROLE_DENIED", "Next observation routes are only for snapshot-analyst")
        if route in TRAFFIC_GET_PATHS and role not in ("snapshot-analyst", WRITER_ROLE):
            raise BridgeAuthError("BRIDGE_ROLE_DENIED", "Traffic observations require snapshot-analyst or locked builder-ops")
        if role not in READ_ONLY_ROLES:
            if lock_token is None:
                raise BridgeAuthError(
                    "BRIDGE_ROLE_DENIED",
                    "GET is allowed only to authorized read-only roles: " + ", ".join(sorted(READ_ONLY_ROLES))
                    + f"; {WRITER_ROLE} must present its work-order lock token",
                )
            lock_summary = validate_work_order_lock(lock_token, lock_path=lock_path)
        if route in TRAFFIC_GET_PATHS and lock_summary and lock_summary["synthetic"]:
            raise BridgeLockError("BRIDGE_LOCK_SYNTHETIC", "Traffic work-order readback requires a formal lock")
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
        if route not in MUTATING_POST_PATHS and not terraform_candidate:
            raise BridgePathError("BRIDGE_PATH_DENIED", f"path {route!r} is not in the known mutating POST whitelist")
        lock_summary = validate_work_order_lock(lock_token, lock_path=lock_path)
        if (lock_summary.get("traffic_test") is True and route not in TRAFFIC_STEP_PATHS | TRAFFIC_PREVIEW_PATHS
                | {"/game/save", "/game/load", "/sim/control", "/sim/run"}):
            raise BridgeLockError("BRIDGE_BUILD_SCOPE", "isolated traffic lock cannot authorize unrelated writes")
        _rollback_check(route, path, lock_summary, rollback)
        if route in TRAFFIC_STEP_PATHS:
            if lock_summary["synthetic"]:
                raise BridgeLockError("BRIDGE_LOCK_SYNTHETIC", "Traffic control requires a formal work-order lock")
            if not _matches_plan_traffic(plan_traffic, route, path, body, lock_summary, lock_token):
                raise BridgeLockError("BRIDGE_BUILD_SCOPE", "Traffic control requires the selected approved plan step")
        if route in BUILD_BATCH_PATHS and not _matches_plan_batch(plan_batch, route, path, body, lock_summary, lock_token):
            raise BridgeLockError("BRIDGE_BUILD_SCOPE", "整批作业的每一件都要与本次选中的已批步骤逐字段相同")
        if route == HOUSEHOLD_MOVE_OUT_PATH:  # 市长 2027-01-01「同意」：只开这一项，只准分批放人的固定命令用
            if lock_summary["synthetic"]:
                raise BridgeLockError("BRIDGE_LOCK_SYNTHETIC", "move-out threshold requires a formal work-order lock")
            if household_release is not True or body is not None or not re.fullmatch(
                    re.escape(HOUSEHOLD_MOVE_OUT_PATH) + r"\?minFree=[1-9][0-9]{0,6}", path):
                raise BridgeLockError("BRIDGE_BUILD_SCOPE", "离家空房门槛只能由 scripts/household_release.py 改")
        if route in DECOR_PATHS and not _matches_decor(decor, route, path, body, lock_summary, lock_token):
            raise BridgeLockError("DECOR_NOT_BOUND", "小品、铺面和 Placemaker 地块只能由 scripts/decor.py 按装饰文件、区域文件或账本发送")
        blocked = _zoning_refusal(route, path, body, plan_zone, lock_summary, lock_token, audit_summary)
        if blocked:
            raise BridgeLockError("BRIDGE_BUILD_SCOPE", blocked)
        if terraform_candidate and lock_summary["synthetic"]:
            raise BridgeLockError("BRIDGE_LOCK_SYNTHETIC", "terraform candidate requires a formal work-order lock with synthetic=false")
        authorization = "builder_locked_post"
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
    binary: bool = False,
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
            return {"status": int(response.status), "body": raw.decode("utf-8", "replace"),
                    **({"raw": raw} if binary else {})}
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
    plan_zone: _PlanZoneRequest | None = None,
    plan_traffic: _PlanTrafficRequest | None = None,
    plan_batch: _PlanBatchRequest | None = None,
    household_release: bool = False,
    decor: _DecorRequest | None = None,
    binary: bool = False,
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
        plan_zone=plan_zone,
        plan_traffic=plan_traffic,
        plan_batch=plan_batch,
        household_release=household_release,
        decor=decor,
    )
    if binary and (method != "GET" or auth["route"] != "/screenshot"):
        raise BridgeRequestError("BRIDGE_BINARY_DENIED", "raw bytes are only returned for GET /screenshot")
    if transport is None and auth["route"] in ("/game/save", "/game/load") and auth["lock"]["synthetic"]:
        raise BridgeLockError("BRIDGE_LOCK_SYNTHETIC", "a synthetic work order must not save or load the real game")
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
    if transport is None:
        response = _urllib_transport(**request, preserve_http_error=terraform_candidate or return_http_error,
                                     binary=binary)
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
            if args.path.partition("?")[0] in NEXT_READ_ONLY_GET_PATHS:
                raise BridgeAuthError("BRIDGE_ROLE_DENIED", "Run Next observations through scripts/next_feed.py")
            result = guarded_request(
                args.method,
                args.path,
                role=args.role,
                lock_token=lock_token,
                body=body,
                timeout=args.timeout,
                terraform_candidate=args.terraform_candidate,
                return_http_error=not args.terraform_candidate,
            )
            if not args.terraform_candidate and isinstance(result.get("status"), int) and result["status"] >= 300:
                # 桥拒绝时把原话一起给出来；退出码和错误码不变。
                print(json.dumps({"error": "BRIDGE_HTTP_ERROR", "detail": f"bridge returned HTTP {result['status']}",
                                  "body": result.get("body")}, ensure_ascii=False), file=sys.stderr)
                return BridgeTransportError.exit_code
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
