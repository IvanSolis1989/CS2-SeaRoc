"""What the game shows after a Traffic or TLE write, for offline fixtures.

Rules come from the installed mods, not from the scripts under test:
- Traffic regenerates every saved connection with the full path modes of the lane prefab. Only a lane that is itself
  bicycle-only stays bicycle-only (Traffic_LaneSystem.cs 1320-1324, LaneReferencesSystem.UpdateLaneReferencesJob).
- Traffic gives a priority to every junction movement of the lane, unsafe U-turns included (Traffic_LaneSystem.cs 7285-7346).
- TLE runs opposing lefts in one phase and demotes the group to permissive lefts when one of its left lanes also has
  another movement (DemoteSharedLeftLanes).
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path


ROAD, BICYCLE = 2, 16384
SHARED = ROAD | BICYCLE
SAVED_PRIORITY = {"right_of_way": "RightOfWay", "yield": "Yield", "stop": "Stop"}
REAL = json.loads(Path(__file__).with_name("fixtures").joinpath("traffic_real_junctions.json").read_text(encoding="utf-8"))


def ref(row, edge="edge", lane="lane"):
    return row[edge], row[lane]


def source_of(change):
    return ref(change) if change["kind"] in ("priority", "rows") else ref(change, "fromEdge", "fromLane")


def exits(data, source):
    return [row for row in data["connections"] if ref(row["from"]) == source and not row["forbidden"]]


def lane(data, point):
    return next(row for row in data["lanes"] if ref(row) == point)


def _saved(edge, number, mask, unsafe):
    return {"edge": edge, "lane": number, "pathMethodMask": mask, "unsafeConnection": unsafe}


def plan(data, change, *, legacy_bicycle_row=False):
    """The bridge's preview data. legacy_bicycle_row rebuilds the old write that left a bicycle-only row behind."""
    source, now = source_of(change), exits(data, source_of(change))
    out = {"operation": change["kind"], "source": {"edge": source[0], "lane": source[1]},
           "affectedEdges": sorted({row["edge"] for row in data["lanes"]})}
    effective = [{**_saved(*ref(row["to"]), row["pathMethodMask"], row["unsafeConnection"]), "turn": row["turn"],
                  "nativePriority": row["nativePriority"]} for row in now]
    if change["kind"] == "priority":
        before = [{key: row[key] for key in ("lane", "group", "carriageway", "isEnd", "priority")}
                  for row in data["trafficSavedPriorities"] if row["edge"] == source[0]]
        after = [row for row in before if row["lane"] != source[1]]
        if change["priority"] != "default":
            after.append({"lane": source[1], "group": 0, "carriageway": 0, "isEnd": True,
                          "priority": SAVED_PRIORITY[change["priority"]]})
        return {**out, "priority": change["priority"], "savedBefore": before or None, "savedAfter": after,
                "incomingPriorityBefore": lane(data, source)["nativePriority"], "effectiveBefore": effective}
    stored = [row for row in data["trafficSavedConnections"] if ref(row, "fromEdge", "fromLane") == source]
    before = [_saved(row["edge"], row["lane"], row["pathMethodMask"], row["unsafeConnection"])
              for row in stored[0]["targets"]] if stored else None
    current = [_saved(*ref(row), row["pathMethodMask"], row["unsafeConnection"]) for row in effective]
    if change["kind"] == "rows":
        after = [_saved(row["edge"], row["lane"], row["methods"], row["unsafe"]) for row in change["targets"]]
    elif change["kind"] == "turn":
        keep = change.get("approvedUnsafeRemoval", {}).get("keep")
        after = [row for row, move in zip(current, now)
                 if (ref(row) == ref(keep) if keep else move["turn"] == change["turn"])]
    else:
        target = change["toEdge"], change["toLane"]
        after = [row for row in current if ref(row) != target]
        if change["enabled"]:
            mask = lane(data, source)["pathMethodMask"] & lane(data, target)["pathMethodMask"]
            after.append(_saved(*target, mask, False))
    if legacy_bicycle_row:
        kept = {ref(row) for row in after}
        after += [{**row, "pathMethodMask": BICYCLE} for row in current if ref(row) not in kept and row["pathMethodMask"] == SHARED]
    left, new = {ref(row) for row in after}, {ref(row) for row in current}
    out.update(savedBefore=before, savedAfter=after, effectiveBefore=effective,
               removed=[row for row in current if ref(row) not in left], added=[row for row in after if ref(row) not in new],
               bicycleMovementsRemoved=[{"edge": row["edge"], "lane": row["lane"]} for row in current
                                        if ref(row) not in left and row["pathMethodMask"] & BICYCLE])
    return {**out, "turn": change["turn"]} if change["kind"] == "turn" else out


