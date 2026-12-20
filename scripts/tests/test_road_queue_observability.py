"""Regression tests for spillback evidence and bridge isolation."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import audit_road_hierarchy
import source_contract as sc


def arterial(length=30):
    return {
        "nodes": [{"id": "a", "x": 0, "z": 0}, {"id": "b", "x": length, "z": 0}],
        "edges": [{"id": "e1", "from": "a", "to": "b", "class": "arterial", "length_m": length}],
    }


def spillback(data):
    result = audit_road_hierarchy.audit(data)
    return next(issue for issue in result["issues"] if issue["code"] == "SHORT_LINK_SPILLBACK_RISK")


class RoadQueueObservabilityTests(unittest.TestCase):
    def test_geometry_only_risk_keeps_critical_and_reports_missing_queue(self):
        issue = spillback(arterial())
        self.assertEqual(issue["severity"], "critical")
        self.assert_missing_queue(issue["entities"])
        self.assertIsNone(issue["entities"]["v_c"])
        self.assertIsNone(issue["entities"]["estimated_queue_m"])

    def test_legacy_measurement_aliases_preserve_zero_and_positive_queue(self):
        for length, queue in ((30, "0"), (100, "120")):
            with self.subTest(queue=queue):
                data = arterial(length)
                data["traffic"] = {"links": [{"edge_id": "e1", "queue": queue, "saturation": "0.9"}]}
                issue = spillback(data)
                self.assertEqual(issue["severity"], "critical")
                entities = issue["entities"]
                self.assertEqual(entities["queue_status"], "OBSERVED")
                self.assertEqual(entities["queue_m"], float(queue))
                self.assertIsNone(entities["estimated_queue_m"])
                self.assertEqual(entities["v_c"], 0.9)
                self.assertNotIn("manual_check_hint", entities)

    def test_vc_estimate_is_separate_even_when_zero_or_over_link_length(self):
        for vc, estimate in ((0.5, 0.0), (0.95, 125.0)):
            with self.subTest(vc=vc):
                data = arterial(50)
                data["traffic"] = {"edges": [{"id": "e1", "vc": vc}]}
                issue = spillback(data)
                self.assertEqual(issue["severity"], "high")
                entities = issue["entities"]
                self.assert_missing_queue(entities)
                self.assertEqual(entities["estimated_queue_m"], estimate)
                self.assertEqual(entities["v_c"], vc)

    def test_native_traffic_proxies_do_not_supply_queue_or_vc(self):
        data = {
            "schema_version": 2,
            "road_graph": {"roads": [{
                "road": {"index": 1, "version": 1}, "prefab": "Large Road", "startNode": 10, "endNode": 11,
                "start": {"x": 0, "y": 0, "z": 0}, "end": {"x": 30, "y": 0, "z": 0},
                "length": 30, "flowPercent": 0, "volume": 500,
            }]},
        }
        entities = spillback(data)["entities"]
        self.assertEqual(entities["edge_id"], "road:1:1")
        self.assert_missing_queue(entities)
        self.assertIsNone(entities["estimated_queue_m"])
        self.assertIsNone(entities["v_c"])

    def test_malformed_optional_measurements_leave_geometry_risk_intact(self):
        for invalid in (True, False, -1, "bad", "nan", "inf", [], 10**400):
            with self.subTest(invalid=invalid):
                data = arterial()
                data["traffic"] = [{"id": "e1", "queue_m": invalid, "v_c": invalid}]
                issue = spillback(data)
                self.assertEqual(issue["severity"], "critical")
                self.assert_missing_queue(issue["entities"])
                self.assertIsNone(issue["entities"]["estimated_queue_m"])
                self.assertIsNone(issue["entities"]["v_c"])

    def assert_missing_queue(self, entities):
        self.assertIsNone(entities["queue_m"])
        self.assertEqual(entities["queue_status"], sc.UNOBSERVABLE)
        hint = sc.observability_for(["traffic_v_c_queue_lanes_speed"])[0]["manual_check_hint"]
        self.assertEqual(entities["manual_check_hint"], hint)


class RoadBridgeIsolationTests(unittest.TestCase):
    def setUp(self):
        points = {"G": (0, 0), "A": (100, 0), "B": (200, 0), "C": (270, 50), "D": (270, -50)}
        self.data = {
            "nodes": [{"id": node, "x": x, "z": z} for node, (x, z) in points.items()],
            "edges": [{"id": u + v, "from": u, "to": v, "class": "arterial", "length_m": 100}
                      for u, v in [("G", "A"), ("A", "B"), ("B", "C"), ("C", "D"), ("D", "B")]],
            "zones": [{"id": "residential", "x": 270, "z": 50}],
            "external_connections": ["G"],
        }

    def test_bridge_can_isolate_the_larger_side_from_the_known_gateway(self):
        for u, v in (("A", "B"), ("B", "A")):
            with self.subTest(edge_orientation=(u, v)):
                self.data["edges"][1].update({"from": u, "to": v})
                result = audit_road_hierarchy.audit(self.data)
                issue = next(item for item in result["issues"] if item["code"] == "SINGLE_POINT_OF_FAILURE_BRIDGE"
                             and item["entities"]["edge_id"] == "AB")
                self.assertEqual(issue["severity"], "critical")
                self.assertEqual(issue["entities"]["isolated_nodes"], 3)
                self.assertEqual(issue["entities"]["isolated_zones"], ["residential"])
                self.assertEqual(issue["entities"]["isolation_basis"], "KNOWN_GATEWAYS_IN_GRAPH")

    def test_second_gateway_preserves_graph_access_on_both_sides(self):
        self.data["nodes"][3]["gateway"] = True
        result = audit_road_hierarchy.audit(self.data)
        self.assertFalse(any(item["code"] == "SINGLE_POINT_OF_FAILURE_BRIDGE" for item in result["issues"]))

    def test_edge_flag_is_not_evidence_of_independent_gateways(self):
        self.data["edges"][1]["external"] = True
        result = audit_road_hierarchy.audit(self.data)
        self.assertTrue(any(item["code"] == "SINGLE_POINT_OF_FAILURE_BRIDGE"
                            and item["entities"]["edge_id"] == "AB" for item in result["issues"]))

    def test_nested_coverage_aliases_preserve_bridge_alerts_in_normalized_view(self):
        data = dict(self.data, _source_aligned=True)
        full = audit_road_hierarchy.audit(dict(data, coverage={"scope": "full", "complete": True}))
        self.assertEqual(full["summary"]["bridge_risks"], 2)
        self.assertFalse(full["health_ok"])
        for coverage in ({"coverage_scope": " FULL ", "coverage_complete": True},
                         {"scope": "full", "coverage_complete": True},
                         {"coverage_scope": "full", "complete": True}):
            with self.subTest(coverage=coverage):
                alias = audit_road_hierarchy.audit(dict(data, coverage=coverage))
                self.assertEqual(alias["issues"], full["issues"])
                self.assertEqual(alias["summary"]["bridge_risks"], 2)
                self.assertFalse(alias["health_ok"])

    def test_normalized_view_requires_consistent_full_coverage_for_gateway_alert(self):
        data = dict(self.data, _source_aligned=True)
        data["zones"][0].update({"x": 100, "z": 0})
        for coverage in ({"coverage_scope": "area", "coverage_complete": False}, {},
                         {"scope": "full", "complete": True, "coverage_scope": "area"},
                         {"scope": "full", "complete": True, "coverage_complete": False}):
            with self.subTest(coverage=coverage):
                result = audit_road_hierarchy.audit(dict(data, coverage=coverage))
                issue = next(item for item in result["issues"] if item["code"] == "SINGLE_POINT_OF_FAILURE_BRIDGE"
                             and item["entities"]["edge_id"] == "AB")
                self.assertEqual(issue["entities"]["isolation_basis"], "TOPOLOGY_ONLY")
                self.assertEqual(issue["severity"], "high")

    def test_area_or_missing_gateway_uses_local_topology_screen(self):
        for gateway, coverage in ((["G"], {"scope": "area", "complete": False}), ([], None)):
            with self.subTest(gateway=gateway, coverage=coverage):
                self.data["external_connections"] = gateway
                self.data["coverage"] = coverage
                self.data["zones"][0].update({"x": 100, "z": 0})
                result = audit_road_hierarchy.audit(self.data)
                issue = next(item for item in result["issues"] if item["code"] == "SINGLE_POINT_OF_FAILURE_BRIDGE"
                             and item["entities"]["edge_id"] == "AB")
                self.assertEqual(issue["entities"]["isolation_basis"], "TOPOLOGY_ONLY")
                self.assertEqual(issue["entities"]["isolated_nodes"], 2)
                self.assertEqual(issue["severity"], "high")
