"""Read-only SeaRoc Next observations and offline feed replay."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlencode

if __package__:
    from . import bridge_guard
else:
    import bridge_guard


SCENE = re.compile(r"[0-9a-f]{32}\.[0-9]{1,19}")
FEED = re.compile(r"[0-9a-f]{32}")
ENTITY_ID = re.compile(r"[0-9]{1,10}:[0-9]{1,10}")
ROW_STATES = {"present", "missing", "deleted", "temporary", "destroyed"}
RESYNC_STATES = {"SCENE_CHANGED", "FEED_EXPIRED", "OVERFLOW"}
DESIGN_KINDS = ("tree", "staticObject", "surface")
MAX_ENTITY_PART = 2**31 - 1
MAX_CURSOR = 2**63 - 1
ROLE = "snapshot-analyst"


class ObservationError(ValueError):
    """Malformed or inconsistent evidence."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ObservationError(message)


def _natural(value, upper: int = MAX_CURSOR) -> bool:
    return type(value) is int and 0 <= value <= upper


def _matches(pattern: re.Pattern, value) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _ids(raw: str) -> tuple[str, ...]:
    ids = raw.split(",")
    _require(1 <= len(ids) <= 64, "expected 1 to 64 index:version pairs")
    normalized = []
    for value in ids:
        _require(_matches(ENTITY_ID, value), "entity references must include index and version")
        index, version = map(int, value.split(":"))
        _require(0 < index <= MAX_ENTITY_PART and 0 < version <= MAX_ENTITY_PART, "entity reference is out of range")
        normalized.append(f"{index}:{version}")
    _require(len(set(normalized)) == len(normalized), "entity references must be distinct")
    return tuple(normalized)


def _row_key(row: dict) -> str:
    _require(isinstance(row, dict) and isinstance(row.get("entity"), dict), "row lacks a versioned entity")
    index, version = row["entity"].get("index"), row["entity"].get("version")
    for part in (index, version):
        _require(_natural(part, MAX_ENTITY_PART) and part > 0, "row has an invalid entity reference")
    return f"{index}:{version}"


def _rows(value, *, entities: bool = True) -> dict[str, dict]:
    _require(isinstance(value, list) and len(value) <= 64, "rows must be an array of at most 64 records")
    rows = {}
    for row in value:
        key = _row_key(row)
        _require(key not in rows, "duplicate entity row")
        if entities:
            status = row.get("status")
            _require(isinstance(status, str) and status in ROW_STATES, "unsupported entity status")
        rows[key] = row
    return rows


def _header(payload: dict, status: str, frame: str, scene: str | None = None) -> None:
    _require(isinstance(payload, dict) and type(payload.get("schema")) is int
             and payload["schema"] == 1 and payload.get("status") == status, f"expected schema 1 {status}")
    _require(_matches(SCENE, payload.get("scene")), "missing or invalid scene identity")
    _require(scene is None or payload["scene"] == scene, "response does not match the requested scene")
    _require(_natural(payload.get("loadGeneration")) and _natural(payload.get(frame), 2**32 - 1),
             "missing or invalid native load generation or frame")


def _baseline(payload: dict, scene: str | None = None) -> dict[str, dict]:
    _header(payload, "BASELINE", "sampleFrame", scene)
    _require(_matches(FEED, payload.get("feed")) and _natural(payload.get("after")) and payload["after"] == 0
             and _natural(payload.get("leaseSeconds")) and payload["leaseSeconds"] > 0, "invalid baseline cursor")
    rows = _rows(payload.get("rows"))
    _require(bool(rows), "baseline has no watched entities")
    return rows


