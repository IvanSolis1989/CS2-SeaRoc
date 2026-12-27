"""Exercise the TIA CLI with the real lock/bridge guard and a simulated .10 session."""
import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from test_junction_review import FakeBridge, ROADS, audit_city_systems, bridge_guard, jr
from test_city_plan import sample as example_plan

import city_facts
import city_plan
import pilot_continuity as pc
import plan_executor
import sim_hold
import work_order_lock


FACT_FIELDS = {
    "no_water": ("water", "buildingsWithoutWater"),
    "no_power": ("electricity", "buildingsWithoutPower"),
    "sewage_backup": ("water", "buildingsWithSewageBackup"),
}
PROPOSAL = "cargo-port-proposal"
IDENTITY = {"save_id": "test-city-save", "run_id": "sample-1", "wo_id": f"{PROPOSAL}-p1", "revision": 10}
SESSION_GUID = str(uuid4())
INSTIGATOR_GUID = str(uuid4())
BRIDGE_VERSION = "0.9.0-searoc.10"


class BriefBridge(FakeBridge):
    """Simulate native read shapes and reject any write other than simulation control."""

    def __init__(self, *, speed=4.0):
        super().__init__()
        self.speed = speed
        self.generation = 4
        self.session_guid = SESSION_GUID
        self.instigator_guid = INSTIGATOR_GUID
        self.edits = 0
        self.events = []
        self.checkpoints = []
        self.health = dict.fromkeys(FACT_FIELDS, 0)
        self.late_service_outage = None
        self.missing_approach = False
        self.unreadable_inbound = False
        self.omit_directional_page = False
        self.fail_read = None
        self.change_on_traffic = None
        self.on_traffic = None
        self.deadlock_on_read = None
        self.vehicles_reads = 0

    def ping(self, query):
        return {"ok": True, "version": BRIDGE_VERSION}

    def state(self, query):
        if self.speed:
            self.frame += 11
        return {
            "cityName": "Test City", "cityLoaded": True, "isLoading": False,
            "simulation": {"paused": self.speed == 0, "selectedSpeed": self.speed, "frameIndex": self.frame,
                           "gameDateTime": "2029-01-13 08:54:00", "forcedPause": None},
            "session": {"sessionGuid": self.session_guid, "loadGeneration": self.generation,
                        "instigatorGuid": self.instigator_guid, "editsSinceCheckpoint": self.edits,
                        "loadedFrameIndex": 4_000_000, "lastLoad": None,
                        "options": {"unlimitedMoney": True}},
        }

    def city_vehicles(self, query):
        self.vehicles_reads += 1
        if self.vehicles_reads == self.deadlock_on_read:
            self.locked.add(20001)  # Global deadlock outside the review junctions.
        packet = super().city_vehicles(query)
        packet["area"] = None
        return packet

    def city_facts(self, query):
        if query["sections"] == "traffic":
            sections = super().city_facts(query)["sections"]
            traffic = sections["traffic"]["data"]
            count = len(traffic["queues"]["items"])
            traffic["queues"].update(totalMatches=count, returned=count)
            traffic["roadsWithQueue"] = count
        else:
            assert set(query["sections"].split(",")) == {"water", "electricity"}, query
            sections = {section: {"ok": True, "data": {}} for section, _ in FACT_FIELDS.values()}
            for key, (section, field) in FACT_FIELDS.items():
                if key in self.health:
                    sections[section]["data"][field] = self.health[key]
            if self.checkpoints and self.late_service_outage:
                section, field = FACT_FIELDS[self.late_service_outage]
                sections[section]["data"][field] = 7
            self.checkpoints.append((self.frame, self.generation, self.speed))
        return {"schemaVersion": city_facts.SCHEMA_VERSION, "bridgeVersion": BRIDGE_VERSION,
                "gameVersion": "1.5.4f1", "cityName": "Test City", "frameIndex": self.frame,
                "simulationPaused": self.speed == 0, "stalenessWarning": None, "sections": sections}

    def city_traffic(self, query):
        if self.on_traffic:
            action, self.on_traffic = self.on_traffic, None
            action()
        if self.change_on_traffic:
            change, self.change_on_traffic = self.change_on_traffic, None
            setattr(self, change, getattr(self, change) + 1)
        packet = super().city_traffic(query)
        if "junctions" in packet:
            if self.omit_directional_page:
                packet.pop("junctions")
            else:
                junction = packet["junctions"]["items"][0]
                approaches = junction["approaches"]
                junction.update(roadsConnected=len(approaches), volume=sum(row["volume"] for row in approaches))
                roads = {row["road"]["index"]: row for row in self.graph["roads"]}
                for row in approaches:
                    row["nodeIsEnd"] = roads[row["road"]["index"]]["endNode"] == junction["node"]["index"]
                if self.missing_approach:
                    approaches.pop()
                if self.unreadable_inbound:
                    approaches[0]["inboundFlowByPeriod"] = None
        return packet

    def receive(self, *, method, url, headers, body, timeout, preserve_http_error=False):
        parts = urlsplit(url)
        route, query = parts.path, dict(parse_qsl(parts.query))
        self.events.append((method, route, query))
        if method == "POST":
            if route != "/sim/control" or body is not None:
                raise AssertionError((method, route, body))
            if query.get("paused", "").lower() == "true" and len(query) == 1:
                self.speed = 0.0
            elif query.keys() == {"speed"}:
                self.speed = float(query["speed"])
            else:
                raise AssertionError(query)
            packet = {"paused": self.speed == 0, "selectedSpeed": self.speed}
        elif route == self.fail_read:
            raise bridge_guard.BridgeTransportError("BRIDGE_HTTP_ERROR", f"synthetic read failure for {route}")
        else:
            packet = getattr(self, route.strip("/").replace("/", "_").replace("-", "_"))(query)
        return {"status": 200, "body": json.dumps(packet)}