def write(data, change, planned):
    """The junction as the game regenerates it from the saved rows."""
    out, source = deepcopy(data), source_of(change)
    if change["kind"] == "priority":
        value = change["priority"]
        out["trafficSavedPriorities"] = [row for row in out["trafficSavedPriorities"] if row["edge"] != source[0]] + [
            {"edge": source[0], **row} for row in planned["savedAfter"]]
        for row in (lane(out, source), *(row for row in out["connections"] if ref(row["from"]) == source)):
            row["nativePriority"] = value
        return out
    known = {ref(row["to"]): row for row in out["connections"] if ref(row["from"]) == source}
    rows = {}
    for row in planned["savedAfter"]:
        rows.setdefault(ref(row), row)
    full = lane(out, source)["pathMethodMask"]
    made = []
    for end, row in rows.items():
        base = known.get(end) or {"from": {"edge": source[0], "lane": source[1]}, "to": {"edge": end[0], "lane": end[1]},
                                  "laneEntity": "4990:1", "turn": "straight", "path": [[0.0, 0.0], [1.0, 1.0], [2.0, 2.0]],
                                  "nativePriority": "default", "hasTrafficSignal": False}
        made.append({**base, "pathMethodMask": full, "unsafeConnection": row["unsafeConnection"], "forbidden": False})
    out["connections"] = [row for row in out["connections"] if ref(row["from"]) != source] + made
    out["trafficSavedConnections"] = [row for row in out["trafficSavedConnections"] if ref(row, "fromEdge", "fromLane") != source] + [
        {"fromEdge": source[0], "fromLane": source[1], "data": "4980:1", "targets": deepcopy(planned["savedAfter"])}]
    return out


def cleared(data):
    """Traffic drops every custom connection of a junction whose saved rows fail its own load check."""
    out = deepcopy(data)
    out["trafficSavedConnections"] = []
    return out


class DirectBridge:
    """The direct-write bridge: it reports what it wrote and read, and never says whether the effect is right."""

    def start_direct(self, junctions, signal_results=None):
        self.native_rows, self.signal_results = junctions, signal_results or {}
        self.previews, self.undo_records = {}, {}
        self.legacy_bicycle_row = False
        self.after_dispatch = self.after_undo = None

    def _saved(self, kind, node):
        row = self.native_rows[node]
        return deepcopy(row.get("phaseConfiguration") if kind == "signals"
                        else (row["trafficSavedConnections"], row["trafficSavedPriorities"]))

    def direct(self, path, params):
        kind, _, action = path.split("/traffic/", 1)[1].partition("/")
        if "/preview/" in path:
            return self.preview_reply(kind, params)
        if action == "undo":
            return self.after_undo(kind, params) if self.after_undo else self.undo_reply(kind, params)
        if action == "refresh":
            row = self.native_rows[params["node"]]
            return self._write_reply(kind, params, "REFRESHED", False, {
                "refreshedDifferences": [], "framesWaited": 1, "before": deepcopy(row), "after": deepcopy(row)})
        request = {key: value for key, value in params.items() if key != "previewToken"}
        if self.previews.pop(params["previewToken"], None) != request:
            return 409, self._write_reply(kind, params, "PREVIEW_STALE_OR_MISSING", False, {"reason": None})
        return self.after_dispatch(kind, params) if self.after_dispatch else self.commit(kind, params)

    def _write_reply(self, kind, params, status, applied, data, **fields):
        return self.envelope(kind, params, **{"status": status, "applied": applied, "writeFenceActive": False,
                                              "cleanupVerified": True, "undoId": None, "data": data, **fields})

    def preview_reply(self, kind, params):
        node, change = params["node"], params["changes"]
        row = self.native_rows[node]
        if kind == "signals":
            data = row.get("bootstrapProposal") or {
                "operation": change["operation"], "nativeDryRun": False, "before": row["phaseConfiguration"],
                "proposed": self.signal_results[node]["phaseConfiguration"], "impact": row["phaseImpact"],
                "beforeGenerated": row["generatedPhasePlan"]}
        else:
            data = plan(row, change, legacy_bicycle_row=self.legacy_bicycle_row)
        token = f"{len(self.posts):032x}"
        self.previews[token] = deepcopy(params)
        self.issued = {**getattr(self, "issued", {}), token: deepcopy(data)}
        return self.envelope(kind, params, status="CONFIGURATION_DIFF_VERIFIED", state="pass", previewKind="configuration_diff",
                             previewToken=token, applied=False, writeFenceActive=False, cleanupVerified=True, data=deepcopy(data))

    def commit(self, kind, params, change_result=None):
        """Write, optionally let a fault change the regenerated junction, then report both readings."""
        node, token = params["node"], params["previewToken"]
        before = deepcopy(self.native_rows[node])
        after = (deepcopy(self.signal_results[node]) if kind == "signals"
                 else write(before, params["changes"], self.issued[token]))
        after = change_result(after) if change_result else after
        self.native_rows[node] = after
        self.undo_records[token] = kind, node, before, self._saved(kind, node)
        if kind == "signals":
            data = {"operation": params["changes"]["operation"], "reason": None, "observed": after["phaseConfiguration"],
                    "generatedPhasePlan": after["generatedPhasePlan"], "impact": after["phaseImpact"],
                    "concurrentGreen": after.get("concurrentGreen"), "phaseInitialization": {
                        "generationNotes": after.get("fixtureNotes", [])}}
        else:
            planned = self.issued[token]
            data = {**{key: planned[key] for key in ("operation", "source", "affectedEdges")}, "refreshedDifferences": [],
                    "framesWaited": 1, "before": before, "after": deepcopy(after)}
        return self._write_reply(kind, params, "APPLIED_OBSERVED", True, deepcopy(data), undoId=token)

    def undo_reply(self, kind, params):
        record = self.undo_records.get(params["undoId"])
        reason = ("undo_record_missing" if record is None or record[:2] != (kind, params["node"])
                  else "saved_value_not_ours" if self._saved(kind, params["node"]) != record[3] else None)
        if reason:
            return 409, self._write_reply(kind, params, "UNDO_REFUSED", None, {"undoId": params["undoId"], "reason": reason})
        del self.undo_records[params["undoId"]]
        self.native_rows[params["node"]] = deepcopy(record[2])
        return self._write_reply(kind, params, "UNDONE", False, {"undoId": params["undoId"], "framesWaited": 1,
                                                                 "after": deepcopy(record[2])})