def _delta(payload: dict, baseline: dict, after: int, watched: set[str], limit: int = 4) -> None:
    _header(payload, "DELTA", "sampleFrame", baseline["scene"])
    _require(payload.get("feed") == baseline["feed"] and payload["loadGeneration"] == baseline["loadGeneration"],
             "delta does not match the baseline feed or native load")
    _require(payload["sampleFrame"] >= baseline["sampleFrame"], "delta frame precedes the baseline")
    batches = payload.get("batches")
    _require(isinstance(batches, list) and len(batches) <= limit, "delta exceeds requested page size")
    end = after + len(batches)
    _require(_natural(payload.get("after")) and payload["after"] == end
             and _natural(payload.get("head")) and payload["head"] >= end
             and payload.get("more") is (payload["head"] > end)
             and (bool(batches) or payload["head"] == end), "delta cursor or pagination does not match response")
    frame = baseline["sampleFrame"]
    for sequence, batch in enumerate(batches, after + 1):
        _require(isinstance(batch, dict) and _natural(batch.get("sequence")) and batch["sequence"] == sequence,
                 "delta batch sequence is not contiguous")
        _require(_natural(batch.get("frame"), 2**32 - 1) and frame <= batch["frame"] <= payload["sampleFrame"],
                 "delta batch frame is out of order")
        rows = _rows(batch.get("rows"))
        _require(bool(rows) and rows.keys() <= watched, "delta contains no changed rows or an unwatched entity")
        frame = batch["frame"]


def _load(path: Path) -> dict:
    with path.open("rb") as source:
        data = source.read(bridge_guard.MAX_RESPONSE_BYTES + 1)
    _require(len(data) <= bridge_guard.MAX_RESPONSE_BYTES, f"response too large: {path}")
    return json.loads(data)


def replay(baseline: dict, pages) -> dict:
    rows = _baseline(baseline)
    after = 0
    head = 0
    sample_frame = materialized_frame = baseline["sampleFrame"]
    for payload in pages:
        if (isinstance(payload, dict) and isinstance(payload.get("status"), str)
                and payload["status"] in RESYNC_STATES):
            raise ObservationError(f"{payload['status']}: capture a new baseline")
        _delta(payload, baseline, after, set(rows))
        _require(payload["head"] >= head and payload["sampleFrame"] >= sample_frame, "delta head or sample frame regressed")
        for batch in payload["batches"]:
            _require(batch["frame"] >= materialized_frame, "applied change frame regressed")
            rows.update(_rows(batch["rows"]))
            materialized_frame = batch["frame"]
        after, head, sample_frame = payload["after"], payload["head"], payload["sampleFrame"]
        if after == head:
            materialized_frame = sample_frame
    return {
        "schema": 1, "status": "REPLAY", "scene": baseline["scene"], "feed": baseline["feed"],
        "loadGeneration": baseline["loadGeneration"], "after": after, "head": head,
        "sampleFrame": sample_frame, "materializedFrame": materialized_frame, "more": after < head,
        "rows": list(rows.values()),
    }


def _request(route: str, args: dict) -> tuple[dict, int]:
    target = f"{route}?{urlencode({key: str(value) for key, value in args.items() if value is not None})}"
    reply = bridge_guard.guarded_request("GET", target, role=ROLE, return_http_error=True)
    http = reply["status"]
    try:
        payload = json.loads(reply["body"])
    except ValueError:
        if http == 200:
            raise ObservationError("Next bridge returned invalid JSON") from None
        return {"status": "HTTP_ERROR", "httpStatus": http}, 1
    if http == 200:
        return payload, 0
    if (http == 409 and isinstance(payload, dict) and type(payload.get("schema")) is int and payload["schema"] == 1
            and isinstance(payload.get("status"), str) and payload["status"] in RESYNC_STATES
            and payload.get("resyncRequired") is True and _matches(SCENE, payload.get("scene"))):
        return payload, 3
    if route in bridge_guard.TRAFFIC_GET_PATHS and isinstance(payload, dict) and "schema" in payload:
        return {**payload, "httpStatus": http}, 1
    error = payload.get("error") if isinstance(payload, dict) else None
    if http == 404 and isinstance(error, str) and error.startswith(f"unknown endpoint: {route};"):
        return {"status": "EXTENSION_UNAVAILABLE", "httpStatus": http, "route": route}, 2
    return {"status": "HTTP_ERROR", "httpStatus": http, "error": error}, 1


