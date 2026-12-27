"""枢纽专用预演走真实守卫、真实临时目录锁和离线桥传输。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from test_junction_brief import BriefBridge

import bridge_guard
import hub_joint_preview as hub
import work_order_lock
from test_definition_evidence import preserved, recovered_tool_status, tool_status


def entity(index):
    return {"index": index, "version": 1}


def xyz(x, y, z):
    return {"x": x, "y": y, "z": z}


def lane(index, start, end):
    return {"entity": entity(index), "prefab": entity(900), "width": 1.0, "pathMethods": "Road",
            "startOwnerIndex": start, "endOwnerIndex": end, "curve": [xyz(i, 0, 0) for i in range(4)]}


def span(edge, start, end, lanes):
    return {"edge": entity(edge), "startNode": entity(start), "endNode": entity(end),
            "lanes": [lane(index, start, end) for index in lanes]}


def lane_link(node, first, second, *, pinned=None, original=None):
    return {"node": entity(node), "first": entity(first), "second": entity(second),
            "pinned": entity(pinned) if pinned else None, "externalOriginal": entity(original) if original else None,
            "exampleForward": lane(node + 100, first, second), "exampleReverse": lane(node + 200, second, first),
            "forwardTransferCount": 1, "reverseTransferCount": 1, "matchingLaneCount": 2,
            "source": "Node.ConnectedEdge + SubLane + CarLane + Lane.PathNode"}


def lane_path(route, edges):
    def direction(rows, reverse):
        return [{"from": {"lane": entity(edges[first]), "reverse": reverse}, "via": entity(820 + i),
                 "to": {"lane": entity(edges[last]), "reverse": reverse}, "node": entity(node),
                 "fromEdge": entity(first), "toEdge": entity(last)} for i, (node, first, last) in enumerate(rows)]

    return {"status": "CONTINUOUS_NATIVE_BIDIRECTIONAL", "forward": direction(route, False),
            "reverse": direction([(node, last, first) for node, first, last in reversed(route)], True)}


def complete_native(packet, request):
    hub_packet = packet["hubJoint"]
    facility = hub_packet["facility"]
    joint, sea = request["mode"] == "joint", request["kind"] == "seaway"
    port = {"node": entity(31), "position": xyz(101, 2, -99), "role": "NATIVE_WATERWAY_TERMINAL_CANDIDATE",
            "internalEdge": span(27, 31, 32, [91])}
    ports = {"complete": True, "connected": joint, "reason": "NATIVE_SAME_SCENE_ACCESS_PROVED" if joint else "NATIVE_PORTS_OBSERVED",
             "building": {"entity": entity(80), "prefab": entity(81), "position": dict(facility["position"]),
                          "owner": None, "tempFlags": "Create", "rotation": {"x": 0, "y": 0, "z": 0, "w": 1},
                          "source": "Temp+PrefabRef+Transform+Owner"},
             "waterPorts": [port] if sea else [], "trackLanes": [] if sea else [span(18, 19, 20, [21, 22])],
             "links": [], "accessEdges": [], "trackRoadConflict": None}
    hub_packet.update(temporaryPorts=ports, impact={"complete": True, "safe": True, "issueCount": 0, "nativeIssues": [],
                                                   "existingAffectedCount": 0, "existingAffected": []})
    if sea:
        ports["cargoShipStop"] = {"status": hub.SEA_STOP_UNKNOWN, "stops": [], "source": hub.SEA_STOP_SOURCE}
    else:
        ports["existingRoadBindingStatus"] = "UNOBSERVABLE"
        hub_packet["airportExistingRoadProbeVerified"] = False
        hub_packet["airportRoadBindingStatus"] = "OBSERVED_ON_CANDIDATE_TEMP_ROAD" if joint else "UNOBSERVABLE"
    if not joint:
        return
    anchor = request["anchor"]["index"]
    size = len(request["segments"])
    nodes = [*range(31, 31 + size), anchor]
    candidate_spans = [span(40 + i, nodes[i], nodes[i + 1], [70 + i]) for i in range(size)]
    ports["accessEdges"] = list(reversed(candidate_spans))
    ports["links"] = [lane_link(nodes[i], 40 + i, 39 + i) for i in range(1, size)]
    ports["links"].append(lane_link(anchor, 39 + size, 26, pinned=anchor, original=26))
    route = [(anchor, 26, 39 + size), *((nodes[i], 40 + i, 39 + i) for i in reversed(range(1, size)))]
    hub_packet["segments"] = [{**actual, "id": expected["id"], "joined": True,
                               "originalAnchor": request["anchor"] if i + 1 == size else None}
                              for i, (actual, expected) in enumerate(zip(candidate_spans, request["segments"]))]
    if sea:
        ports["links"].append(lane_link(31, 40, 27))
        ports["facilityBinding"] = "OWNED_WATERWAY_NODE"
        route.append((31, 40, 27))
        last = request["segments"][-1]["end"]
        hub_packet["waterway"] = {
            "status": "READY_FOR_NATIVE_PREVIEW", "gameValidated": False, "asset": {"name": "Medium Seaway", "locked": False,
                "layers": "Waterway", "connectsTo": "Waterway"},
            "tail": {"node": request["anchor"], "position": xyz(last["x"], 0, last["z"]), "edge": entity(26)},
            "ownershipScope": "continuous centerline in the union of owned MapTile triangles",
            "waterScope": "continuous centerline minimum from the native water depth grid; positive depth is not vessel clearance",
            "crossings": {"status": "HORIZONTAL_CANDIDATES_ONLY", "count": 0, "truncated": False, "candidates": []},
            "route": [{"id": row["id"], "minimumDepthMeters": 2, **{end: {k: row[end][k] for k in ("x", "z")}
                       for end in ("start", "end")}} for row in request["segments"]],
        }
    else:
        ports.update(buildingRoad={"edge": entity(40), "curvePosition": 0.1, "source": "Game.Buildings.Building.m_RoadEdge"},
                     trackRoadClearance=hub.RAIL_SEPARATED, facilityBinding="BUILDING_ROAD_EDGE")
    ports["lanePath"] = lane_path(route, {26: 90, 27: 91, **{40 + i: 70 + i for i in range(size)}})


class HubBridge(BriefBridge):
    def __init__(self):
        super().__init__(speed=0.0)
        self.bridge_version = hub.BRIDGE_VERSION
        self.capabilities = [hub.CAPABILITY]
        self.residue = dict.fromkeys(hub.RESIDUE, 0)
        self.native_status = 200
        self.native_action = lambda packet: None
        self.posts = []
        self.failure = False
        self.cleanup_pending = False
        self.cleanup_needs_reload = False
        self.definition_digest = "a" * 64
        self.definition_sequence = 0
        self.definitions_retire_in_get = False
        self.stable_definitions = False

    def ping(self, query):
        return {"ok": True, "version": self.bridge_version, "capabilities": self.capabilities}

    def state(self, query):
        packet = super().state(query)
        packet["simulation"].update(effectiveSpeed=self.speed)
        return packet

    def city_facts(self, query):
        packet = super().city_facts(query)
        packet["bridgeVersion"] = self.bridge_version
        return packet

    def build_tools_status(self, query):
        if self.bridge_version == hub.definition_evidence.BRIDGE_VERSION and query.get("sample") == "cleanup":
            self.definition_sequence += 1
            stamp = hub.definition_evidence.scene_stamp(self.state({}))
            if self.definitions_retire_in_get and self.residue["definitions"]:
                status = recovered_tool_status(stamp, retired=self.residue["definitions"],
                                               sequence=self.definition_sequence, sha=self.definition_digest)
                self.residue["definitions"] = 0
            else:
                status = tool_status(stamp, count=self.residue["definitions"], sha=self.definition_digest,
                                     sequence=self.definition_sequence, isolated=self.stable_definitions)
            status.update(residue=dict(self.residue), hubPreviewCleanupPending=self.cleanup_pending,
                          hubPreviewCleanupNeedsReload=self.cleanup_needs_reload)
            return status
        status = {"tools": [{"stage": "Idle"}], "residue": dict(self.residue), "activeTool": "DefaultToolSystem",
                  "hubPreviewCleanupPending": self.cleanup_pending, "hubPreviewCleanupNeedsReload": self.cleanup_needs_reload}
        if query.get("sample") == "cleanup":
            status.update(samplePhase="cleanup", updateSequence=72, definitionObservation={
                "status": "OBSERVED_NATIVE_DEFINITION_COMPONENTS", "sameFrame": True, "paused": True,
                "before": self.clock, "after": self.clock,
                "evidence": {"complete": True, "total": self.residue["definitions"]},
            })
        return status

    @property
    def clock(self):
        return {"sessionGuid": self.session_guid, "frameIndex": self.frame,
                "loadGeneration": self.generation, "editsSinceCheckpoint": self.edits}

    def receive(self, *, method, url, headers, body, timeout, preserve_http_error=False):
        if method != "POST":
            return super().receive(method=method, url=url, headers=headers, body=body, timeout=timeout,
                                   preserve_http_error=preserve_http_error)
        path = urlsplit(url).path
        self.events.append((method, path, {}))
        assert path == bridge_guard.HUB_JOINT_PREVIEW
        request = json.loads(body)
        self.posts.append(request)
        if self.failure:
            raise bridge_guard.BridgeTransportError("BRIDGE_TRANSPORT_FAILED", "fixture timeout")
        facility = request["facility"]
        scope = hub.PROOF_SCOPE[request["mode"]]
        packet = {"preview": True, "applied": False, "ok": True, "verdict": "pass",
                  "coverage": {"gameValidated": True, "scope": scope, "sameTempScene": request["mode"] == "joint"},
                  "unchanged": {"status": "PASS", "residue": dict(self.residue)},
                  "errorCount": 0, "warningCount": 0, "errors": [], "warnings": [],
                  "willDemolish": {"count": 0, "buildings": 0, "items": []},
                  "hubJoint": {"mode": request["mode"], "kind": request["kind"], "schemaVersion": 1,
                               "facility": {**facility, "position": xyz(facility["x"], 2, facility["z"]),
                                            "appliedRotationDegrees": facility["rotationDegrees"]},
                               "before": self.clock, "after": self.clock, "anchor": request.get("anchor"),
                               "proofScope": scope, "formalSendAuthorized": False,
                               "navigationStatus": hub.SEA_NAVIGATION if request["kind"] == "seaway" else None,
                               "cleanupVerified": True, "applied": False, "ok": True}}
        self.native_action(packet)
        return {"status": self.native_status, "body": json.dumps(packet)}


class HubJointPreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.bridge = HubBridge()
        self.lock = self.folder / "work-order.lock"
        self.summary = self.folder / "audit_summary.json"
        self.plan = self.folder / "plan.json"
        self.identity = {"save_id": "fixture-city", "run_id": "current", "wo_id": "airport-preview",
                         "revision": 17, "synthetic": False}
        self.builder_lock = work_order_lock.WorkOrderLock(lock_path=self.lock, **self.identity)
        self.builder_lock.acquire()
        self.addCleanup(self.builder_lock.release)
        self.write(self.folder / "save-profile.json", {**self.identity, "economy_mode": "unlimited"})
        ledger = work_order_lock.ledger_path(self.lock)
        ledger.parent.mkdir(parents=True, exist_ok=True)
        self.write(ledger, {"cities": {work_order_lock.city_key(self.identity["save_id"], False): {
            "revision_floor": 17, "session_guid": self.bridge.session_guid, "city_name": "Test City"}},
            "slots": {}, "history": [], "pending": None})
        self.write(self.summary, {"identity": self.identity, "build_allowed": False})
        self.write(self.plan, {"schema_version": 1, "proposal_id": "hub-proposal", "save_id": self.identity["save_id"],
                               "synthetic": False, "phases": [{}], "facilities": [
                                   {"id": "AIR", "phase": 1, "place": "at", "prefab": "InternationalAirport01",
                                    "x": 100, "z": -100, "rotation": 90},
                                   {"id": "HARBOR", "phase": 1, "place": "shoreline", "prefab": "CargoHarbor01",
                                    "x": 100, "z": -200}]})

    @staticmethod
    def write(path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def request(self, mode="probe", kind="airport-road"):
        value = {"identity": dict(self.identity), "expected": self.bridge.clock,
                 "facility_id": "AIR" if kind == "airport-road" else "HARBOR", "kind": kind}
        if mode == "joint":
            value.update(anchor=entity(10), segments=[{"id": "access", "prefab": "Medium Seaway" if kind == "seaway" else "Small Road",
                         "start": {"x": 101, "z": -99}, "end": {"x": 101, "z": -70, "node": "10:1"}}])
        return value

    def inspect(self, mode="probe", *, body=None, draft=None):
        report = {"status": "DENY", "construction_release": False}
        try:
            hub.inspect(mode, self.plan, draft, body or self.request(mode), self.builder_lock.token, report,
                        lock_path=self.lock, summary_path=self.summary, transport=self.bridge.receive)
        except (hub.PreviewError, bridge_guard.BridgeGuardError) as exc:
            report["code"] = exc.code
        return report

    def test_handshake_blocks_old_wrong_or_unadvertised_bridge_before_post(self):
        for version, caps in (("0.9.0-searoc.10", [hub.CAPABILITY]), ("0.9.0-searoc.12", [hub.CAPABILITY]),
                              (hub.BRIDGE_VERSION, []),
                              (hub.BRIDGE_VERSION, hub.CAPABILITY)):
            with self.subTest(version=version, caps=caps):
                self.bridge.bridge_version, self.bridge.capabilities = version, caps
                self.assertEqual(self.inspect()["code"], "HUB_PREVIEW_BRIDGE_CAPABILITY")
                self.assertEqual(self.bridge.posts, [])

    def test_wrong_identity_running_or_live_edit_sends_no_preview(self):
        request = self.request()
        request["identity"]["wo_id"] = "another-work-order"
        self.assertEqual(self.inspect(body=request)["code"], "HUB_PREVIEW_LOCK_MISMATCH")
        self.bridge.speed = 1
        self.assertEqual(self.inspect()["code"], "HUB_PREVIEW_SCENE_CHANGED")
        self.bridge.speed = 0
        request = self.request()
        self.bridge.edits += 1
        self.assertEqual(self.inspect(body=request)["code"], "HUB_PREVIEW_SCENE_CHANGED")
        self.assertEqual(self.bridge.posts, [])

    def test_first_actual_stop_line_stops_and_missing_health_never_becomes_zero(self):
        self.bridge.deadlock_on_read = 1
        deadlock = self.inspect()
        self.assertEqual(deadlock["code"], "HUB_PREVIEW_STOP_LINE")
        self.assertGreater(deadlock["stop_lines_before"]["stop_lines"]["deadlocks"], 0)
        self.assertFalse(any(path == "/city/facts" for _, path, _ in self.bridge.events))
        self.bridge.locked.clear()
        self.bridge.health.pop("no_water")
        missing = self.inspect()
        self.assertEqual(missing["code"], "HUB_PREVIEW_STOP_LINES_UNAVAILABLE")
        self.assertIsNone(missing["stop_lines_before"]["stop_lines"]["no_water"])
        self.assertEqual(self.bridge.posts, [])

    def test_seaway_cannot_use_road_or_unbound_native_end(self):
        bad = self.request("joint", "seaway")
        bad["segments"][0]["prefab"] = "Narrow Boatway"
        self.assertEqual(self.inspect("joint", body=bad)["code"], "HUB_PREVIEW_SCOPE")
        bad["segments"][0]["prefab"] = "Medium Seaway"
        bad["segments"][0]["end"]["node"] = "10:2"
        self.assertEqual(self.inspect("joint", body=bad)["code"], "HUB_PREVIEW_SCOPE")
        self.assertEqual(self.bridge.events, [])

    def test_one_specialized_post_with_incomplete_native_proof_is_diagnostic(self):
        result = self.inspect("joint", body=self.request("joint", "seaway"))
        self.assertEqual(result["code"], "HUB_PREVIEW_NATIVE_UNVERIFIED")
        self.assertEqual(len(self.bridge.posts), 1)
        self.assertEqual(self.bridge.posts[0]["segments"][0]["prefab"], "Medium Seaway")
        self.assertEqual(result["before"], result["after"])
        self.assertIn("HUB_NATIVE_PORTS_UNVERIFIED", result["native_validation_errors"])
        self.assertFalse(result["construction_release"])
        self.assertTrue(work_order_lock.read_lock(self.lock)["token"] == self.builder_lock.token,
                        "preview must preserve the held test lock")

    def test_native_probe_and_seaway_joint_evidence_paths_can_pass(self):
        for mode, kind in (("probe", "airport-road"), ("probe", "seaway"), ("joint", "seaway")):
            with self.subTest(mode=mode, kind=kind):
                body = self.request(mode, kind)
                if mode == "joint":
                    first = body["segments"][0]
                    first["end"], last = {"x": 101, "z": -85}, first["end"]
                    body["segments"].append({**first, "id": "tail", "start": first["end"], "end": last})
                self.bridge.native_action = lambda packet: complete_native(packet, self.bridge.posts[-1])
                result = self.inspect(mode, body=body)
                self.assertEqual(result["status"], "PROBE_OBSERVED" if mode == "probe" else "JOINT_PREVIEW_OBSERVED", result)
                self.assertFalse(result["construction_release"])
                self.assertEqual(result["native_validation_errors"], [])
                self.assertEqual(result["request"]["facility"]["prefab"], hub.FACILITIES[kind])
                if kind == "seaway":
                    self.assertEqual(result["cargo_ship_stop_status"], hub.SEA_STOP_UNKNOWN)
                    self.assertEqual(result["navigation_status"], hub.SEA_NAVIGATION)
                else:
                    self.assertFalse(result["airport_existing_road_probe_verified"])
        self.assertEqual(len(self.bridge.posts), 3)

    def test_candidate_airport_road_weak_same_scene_evidence_cannot_pass(self):
        def partial(packet):
            complete_native(packet, self.bridge.posts[-1])
            joint = packet["hubJoint"]
            joint["airportRoadBindingStatus"] = "UNVERIFIED_ON_CANDIDATE_TEMP_ROAD"
            joint["temporaryPorts"].update(complete=False, connected=False, facilityBinding="UNOBSERVABLE",
                                           reason="NATIVE_BUILDING_ROAD_BINDING_UNOBSERVED")
            joint.update(ok=False, reason="hub_native_ports_or_connection_unverified")
            packet.update(ok=False, verdict="inconclusive")

        self.bridge.native_action = partial
        result = self.inspect("joint")
        self.assertEqual(result["status"], "DENY")
        self.assertIn("HUB_NATIVE_AIRPORT_TEMP_ROAD_BINDING_UNVERIFIED", result["native_validation_errors"])
        evidence = result["native"]["body"]["hubJoint"]["temporaryPorts"]
        self.assertEqual(evidence["lanePath"]["status"], "CONTINUOUS_NATIVE_BIDIRECTIONAL")
        self.assertEqual(evidence["trackRoadClearance"], hub.RAIL_SEPARATED)

    def test_observed_temp_pose_honors_native_tolerance_without_accepting_another_site(self):
        def shift(delta):
            def action(packet):
                complete_native(packet, self.bridge.posts[-1])
                packet["hubJoint"]["temporaryPorts"]["building"]["position"]["x"] += delta
            return action

        self.bridge.native_action = shift(0.03)
        self.assertEqual(self.inspect()["status"], "PROBE_OBSERVED")
        self.bridge.native_action = shift(0.06)
        self.assertIn("HUB_NATIVE_PORTS_UNVERIFIED", self.inspect()["native_validation_errors"])

    def test_airport_existing_road_probe_needs_native_binding_and_matching_clearance(self):
        def live_road(packet):
            complete_native(packet, self.bridge.posts[-1])
            joint = packet["hubJoint"]
            ports = joint["temporaryPorts"]
            joint.update(airportRoadBindingStatus="OBSERVED_LIVE_ROAD", airportExistingRoadProbeVerified=True)
            ports.update(existingRoadBindingStatus="OBSERVED_LIVE_ROAD", trackRoadClearance=hub.RAIL_SEPARATED,
                         existingRoad={"road": span(30, 31, 32, [33]), "prefab": entity(34),
                                       "curve": [xyz(i, 0, 0) for i in range(4)], "curvePosition": 0.1},
                         buildingRoad={"edge": entity(30), "curvePosition": 0.1, "source": "Game.Buildings.Building.m_RoadEdge"})

        self.bridge.native_action = live_road
        observed = self.inspect()
        self.assertEqual(observed["status"], "AIRPORT_EXISTING_ROAD_PROBE_OBSERVED")
        self.assertTrue(observed["airport_existing_road_probe_verified"])
        self.assertFalse(observed["construction_release"])

        def mismatched_edge(packet):
            live_road(packet)
            packet["hubJoint"]["temporaryPorts"]["buildingRoad"]["edge"] = entity(99)

        self.bridge.native_action = mismatched_edge
        denied = self.inspect()
        self.assertIn("HUB_NATIVE_AIRPORT_LIVE_ROAD_PROOF_INVALID", denied["native_validation_errors"])

    def test_bound_cargo_stop_does_not_turn_into_navigation_clearance(self):
        def cargo_stop(packet):
            complete_native(packet, self.bridge.posts[-1])
            packet["hubJoint"]["temporaryPorts"]["cargoShipStop"].update(status=hub.SEA_STOP_OBSERVED, stops=[{
                "entity": entity(98), "prefab": entity(97), "owner": entity(80), "ownedWatercraftLane": True,
                "accessLane": entity(91), "accessPosition": 0.8}])

        self.bridge.native_action = cargo_stop
        result = self.inspect("joint", body=self.request("joint", "seaway"))
        self.assertEqual(result["status"], "JOINT_PREVIEW_OBSERVED")
        self.assertEqual(result["cargo_ship_stop_status"], hub.SEA_STOP_OBSERVED)
        self.assertEqual(result["navigation_status"], hub.SEA_NAVIGATION)

        def unbound_stop(packet):
            cargo_stop(packet)
            packet["hubJoint"]["temporaryPorts"]["cargoShipStop"]["stops"][0]["accessLane"] = None

        self.bridge.native_action = unbound_stop
        result = self.inspect("joint", body=self.request("joint", "seaway"))
        self.assertIn("HUB_NATIVE_CARGO_STOP_PROOF_INVALID", result["native_validation_errors"])

    def test_valid_native_packet_with_contradictory_observation_is_denied(self):
        def wrong_anchor(payload):
            payload["hubJoint"]["segments"][0]["originalAnchor"] = {"index": 10, "version": 2}

        def track_unknown(payload):
            payload["hubJoint"]["temporaryPorts"]["trackRoadClearance"] = "UNKNOWN"

        def lane_missing(payload):
            payload["hubJoint"]["temporaryPorts"]["links"][0]["forwardTransferCount"] = 0

        def disjoint_lane(payload):
            payload["hubJoint"]["temporaryPorts"]["lanePath"]["forward"][1]["from"]["reverse"] = True

        def crossing(payload):
            payload["hubJoint"]["waterway"]["crossings"].update(count=1, candidates=[{"entity": entity(99)}])

        def dirty(payload):
            payload["unchanged"]["residue"]["definitions"] = 1

        def protected(payload):
            payload["hubJoint"]["impact"].update(existingAffectedCount=1, existingAffected=[{"original": entity(95)}])

        def two_scenes(payload):
            payload["coverage"]["sameTempScene"] = False

        for kind, change, expected in (
            ("airport-road", wrong_anchor, "HUB_NATIVE_ACCESS_CHAIN_UNVERIFIED"),
            ("airport-road", track_unknown, "HUB_NATIVE_AIRPORT_ROAD_OR_TRACK_UNVERIFIED"),
            ("airport-road", lane_missing, "HUB_NATIVE_EXTERNAL_ANCHOR_UNVERIFIED"),
            ("seaway", crossing, "HUB_NATIVE_WATER_SITE_UNVERIFIED"),
            ("seaway", disjoint_lane, "HUB_NATIVE_CONTINUOUS_LANES_UNVERIFIED"),
            ("seaway", dirty, "HUB_NATIVE_CLEANUP_UNVERIFIED"),
            ("seaway", protected, "HUB_NATIVE_PROTECTED_IMPACT_UNVERIFIED"),
            ("seaway", two_scenes, "HUB_NATIVE_PROOF_SCOPE_UNVERIFIED"),
        ):
            with self.subTest(change=change.__name__):
                def action(packet):
                    complete_native(packet, self.bridge.posts[-1])
                    change(packet)

                self.bridge.native_action = action
                report = self.inspect("joint", body=self.request("joint", kind))
                self.assertEqual(report["status"], "DENY")
                self.assertIn(expected, report["native_validation_errors"])

    def test_post_timeout_not_resent_and_after_stop_still_checked(self):
        self.bridge.failure = True
        self.bridge.deadlock_on_read = 2
        result = self.inspect()
        self.assertEqual(result["code"], "HUB_PREVIEW_STOP_LINE")
        self.assertEqual(result["native_validation_errors"], ["HUB_NATIVE_OUTCOME_UNKNOWN"])
        self.assertEqual(len(self.bridge.posts), 1)
        self.assertEqual(result["stop_lines_after"]["stop_lines"]["deadlocks"], 1)

    def test_native_cleanup_pending_refuses_before_or_after_the_single_post(self):
        self.bridge.cleanup_pending = True
        self.assertEqual(self.inspect()["code"], "HUB_PREVIEW_TOOLS_BUSY")
        self.assertEqual(self.bridge.posts, [])
        self.bridge.cleanup_pending = False

        def interrupt(packet):
            complete_native(packet, self.bridge.posts[-1])
            self.bridge.cleanup_pending = True

        self.bridge.native_action = interrupt
        result = self.inspect()
        self.assertEqual(result["code"], "HUB_PREVIEW_CLEANUP_UNVERIFIED")
        self.assertEqual(len(self.bridge.posts), 1)

    def test_14_waits_for_native_cleanup_without_promoting_nonzero_residue(self):
        self.bridge.bridge_version = hub.sim_hold.CLEANUP_WINDOW_VERSION
        self.bridge.capabilities.append(hub.sim_hold.CLEANUP_WINDOW_CAPABILITY)
        self.bridge.residue["definitions"] = 22

        def reached_native_zero(packet):
            complete_native(packet, self.bridge.posts[-1])
            self.bridge.residue["definitions"] = 0
            packet["unchanged"]["residue"]["definitions"] = 0

        self.bridge.native_action = reached_native_zero
        result = self.inspect()
        self.assertEqual(result["status"], "PROBE_OBSERVED")
        self.assertEqual(result["tools_before"]["residue"]["definitions"], 22)
        self.assertEqual(result["tools_after"]["residue"]["definitions"], 0)
        self.assertEqual(len(self.bridge.posts), 1)

    def test_14_needs_advertised_window_and_final_raw_zero(self):
        self.bridge.bridge_version = hub.sim_hold.CLEANUP_WINDOW_VERSION
        self.assertEqual(self.inspect()["code"], "HUB_PREVIEW_BRIDGE_CAPABILITY")
        self.assertEqual(self.bridge.posts, [])
        self.bridge.capabilities.append(hub.sim_hold.CLEANUP_WINDOW_CAPABILITY)
        self.bridge.residue["definitions"] = 22
        result = self.inspect()
        self.assertEqual(result["code"], "HUB_PREVIEW_CLEANUP_UNVERIFIED")
        self.assertEqual(len(self.bridge.posts), 1)

    def test_15_requires_native_scope_and_fresh_same_set_readback(self):
        definitions = hub.definition_evidence
        self.bridge.bridge_version = definitions.BRIDGE_VERSION
        self.bridge.capabilities.append(definitions.CAPABILITY)
        self.bridge.residue["definitions"] = 874
        blocked = self.inspect()
        self.assertEqual(blocked["code"], "HUB_PREVIEW_TOOLS_BUSY", blocked)
        self.assertEqual(self.bridge.posts, [])
        self.bridge.definitions_retire_in_get = True

        def native(packet):
            complete_native(packet, self.bridge.posts[-1])
            stamp = self.bridge.posts[-1]["expected"]
            packet["definitionScope"] = preserved({**stamp, "count": 0, "sha256": "a" * 64, "definitionsSha256": "a" * 64})
            packet["unchanged"]["residue"]["definitions"] = 0

        self.bridge.native_action = native
        result = self.inspect()
        self.assertEqual(result["status"], "PROBE_OBSERVED", result)
        self.assertEqual(result["definition_baseline"], result["definition_after"])
        self.assertEqual(result["tools_before"]["definitionRecovery"]["retiredCount"], 874)

        def changed(packet):
            native(packet)
            self.bridge.definition_digest = "b" * 64

        self.bridge.native_action = changed
        result = self.inspect()
        self.assertEqual(result["code"], "HUB_PREVIEW_CLEANUP_UNVERIFIED", result)
        self.assertEqual(len(self.bridge.posts), 2)

    def test_new_15_previews_with_2088_unchanged_definitions_but_rejects_warnings_and_changed_set(self):
        definitions = hub.definition_evidence
        self.bridge.bridge_version = definitions.BRIDGE_VERSION
        self.bridge.capabilities.extend([definitions.CAPABILITY, definitions.STABLE_CAPABILITY])
        self.bridge.stable_definitions = True
        self.bridge.residue["definitions"] = 2088

        def native(packet):
            complete_native(packet, self.bridge.posts[-1])
            stamp = self.bridge.posts[-1]["expected"]
            packet["definitionScope"] = preserved({**stamp, "count": 2088, "sha256": "a" * 64,
                                                   "definitionsSha256": "a" * 64, "isolation": definitions.STABLE_ISOLATION})
            packet["unchanged"]["residue"]["definitions"] = 2088

        self.bridge.native_action = native
        result = self.inspect()
        self.assertEqual(result["status"], "PROBE_OBSERVED", result)
        self.assertEqual(result["definition_baseline"], result["definition_after"])
        self.assertEqual(result["definition_after"]["count"], 2088)

        def warning(packet):
            native(packet)
            packet.update(warningCount=1, warnings=[{"type": "OverlapExisting"}])

        self.bridge.native_action = warning
        result = self.inspect()
        self.assertEqual(result["code"], "HUB_PREVIEW_NATIVE_UNVERIFIED", result)
        self.assertIn("HUB_NATIVE_ERRORS_OR_WARNINGS", result["native_validation_errors"])

        def changed(packet):
            native(packet)
            self.bridge.definition_digest = "b" * 64

        self.bridge.native_action = changed
        result = self.inspect()
        self.assertEqual(result["code"], "HUB_PREVIEW_CLEANUP_UNVERIFIED", result)
        self.assertEqual(len(self.bridge.posts), 3)

    def test_native_reload_required_cannot_clear_from_idle_or_empty_tools(self):
        self.bridge.cleanup_needs_reload = True
        result = self.inspect()
        self.assertEqual(result["code"], "HUB_PREVIEW_CLEANUP_RELOAD_REQUIRED")
        self.assertEqual(self.bridge.posts, [])
        self.bridge.cleanup_needs_reload = False

        def needs_reload(packet):
            complete_native(packet, self.bridge.posts[-1])
            self.bridge.cleanup_needs_reload = True

        self.bridge.native_action = needs_reload
        result = self.inspect()
        self.assertEqual(result["code"], "HUB_PREVIEW_CLEANUP_RELOAD_REQUIRED")
        self.assertEqual(len(self.bridge.posts), 1)

    def test_guarded_cli_refusal_preserves_same_native_failure_and_cannot_overwrite(self):
        request_file, out = self.folder / "request.json", self.folder / "diagnostic.json"
        self.write(request_file, self.request())
        self.bridge.native_status = 409
        payload = {"reason": "fixture rejected by native tool", "warnings": [{"type": "OverlapExisting"}]}
        self.bridge.native_action = lambda packet: packet.update(payload)
        args = ["probe", "--plan", str(self.plan), "--request", str(request_file),
                "--lock-token", self.builder_lock.token, "--out", str(out)]
        with (patch.object(bridge_guard, "DEFAULT_LOCK_PATH", self.lock),
              patch.object(work_order_lock, "DEFAULT_AUDIT_SUMMARY", self.summary),
              patch.object(bridge_guard, "_urllib_transport", self.bridge.receive)):
            self.assertEqual(hub.main(args), 1)
            initial = out.read_bytes()
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                hub.main(args)
            self.assertEqual(out.read_bytes(), initial)
        report = json.loads(initial)
        self.assertEqual(len(self.bridge.posts), 1)
        self.assertEqual(report["native"]["http_status"], 409)
        self.assertEqual(report["native"]["body"]["warnings"], payload["warnings"])
        self.assertFalse(self.builder_lock.token in initial.decode(), "diagnostic contains the held test lock credential")


if __name__ == "__main__":
    unittest.main()
