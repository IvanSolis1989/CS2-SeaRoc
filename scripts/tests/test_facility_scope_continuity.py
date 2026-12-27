"""Exercise the shared parking/park proof against an idle same-frame fake native bridge."""
from __future__ import annotations

import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_pilot_evidence as fixture

import city_facts
import city_plan
import order_scope as scope
import pilot_continuity as pc


class FacilityScopeContinuityTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.PilotEvidenceTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.snapshot = self.case.snapshot
        self.snapshot["state"]["simulation"].update(selectedSpeed=0, effectiveSpeed=0)
        self.scene = self.case.artifact["junction_review"]["samples"][0]["scene"]
        self.live_queries = []
        self.tool_stage, self.tool_residue = "Idle", 0

    def native_facts(self):
        observation = self.case.artifact["junction_review"]["samples"][0]["observation"]
        services = observation["stop_lines"]["before"]["facts"]["sections"]
        self.snapshot[city_facts.BLOCK]["sections"].update(services)
        self.snapshot[city_facts.BLOCK]["bridgeVersion"] = pc.BRIDGE_VERSION

    def read(self, path, **params):
        self.live_queries.append((path, params))
        if path == "/build/tools/status":
            return {"tools": [{"stage": self.tool_stage}], "residue": {"temp": self.tool_residue, "errorMarkers": 0, "definitions": 0},
                    "hubPreviewCleanupPending": False, "hubPreviewCleanupNeedsReload": False}
        return self.case.native_read(path, **params)

    def test_real_next_turn_is_added_beyond_first_loaded_junction(self):
        self.native_facts()
        site = SimpleNamespace(cells=[(-96, 8), (-64, 8), (-64, 24), (-96, 24)], front=(-96, 16))
        with patch.object(scope, "_separate_traffic", return_value=[]) as separate:
            proof, _, retained = scope._facility_traffic({}, self.snapshot, self.scene, site, (10, 1), self.read,
                                                         {"bridge_version": pc.BRIDGE_VERSION})
        self.assertEqual(set(proof["intersections"].values()), {2, 3})
        self.assertIn(3, separate.call_args.args[2]["route_nodes"])
        self.assertIs(retained["traffic_snapshot"], self.snapshot)
        self.assertNotIn(pc.FIELD, proof)
        self.assertFalse(any("continuityNodeIndex" in params for _, params in self.live_queries))
        self.assertTrue(any(path == "/city/traffic" and params.get("x") == 100 for path, params in self.live_queries))

    def admit(self, kind, site):
        approval = self.case.path.with_name("approval.json")
        approval.write_text("{}", encoding="utf-8")
        snapshot_file = self.case.path.with_name("snapshot.json")
        snapshot_file.write_text(json.dumps(self.snapshot), encoding="utf-8")
        order = {**self.case.who, "run_id": self.snapshot["run_id"], "plan_sha256": "plan-fixture", "phase": 1, "approval": str(approval),
                 "snapshot_frame": self.scene["frame"], "snapshot_sha256": city_plan._snapshot_sha256(self.snapshot)}
        step = {"op_id": "site", "params": {"prefab": "ParkingHall02" if kind == "parking" else "CityPark03"}}
        receipt = {"kind": "order_scope_parking_utilities" if kind == "parking" else "order_scope_park_water",
                   "schema_version": 1, "binding": scope._park_binding(order, step), "scene": self.scene, "native": {}}
        # Approvals and utilities have independent suites; the real local road, stop and send-proof checks run here.
        with patch.multiple(scope, _assessment=lambda *args, **kwargs: {}, _park_scene=lambda *args: self.scene,
                            _park_site=lambda *args: (site, (10, 1)), _parking_site=lambda *args: (site, (10, 1)),
                            _park_peer_readback=lambda *args: [], _park_water=lambda *args: None,
                            parking_building=lambda *args: None, _separate_traffic=lambda *args, incident=None: []):
            summary = {"input": str(snapshot_file)}
            if kind == "parking":
                return scope.parking_evidence(summary, order, step, {}, self.read, receipt)
            return scope.prepare_park(summary, order, step, {}, (), self.read, receipt, set(), lambda _: None)

    def test_parking_and_park_seal_the_same_positive_road_continuity(self):
        record = self.case.add_native_two_road_connector()
        self.native_facts()
        site = SimpleNamespace(cells=[(-32, 8), (-8, 8), (-8, 24), (-32, 24)], front=(-20, 16))
        for kind in ("park", "parking"):
            with self.subTest(kind=kind):
                proof = self.admit(kind, site)
                self.assertEqual(proof["report"][pc.FIELD]["nodes"], [(2, 1)])
                self.assertEqual(set(proof["report"]["intersections"].values()), {3})
                scope.confirm_park_scene(proof, self.read)
                movement = record["vehicleContinuity"]["movements"][1]
                movement["allowed"] = False
                try:
                    with self.assertRaises(scope.ScopeRejected) as changed:
                        scope.confirm_park_scene(proof, self.read)
                    self.assertEqual(changed.exception.code, pc.ContinuityError.code)
                    with self.assertRaises(scope.ScopeRejected) as missing:
                        self.admit(kind, site)
                    self.assertEqual(missing.exception.code, "PILOT_ACCESS_UNVERIFIED")
                finally:
                    movement["allowed"] = True

    def test_unclosed_topology_never_requests_a_native_connection(self):
        self.case.add_native_two_road_connector()
        graph = self.snapshot["road_graph"]
        graph["roads"] = [road for road in graph["roads"] if road["road"]["index"] != 14]
        graph["roadsMatched"] -= 1
        graph["junctions"][2].update(roadsConnected=2, segmentsConnected=2)
        self.native_facts()
        site = SimpleNamespace(cells=[(-32, 8), (-8, 8), (-8, 24), (-32, 24)], front=(-20, 16))
        with self.assertRaises(scope.ScopeRejected) as error:
            scope._facility_traffic({}, self.snapshot, self.scene, site, (10, 1), self.read,
                                    {"bridge_version": pc.BRIDGE_VERSION})
        self.assertEqual(error.exception.code, "ORDER_SCOPE_ACCESS")
        self.assertEqual(self.live_queries, [])

    def test_park_requires_current_idle_and_zero_residue_before_planning_any_road_reads(self):
        self.native_facts()
        site = SimpleNamespace(cells=[(-32, 8), (-8, 8), (-8, 24), (-32, 24)], front=(-20, 16))
        for stage, residue in (("Running", 0), ("Idle", 1)):
            with self.subTest(stage=stage, residue=residue):
                self.tool_stage, self.tool_residue = stage, residue
                self.live_queries.clear()
                with self.assertRaises(scope.ScopeRejected) as error:
                    self.admit("park", site)
                self.assertEqual(error.exception.code, "ORDER_SCOPE_TOOLS")
                self.assertFalse(any(path == pc.ROAD_GRAPH for path, _ in self.live_queries))