# ---------------------------------------------------------------- TLE

def _curve(row):
    def at(t):
        u = 1 - t
        return [u ** 3 * row["a"][k] + 3 * u * u * t * row["b"][k] + 3 * u * t * t * row["c"][k] + t ** 3 * row["d"][k] for k in "xz"]
    return [at(i / 50) for i in range(51)]


def overlap(first, second):
    """None, Merge (they only share the exit) or Cross, from the two native curves."""
    def side(o, p, q):
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])
    a, b = _curve(first), _curve(second)
    if any(side(p, q, r) * side(p, q, s) < 0 and side(r, s, p) * side(r, s, q) < 0
           for p, q in zip(a, a[1:]) for r, s in zip(b, b[1:])):
        return "Cross"
    return "Merge" if max(abs(x - y) for x, y in zip(a[-1], b[-1])) < 0.05 else "None"


class PanelJunction:
    """The real signal junction as saved from TLE's own panel (r126): movements, sources and native curves."""

    def __init__(self):
        self.data = deepcopy(REAL["r126_panel_plan"])
        self.curves = {row["lane"]["index"]: row for row in self.data["phaseImpact"]["laneGeometry"]}
        self.moves = self.data["generatedPhasePlan"]["movements"]
        centre = self.data["phaseImpact"]["nodePosition"]

        def leg(point):
            x, z = point["x"] - centre["x"], point["z"] - centre["z"]
            return ("E" if x > 0 else "W") if abs(x) > abs(z) else ("N" if z > 0 else "S")
        self.legs = {}
        for row in self.moves:
            curve = self.curves[row["lane"]["index"]]
            start = curve["a"] if row["kind"] != "Crosswalk" else {k: (curve["a"][k] + curve["d"][k]) / 2 for k in "xz"}
            self.legs[row["lane"]["index"]] = leg(start)

    def lane_reading(self, node, graph):
        """The same movements as a lanes reading. Lane numbers are made up, curves and roads are the real ones."""
        index = int(node.split(":")[0])
        centre, roads, lanes, connections = self.data["phaseImpact"]["nodePosition"], {}, {}, []

        def leg(point, origin):
            x, z = point["x"] - origin["x"], point["z"] - origin["z"]
            return ("E" if x > 0 else "W") if abs(x) > abs(z) else ("N" if z > 0 else "S")

        for road in graph["roads"]:
            if index in (road["startNode"], road["endNode"]):
                near, far = ("start", "end") if road["startNode"] == index else ("end", "start")
                roads[leg(road[far], road[near])] = f'{road["road"]["index"]}:{road["road"]["version"]}'

        def end(point, incoming):
            edge = roads[leg(point, centre)]
            row = lanes.setdefault((edge, round(point["x"]), round(point["z"])), {
                "edge": edge, "lane": len(lanes), "incoming": incoming, "outgoing": not incoming, "use": "general",
                "nativePriority": "default", "pathMethodMask": SHARED})
            return {"edge": edge, "lane": row["lane"]}

        turns = {"CentreTurn": "left", "KerbTurn": "right", "UTurn": "uturn", "Straight": "straight"}
        for row in self.moves:
            if row["kind"] != "Crosswalk":
                curve = self.curves[row["lane"]["index"]]
                connections.append({"from": end(curve["a"], True), "to": end(curve["d"], False), "turn": turns[row["kind"]],
                                    "laneEntity": f'{row["lane"]["index"]}:1', "unsafeConnection": row["kind"] == "UTurn",
                                    "forbidden": False, "path": _curve(curve)[::10], "pathMethodMask": SHARED,
                                    "nativePriority": "default", "hasTrafficSignal": True})
        return {"node": node, "scope": "road_car_lanes", "lanes": list(lanes.values()), "connections": connections,
                "trafficSavedConnections": [], "trafficSavedPriorities": []}

    def shared_left_sources(self):
        kinds = {}
        for row in self.moves:
            if row["sourceLane"]:
                kinds.setdefault(row["sourceLane"]["index"], set()).add(row["kind"])
        return sorted(source for source, found in kinds.items() if {"CentreTurn", "Straight"} <= found)

    def without_shared_straights(self):
        """The junction after each left lane gave up its straight movement (field step 5)."""
        shared = self.shared_left_sources()
        self.moves[:] = [row for row in self.moves
                         if not (row["kind"] == "Straight" and row["sourceLane"]["index"] in shared)]
        return self

    def generated(self, *, protected, exclusive):
        demoted = protected and bool(self.shared_left_sources())
        split = protected and not demoted
        phases = []
        for pair in ("NS", "EW"):
            here = [row for row in self.moves if self.legs[row["lane"]["index"]] in pair and row["kind"] != "Crosswalk"]
            turning = [row for row in here if row["kind"] in ("CentreTurn", "UTurn")]
            through = [row for row in here if row["kind"] in ("Straight", "KerbTurn")]
            phases += [(through, []), (turning, [])] if split else [(through, turning)]
        if not split:  # the panel reading shows kerb turns going in both vehicle phases of the permissive preset
            for i in (0, 1):
                phases[i][0].extend(row for row in list(phases[1 - i][0]) if row["kind"] == "KerbTurn"
                                    and not any(item is row for item in phases[i][0]))
        walks = [row for row in self.moves if row["kind"] == "Crosswalk"]
        if exclusive:
            phases.append((walks, []))
        else:  # crosswalks run beside the through traffic that does not cross them
            for i, pair in enumerate(("EW", "NS")):
                phases[i * (2 if split else 1)][0].extend(row for row in walks if self.legs[row["lane"]["index"]] in pair)
        movements = []
        for row in self.moves:
            go = sum(1 << i for i, (going, _) in enumerate(phases) if any(item is row for item in going))
            give = sum(1 << i for i, (_, yielding) in enumerate(phases) if any(item is row for item in yielding))
            movements.append({**row, "goMask": go, "yieldMask": give, "signalMask": go | give, "nativeYieldMask": give})
        plan_ = {"groupCount": len(phases), "pedestrianSignalGroupMask": 1 << (len(phases) - 1) if exclusive else 0,
                 "timings": [{"phase": i, "maximumSteps": 20, "clearanceSteps": 10} for i in range(1, len(phases) + 1)],
                 "movements": movements, "nativeInitializationPending": False,
                 "protectedLeftProven": False, "exclusivePedestrianProven": False}  # the script must not use these two
        notes = [{"kind": "LeftDemotedToPermissive"}] if demoted else []
        return plan_, notes

    def concurrent(self, plan_):
        """Every pair with a left turn that shares a green, as the bridge reports it."""
        rows = []
        for turn in plan_["movements"]:
            if turn["kind"] != "CentreTurn":
                continue
            for peer in plan_["movements"]:
                mask = turn["goMask"] & peer["goMask"]
                if peer is turn or not mask:
                    continue
                geometry = overlap(self.curves[turn["lane"]["index"]], self.curves[peer["lane"]["index"]])
                unsafe = peer["kind"] == "UTurn"  # every native U-turn carries the unsafe flag
                rows.append({"centreLane": turn["lane"], "centreSource": turn["sourceLane"], "peerLane": peer["lane"],
                             "peerSource": peer["sourceLane"], "peerKind": peer["kind"], "phaseMask": mask,
                             "nativeForward": "None" if unsafe else geometry, "nativeReverse": "None" if unsafe else geometry,
                             "geometryForward": geometry, "geometryReverse": geometry,
                             "sameSource": turn["sourceLane"] == peer["sourceLane"] and peer["sourceLane"] is not None,
                             "unsafeOverlap": unsafe and geometry != "None"})
        return rows