class ContinuityBriefBridge(BriefBridge):
    def __init__(self):
        super().__init__(speed=0.0)
        self.graph["junctions"][1]["segmentsConnected"] = 2
        self.continuity_frame_offset = 0
        self.bad_graph_page = False

    def ping(self, query):
        return {"ok": True, "version": pc.BRIDGE_VERSION}

    def state(self, query):
        packet = super().state(query)
        packet["simulation"]["effectiveSpeed"] = self.speed
        return packet

    def city_facts(self, query):
        packet = super().city_facts(query)
        packet["bridgeVersion"] = pc.BRIDGE_VERSION
        return packet

    @staticmethod
    def ref(index):
        return {"index": index, "version": 1}

    def city_road_graph(self, query):
        if "continuityNodeIndex" not in query:
            if self.bad_graph_page:
                return {"roadsMatched": 0, "roads": [{}], "junctions": []}
            return super().city_road_graph(query)
        assert query == {"continuityNodeIndex": "2", "continuityNodeVersion": "1"}, query
        node = self.ref(2)
        moves = []
        for source, target, lane, direction in ((1000, 1001, 3000, "start_to_end"), (1001, 1000, 4000, "end_to_start")):
            moves.append({"fromEdge": self.ref(source), "toEdge": self.ref(target), "fromLane": self.ref(lane),
                          "toLane": self.ref(lane + 1), "connectorLane": self.ref(lane + 2), "connectorOwner": node,
                          "fromLaneOwner": self.ref(source), "toLaneOwner": self.ref(target),
                          "fromDirection": direction, "toDirection": direction, "allowed": True})
        return {"frameIndex": self.frame + self.continuity_frame_offset, "sameFrame": True, "sessionGuid": self.session_guid,
                "loadGeneration": self.generation, "editsSinceCheckpoint": self.edits,
                "vehicleContinuity": {"node": node, "owner": None, "complete": True, "reason": None,
                                      "segmentsConnected": 2, "roadsConnected": 2, "movements": moves,
                                      "edges": [{"edge": self.ref(1000), "owner": None, "nodeEnd": "end"},
                                                {"edge": self.ref(1001), "owner": None, "nodeEnd": "start"}]}}


class JunctionBriefTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.lock_path = self.folder / "work-order.lock"
        self.review_path = self.folder / "review.json"
        self.plan_path = self.folder / "plans" / "plan.json"
        self.plan_path.parent.mkdir()
        self.approval_path = self.plan_path.with_suffix(".approval.json")
        self.order_path = self.folder / "order.json"
        self.plan = example_plan()
        self.plan.update(proposal_id=PROPOSAL, city_name="Test City", save_id=IDENTITY["save_id"])
        self.plan["zones"] = [{"id": "Z-test", "phase": 1, "zone": "Residential High", "density": "high",
                               "rect": [-20, -20, 20, 20]}]
        self.write_plan()
        for module in (bridge_guard, work_order_lock):
            lock_path = patch.object(module, "DEFAULT_LOCK_PATH", self.lock_path)
            lock_path.start()
            self.addCleanup(lock_path.stop)
        ledger = work_order_lock.ledger_path(self.lock_path)
        ledger.parent.mkdir(parents=True)
        ledger.write_text(json.dumps({
            "cities": {work_order_lock.city_key(IDENTITY["save_id"], False): {
                "revision_floor": 0, "session_guid": SESSION_GUID, "city_name": "Test City",
            }},
            "slots": {}, "history": [], "pending": None,
        }), encoding="utf-8")

    def write_plan(self):
        self.plan_path.write_text(json.dumps(self.plan), encoding="utf-8")
        approval = city_plan.approve(self.plan, [1], "Test Fixture Mayor", "Synthetic approval for a regression test")
        self.approval_path.write_text(json.dumps(approval), encoding="utf-8")
        self.steps = plan_executor._plan_steps(self.plan, 1)

    def acquire(self, *, synthetic=False, **identity):
        lock = work_order_lock.acquire(**{**IDENTITY, **identity}, synthetic=synthetic, lock_path=self.lock_path)
        self.lock_token = lock["token"]

    def run_tool(self, tool, *argv):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = tool.main([str(arg) for arg in argv])
        return code, json.loads(output.getvalue())

    def sample(self, bridge, *where, token=None, out=None, **identity):
        token = self.lock_token if token is None else token
        order_args = []
        if "--preflight" not in where:
            order = {
                **IDENTITY, **identity, "synthetic": False, "proposal_id": PROPOSAL,
                "plan": str(self.plan_path), "approval": str(self.approval_path),
                "phase": 1, "plan_sha256": city_plan.plan_sha256(self.plan), "steps": self.steps,
            }
            self.order_path.write_text(json.dumps(order), encoding="utf-8")
            order_args = ["--work-order", self.order_path]
        with patch.object(bridge_guard, "_urllib_transport", bridge.receive), patch.object(sim_hold, "SETTLE_S", 0):
            return self.run_tool(
                jr, "sample", *where, *order_args, "--brief", "--lock-token", token, "--out", out or self.review_path,
                "--proposal-id", PROPOSAL,
                *(arg for name, value in (IDENTITY | identity).items() for arg in ("--" + name.replace("_", "-"), value)),
            )

    def first(self, bridge, **kwargs):
        return self.sample(bridge, "--plan", self.plan_path, "--phase", 1, **kwargs)

    def paused_continuity(self, bridge):
        with patch.object(bridge_guard, "_urllib_transport", bridge.receive):
            return self.run_tool(
                jr, "sample", "--site=0,0,20", "--preflight", "--paused-read-only", "--expected-frame", bridge.frame,
                "--continuity-node", "2:1", "--out", self.review_path, "--proposal-id", PROPOSAL,
                *(arg for name, value in IDENTITY.items() for arg in ("--" + name.replace("_", "-"), value)),
            )

    def test_paused_cli_uses_dedicated_continuity_reply_alongside_graph_pages(self):
        bridge = ContinuityBriefBridge()
        start = bridge.frame
        code, receipt = self.paused_continuity(bridge)
        self.assertEqual(code, 0, receipt)
        self.assertEqual(bridge.frame, start)
        self.assertEqual(self.posts(bridge), [])
        graphs = [query for method, path, query in bridge.events if method == "GET" and path == pc.ROAD_GRAPH]
        self.assertTrue(any("radius" in query for query in graphs))
        self.assertEqual([query for query in graphs if "continuityNodeIndex" in query],
                         [{"continuityNodeIndex": "2", "continuityNodeVersion": "1"}])
        review = json.loads(self.review_path.read_bytes())
        self.assertEqual(review["kind"], jr.PREFLIGHT_KIND)
        self.assertEqual(pc.node_ref(review["samples"][0][pc.FIELD][0]), (2, 1))
        self.assertTrue(review["required_intersection_ids"])

    def test_paused_cli_rejects_different_frame_in_dedicated_continuity_reply(self):
        bridge = ContinuityBriefBridge()
        bridge.continuity_frame_offset = 1
        code, receipt = self.paused_continuity(bridge)
        self.assertEqual(code, 2, receipt)
        self.assertEqual(receipt["status"], pc.ContinuityError.code)
        self.assertFalse(self.review_path.exists())
        self.assertEqual(self.posts(bridge), [])

    def test_continuity_does_not_exempt_regular_graph_pages_from_guard(self):
        bridge = ContinuityBriefBridge()
        bridge.bad_graph_page = True
        code, receipt = self.paused_continuity(bridge)
        self.assertEqual(code, 2, receipt)
        self.assertIn("路网明细或分页计数无效", receipt["error"])
        self.assertFalse(self.review_path.exists())
        self.assertFalse(any("continuityNodeIndex" in query for _, _, query in bridge.events))

    def test_paused_cli_never_sends_mixed_or_undeclared_dedicated_query(self):
        cases = ({"continuityNodeIndex": 2, "continuityNodeVersion": 1, "radius": 10},
                 {"continuityNodeIndex": 2, "continuityNodeVersion": 9})
        for params in cases:
            with self.subTest(params=params):
                bridge = ContinuityBriefBridge()

                def corrupt_query(read, refs):
                    self.assertEqual(refs, [(2, 1)])
                    return [read(pc.ROAD_GRAPH, **params)]

                with patch.object(pc, "read_nodes", side_effect=corrupt_query):
                    code, receipt = self.paused_continuity(bridge)
                self.assertEqual(code, 2, receipt)
                self.assertEqual(receipt["status"], pc.ContinuityError.code)
                self.assertFalse(self.review_path.exists())
                self.assertFalse(any("continuityNodeIndex" in query for _, _, query in bridge.events))

    def sheet(self):
        return self.run_tool(jr, "sheet", "--input", self.review_path)

    def posts(self, bridge):
        return [(route, args) for method, route, args in bridge.events if method == "POST"]

    def test_sample_uses_one_paused_load_and_restores_actual_original_speed(self):
        for speed in (4.0, 0.0):
            with self.subTest(speed=speed):
                if not self.lock_path.exists():
                    self.acquire()
                bridge = BriefBridge(speed=speed)
                code, result = self.first(bridge)
                self.assertEqual((code, result["basis"]), (0, "approach"), result)
                evidence = json.loads(self.review_path.read_text(encoding="utf-8"))
                self.assertEqual(len(evidence["samples"]), 1)
                self.assertTrue(any(junction["readings"][0]["approaches"] for junction in evidence["junctions"]))
                self.assertGreaterEqual(len(bridge.checkpoints), 2)
                self.assertEqual(set(bridge.checkpoints), {(evidence["samples"][0]["frame_index"], bridge.generation, 0.0)})
                self.assertEqual(bridge.speed, speed)
                self.assertEqual(len(self.posts(bridge)), 2 if speed else 0)
                self.assertEqual(work_order_lock.read_lock(self.lock_path)["token"], self.lock_token)

    def test_mismatched_identity_or_token_never_controls_simulation(self):
        self.acquire()
        for wrong in ({"token": uuid4().hex}, {"run_id": "another"}, {"save_id": "another"},
                      {"wo_id": "another"}, {"revision": IDENTITY["revision"] + 1}):
            with self.subTest(wrong=wrong):
                bridge = BriefBridge()
                code, result = self.first(bridge, **wrong)
                self.assertNotEqual(code, 0, result)
                self.assertIn(result["status"], {"LOCK_MISMATCH", "BRIDGE_LOCK_TOKEN_MISMATCH"}, result)
                self.assertEqual(self.posts(bridge), [])
                self.assertFalse(self.review_path.exists())
        work_order_lock.release(self.lock_token, lock_path=self.lock_path)
        self.acquire(synthetic=True)
        bridge = BriefBridge()
        code, result = self.first(bridge)
        self.assertNotEqual(code, 0, result)
        self.assertEqual(result["status"], "LOCK_MISMATCH", result)
        self.assertEqual(self.posts(bridge), [])

    def test_other_loaded_save_cannot_be_paused_with_a_valid_lock(self):
        self.acquire()
        bridge = BriefBridge()
        bridge.session_guid = str(uuid4())
        code, result = self.first(bridge)
        self.assertNotEqual(code, 0, result)
        self.assertEqual(result["status"], "TIA_BRIEF_SCENE_CHANGED", result)
        self.assertEqual(self.posts(bridge), [])
        self.assertFalse(self.review_path.exists())

    def test_global_deadlock_immediately_stops_on_first_or_intermediate_read(self):
        self.acquire()
        for read in (1, 2):
            with self.subTest(read=read):
                bridge = BriefBridge()
                bridge.deadlock_on_read = read
                code, result = self.first(bridge)
                self.assertNotEqual(code, 0, result)
                self.assertEqual(result["status"], "TIA_BRIEF_STOP_LINE", result)
                self.assertEqual(result["observation"]["deadlocks"]["deadlocks"]["count"], 1)
                self.assertEqual(bridge.speed, 0)
                self.assertEqual(len(self.posts(bridge)), 1)
                self.assertEqual(bridge.vehicles_reads, read)
                deadlock_at = max(i for i, (_, route, _) in enumerate(bridge.events) if route == "/city/vehicles")
                self.assertEqual({route for _, route, _ in bridge.events[deadlock_at + 1:]} - {"/state"}, set())
                self.assertFalse(self.review_path.exists())

    def test_each_native_service_stop_line_prevents_sample_and_resume(self):
        self.acquire()
        for key in FACT_FIELDS:
            with self.subTest(key=key):
                bridge = BriefBridge()
                bridge.health[key] = 4
                code, result = self.first(bridge)
                self.assertNotEqual(code, 0, result)
                self.assertEqual(result["status"], "TIA_BRIEF_STOP_LINE", result)
                self.assertEqual(result["observation"]["stop_lines"]["before"]["stop_lines"][key], 4)
                self.assertEqual(bridge.speed, 0)
                self.assertEqual(len(self.posts(bridge)), 1)
                self.assertFalse(self.review_path.exists())
                self.assertFalse(bridge.traffic_calls)

    def test_first_positive_service_read_after_junction_capture_keeps_paused(self):
        self.acquire()
        bridge = BriefBridge()
        bridge.late_service_outage = "sewage_backup"
        code, result = self.first(bridge)
        self.assertNotEqual(code, 0, result)
        self.assertEqual(result["status"], "TIA_BRIEF_STOP_LINE", result)
        stop_lines = result["observation"]["stop_lines"]
        self.assertEqual(stop_lines["before"]["stop_lines"]["sewage_backup"], 0)
        self.assertEqual(stop_lines["after"]["stop_lines"]["sewage_backup"], 7)
        self.assertTrue(bridge.traffic_calls)
        self.assertEqual(bridge.speed, 0)
        self.assertEqual(len(self.posts(bridge)), 1)
        self.assertFalse(self.review_path.exists())

    def test_unknown_and_changed_load_or_frame_never_emit_sample(self):
        self.acquire()
        for change in ("unknown", "frame", "generation", "edits"):
            with self.subTest(change=change):
                bridge = BriefBridge()
                if change == "unknown":
                    del bridge.health["no_power"]
                else:
                    bridge.change_on_traffic = change
                code, result = self.first(bridge)
                self.assertNotEqual(code, 0, result)
                self.assertFalse(self.review_path.exists())

    def test_complete_directional_evidence_and_readback_are_required(self):
        self.acquire()
        for change in ("missing_approach", "unreadable_inbound", "omit_directional_page", "fail_read"):
            with self.subTest(change=change):
                bridge = BriefBridge()
                setattr(bridge, change, "/city/traffic" if change == "fail_read" else True)
                code, result = self.first(bridge)
                self.assertNotEqual(code, 0, result)
                self.assertFalse(self.review_path.exists())

    def test_failed_append_keeps_the_existing_report_byte_for_byte(self):
        self.acquire()
        bridge = BriefBridge(speed=0)
        code, result = self.first(bridge)
        self.assertEqual(code, 0, result)
        previous = self.review_path.read_bytes()
        work_order_lock.release(self.lock_token, lock_path=self.lock_path)
        new = {"run_id": "sample-2", "revision": IDENTITY["revision"] + 1}
        self.acquire(**new)
        bridge.frame += 262144
        bridge.fail_read = "/city/traffic"
        code, result = self.sample(bridge, "--append", self.review_path, **new)
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.review_path.read_bytes(), previous)

        bridge.fail_read = None
        real_replace = os.replace

        def fail_report_replace(source, destination, *args, **kwargs):
            if Path(destination).resolve() == self.review_path.resolve():
                raise OSError("synthetic final report replacement failure")
            return real_replace(source, destination, *args, **kwargs)

        with patch.object(os, "replace", side_effect=fail_report_replace):
            code, result = self.sample(bridge, "--append", self.review_path, **new)
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.review_path.read_bytes(), previous)

    def test_next_day_and_unchanged_network_control_signoff(self):
        self.acquire()
        bridge = BriefBridge(speed=0)
        code, first_result = self.first(bridge)
        self.assertEqual((code, first_result["status"]), (0, "NEEDS_SECOND_SAMPLE"), first_result)
        first_bytes = self.review_path.read_bytes()
        initial_frame = bridge.frame
        self.assertEqual(first_result["next_sample_from_frame"], initial_frame + 262144)
        work_order_lock.release(self.lock_token, lock_path=self.lock_path)
        new = {"run_id": "sample-2", "revision": IDENTITY["revision"] + 1}
        self.acquire(**new)
        for difference, changed, signable in ((262143, False, False), (262144, True, False), (262144, False, True)):
            with self.subTest(difference=difference, changed=changed):
                self.review_path.write_bytes(first_bytes)
                bridge = BriefBridge(speed=0)
                bridge.frame = initial_frame + difference
                if changed:
                    bridge.graph["roads"][ROADS.index((5, 6, 120))]["prefab"] = "Large Road"
                _, result = self.sample(bridge, "--append", self.review_path, **new)
                sheet_code, sheet = self.sheet()
                self.assertEqual(sheet_code == 0, signable, (result, sheet))
                self.assertEqual("observations" in sheet, signable)
                self.assertEqual("junction_review" in sheet, signable)
                if signable:
                    self.assertTrue(sheet["observations"])
                    self.assertTrue(all(row["confirmed"] is False for row in sheet["observations"]))
                elif changed:
                    self.assertEqual(result["status"], "TIA_JUNCTION_NETWORK_CHANGED", result)
                    self.assertEqual(self.review_path.read_bytes(), first_bytes)
                else:
                    self.assertEqual(result["status"], "TIA_BRIEF_SECOND_SAMPLE_TOO_EARLY", result)
                    self.assertEqual(self.review_path.read_bytes(), first_bytes)

    def test_unregistered_manual_site_cannot_use_formal_brief_entry(self):
        self.acquire()
        bridge = BriefBridge()
        code, result = self.sample(bridge, "--site", "0,0,20")
        self.assertNotEqual(code, 0, result)
        self.assertEqual(result["status"], "SITE_UNREGISTERED", result)
        self.assertEqual(bridge.events, [])
        self.assertFalse(self.review_path.exists())

    def test_formal_and_preflight_output_never_overwrite_the_other_category(self):
        self.acquire()
        preflight_path = self.folder / "preflight.json"
        preflight_args = ("--preflight", "--site", "0,0,20")
        code, result = self.first(BriefBridge(speed=0))
        self.assertEqual(code, 0, result)
        code, result = self.sample(BriefBridge(speed=0), *preflight_args, out=preflight_path)
        self.assertEqual(code, 0, result)

        original_formal = self.review_path.read_bytes()
        original_preflight = preflight_path.read_bytes()
        for category, args, out in (
            ("preflight over formal", preflight_args, self.review_path),
            ("formal over preflight", ("--plan", self.plan_path, "--phase", 1), preflight_path),
        ):
            with self.subTest(category=category):
                bridge = BriefBridge()
                code, result = self.sample(bridge, *args, out=out)
                self.assertNotEqual(code, 0, result)
                self.assertEqual(result["status"], "REVIEW_OUTPUT_CONFLICT", result)
                self.assertEqual(bridge.events, [])
                self.assertEqual(self.review_path.read_bytes(), original_formal)
                self.assertEqual(preflight_path.read_bytes(), original_preflight)

    def test_next_day_preflight_appends_in_place_and_stays_preflight(self):
        self.acquire()
        bridge = BriefBridge(speed=0)
        code, result = self.sample(bridge, "--preflight", "--site", "0,0,20")
        self.assertEqual((code, result["status"]), (0, "PREFLIGHT_NEEDS_SECOND_SAMPLE"), result)
        first = json.loads(self.review_path.read_bytes())

        work_order_lock.release(self.lock_token, lock_path=self.lock_path)
        new = {"run_id": "sample-2", "revision": IDENTITY["revision"] + 1}
        self.acquire(**new)
        bridge.frame += 262144
        code, result = self.sample(bridge, "--preflight", "--append", self.review_path, **new)
        self.assertEqual((code, result["status"]), (0, "PREFLIGHT"), result)
        second = json.loads(self.review_path.read_bytes())
        self.assertEqual(second["kind"], jr.PREFLIGHT_KIND)
        self.assertEqual(second["samples"][0], first["samples"][0])
        self.assertEqual(second["samples"][1]["frame_index"] - first["samples"][0]["frame_index"], 262144)
        self.assertEqual(second["site"], first["site"])
        self.assertNotIn("junction_review", self.sheet()[1])

    def test_output_changed_while_sampling_is_preserved(self):
        self.acquire()
        code, result = self.first(BriefBridge(speed=0))
        self.assertEqual(code, 0, result)
        original = self.review_path.read_bytes()
        concurrent = original + b"\n"
        bridge = BriefBridge(speed=0)
        bridge.on_traffic = lambda: self.review_path.write_bytes(concurrent)
        code, result = self.first(bridge)
        self.assertNotEqual(code, 0, result)
        self.assertEqual(result["status"], "REVIEW_OUTPUT_CONFLICT", result)
        self.assertTrue(bridge.traffic_calls)
        self.assertEqual(self.review_path.read_bytes(), concurrent)

    def test_formal_cargo_port_uses_the_registered_footprint(self):
        self.plan["prefabs"]["CargoHarbor01"] = {"building": {"lotMeters": {"width": 64, "depth": 48}}}
        self.plan["facilities"].append({
            "id": "PORT", "phase": 1, "service": "harbor", "prefab": "CargoHarbor01",
            "place": "shoreline", "x": 0, "z": 20, "rotation": 90,
        })
        self.write_plan()
        self.acquire()
        bridge = BriefBridge()
        code, result = self.sample(bridge, "--facility", "PORT", "--site", "0,0,20")
        self.assertNotEqual(code, 0, result)
        self.assertEqual(result["status"], "SITE_UNREGISTERED", result)
        self.assertEqual(bridge.events, [])
        self.assertFalse(self.review_path.exists())

        code, result = self.sample(bridge, "--facility", "PORT")
        self.assertEqual((code, result["status"]), (0, "NEEDS_SECOND_SAMPLE"), result)
        evidence = json.loads(self.review_path.read_bytes())
        self.assertEqual(evidence["kind"], jr.KIND)
        self.assertEqual(evidence["brief_scope"]["facilities"], ["PORT"])
        expected = [[-24, -12], [24, -12], [24, 52], [-24, 52]]
        self.assertEqual([[round(n) for n in point] for point in evidence["site"]["polygons"][0]], expected)

    def test_preflight_cannot_become_formal_signoff_even_for_clear_approaches(self):
        self.acquire()
        bridge = BriefBridge(speed=0)
        for row in bridge.graph["roads"]:
            row["volume"] = 0
        bridge.queue = 0
        next(row for row in bridge.graph["junctions"] if row["node"]["index"] == 9)["outsideConnection"] = True
        code, result = self.sample(bridge, "--site", "0,0,20", "--preflight")
        self.assertEqual(code, 0, result)
        self.assertTrue(self.review_path.is_file(), result)
        raw = self.review_path.read_bytes()
        report = json.loads(raw)
        self.assertNotEqual(report["kind"], jr.KIND)
        self.assertEqual(jr.summarize(report)["status"], "READY_FOR_SIGNOFF")
        sheet_code, sheet = self.sheet()
        self.assertNotEqual(sheet_code, 0, sheet)
        self.assertNotIn("observations", sheet)
        self.assertNotIn("junction_review", sheet)

        # Direct reference with a correct digest must fail too, even bypassing the sheet CLI.
        scope = report["required_intersection_ids"]
        proposal = self.folder / "proposal.json"
        proposal.write_text(json.dumps({
            **IDENTITY, "synthetic": False, "proposal_id": PROPOSAL, "proposal_types": ["hub"],
            "affected_intersection_ids": scope,
            "observations": [{"intersection_id": name, "source": "game_traffic_view"} for name in scope],
            "junction_review": {"path": str(self.review_path), "sha256": hashlib.sha256(raw).hexdigest()},
        }), encoding="utf-8")
        code, result = self.run_tool(
            audit_city_systems, "--tia-only", "--input", proposal, "--synthetic", "false", "--proposal-id", PROPOSAL,
            *(arg for name, value in IDENTITY.items() for arg in ("--" + name.replace("_", "-"), value)),
        )
        self.assertNotEqual(code, 0, result)
        self.assertIn("TIA_JUNCTION_REVIEW_INVALID", {item["code"] for item in result["violations"]})