def _live(args: argparse.Namespace) -> tuple[dict, int]:
    if args.command == "poll":
        baseline = _load(args.baseline)
        rows = _baseline(baseline)
        payload, code = _request("/next/changes", {
            "scene": baseline["scene"], "feed": baseline["feed"], "after": args.after, "limit": args.limit,
        })
        if not code:
            _delta(payload, baseline, args.after, set(rows), args.limit)
        return payload, code

    _require(args.scene is None or _matches(SCENE, args.scene), "invalid scene identity")
    if args.command in bridge_guard.TRAFFIC_CONTROLS:
        nodes = _ids(args.node)
        _require(len(nodes) == 1, "traffic observation requires a single versioned node")
        [node] = nodes
        payload, code = _request(f"/next/traffic/{args.command}", {"node": node, "scene": args.scene})
        if not code or (code == 1 and isinstance(payload, dict) and "schema" in payload):
            status = payload.get("status") if isinstance(payload, dict) else None
            _require(isinstance(status, str) and bool(status), "missing traffic observation status")
            _header(payload, status, "frame", args.scene)
            _require(payload.get("node") == node and payload.get("kind") == args.command,
                     "traffic observation does not match the requested node or control")
            data = payload.get("data")
            _require("data" in payload and (data is None or isinstance(data, dict)),
                     "traffic observation lacks diagnostic data")
            _require(status != "OK" or (not code and isinstance(data, dict)),
                     "traffic observation result and status disagree")
            code = 0 if status == "OK" else 1
        return payload, code
    if args.command == "design":
        query = args.query.strip()
        # Native .NET string length counts UTF-16 code units.
        _require(2 <= len(query.encode("utf-16-le")) // 2 <= 80, "design query must contain 2 to 80 characters")
        payload, code = _request("/next/design-prefabs", {
            "kind": args.kind, "query": query, "limit": args.limit, "scene": args.scene,
        })
        if not code:
            _header(payload, "CATALOG", "frame", args.scene)
            rows = _rows(payload.get("rows"), entities=False)
            complete = payload.get("complete", True)
            _require(payload.get("kind") == args.kind and all(row.get("kind") == args.kind for row in rows.values())
                     and len(rows) <= args.limit and _natural(payload.get("matches")) and payload["matches"] >= len(rows)
                     and type(complete) is bool
                     and payload.get("truncated") is (not complete or payload["matches"] > len(rows)),
                     "invalid design catalog results")
            if "complete" in payload:
                reason = payload.get("incompleteReason")
                _require(_natural(payload.get("examined")) and payload["examined"] >= payload["matches"]
                         and (reason is None if complete else isinstance(reason, str) and bool(reason)),
                         "invalid design catalog scan coverage")
        return payload, code

    ids = _ids(args.ids)
    route = "/next/entities" if args.command == "entities" else "/next/changes"
    payload, code = _request(route, {"ids": ",".join(ids), "scene": args.scene})
    if not code:
        if args.command == "entities":
            _header(payload, "SNAPSHOT", "frame", args.scene)
            rows = _rows(payload.get("rows"))
        else:
            rows = _baseline(payload, args.scene)
        _require(tuple(rows) == ids, "response rows do not match the requested entities")
    return payload, code


def _cursor(raw: str) -> int:
    value = int(raw)
    if not _natural(value):
        raise argparse.ArgumentTypeError("cursor must be a nonnegative int64")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("entities", "baseline", "poll", "design", *bridge_guard.TRAFFIC_CONTROLS, "replay"):
        sub = commands.add_parser(name, allow_abbrev=False)
        if name == "replay":
            sub.add_argument("baseline", type=Path)
            sub.add_argument("pages", nargs="*", type=Path)
            continue
        sub.add_argument("--live", required=True, action="store_true", help="authorized snapshot-analyst only")
        if name == "poll":
            sub.add_argument("--baseline", required=True, type=Path)
            sub.add_argument("--after", required=True, type=_cursor)
            sub.add_argument("--limit", type=int, choices=range(1, 5), default=4)
        else:
            sub.add_argument("--scene")
            if name == "design":
                sub.add_argument("--kind", required=True, choices=DESIGN_KINDS)
                sub.add_argument("--query", required=True)
                sub.add_argument("--limit", type=int, choices=range(1, 51), default=25)
            elif name in bridge_guard.TRAFFIC_CONTROLS:
                sub.add_argument("--node", required=True)
            else:
                sub.add_argument("--ids", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "replay":
            payload, code = replay(_load(args.baseline), (_load(page) for page in args.pages)), 0
        else:
            payload, code = _live(args)
        print(json.dumps(payload, ensure_ascii=True, allow_nan=False))
    except (bridge_guard.BridgeGuardError, OSError, ValueError, RecursionError) as exc:
        print(json.dumps({"status": getattr(exc, "code", "INVALID_EVIDENCE"), "error": str(exc)}))
        return 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())
