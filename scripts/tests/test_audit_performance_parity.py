"""Regression coverage for exact candidate filtering and shared input views."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import audit_city_systems  # noqa: E402
import audit_road_hierarchy  # noqa: E402
import run_audit  # noqa: E402


class AuditPerformanceParityTests(unittest.TestCase):
    def test_frontage_keeps_ties_reach_and_expressway_exclusion(self) -> None:
        graph = {
            "coords": {"a": (0, 0), "b": (100, 0), "c": (0, 20), "d": (100, 20), "e": (50, 10)},
            "edges": [
                {"class": "local", "u": "a", "v": "b"},
                {"class": "local", "u": "c", "v": "d"},
                {"class": "expressway", "u": "e", "v": "e"},
                {"class": "local", "u": "a", "v": "missing"},
            ],
        }
        sites = [
            {"x": 50, "z": 10, "reach_m": 10},
            {"x": 50, "z": 10, "reach_m": 9.99},
            {"x": 100, "z": 1, "reach_m": 2},
        ]
        self.assertEqual(audit_road_hierarchy._front_edges(graph, sites), [1, None, 0])

    def test_noise_buffer_keeps_strict_edge_and_bent_centerline(self) -> None:
        data = {
            "noise_sources": [
                {"id": "curve", "kind": "highway", "x": -100, "z": 0, "x2": 100, "z2": 0,
                 "points": [[-100, 0], [-100, 100], [100, 100], [100, 0]], "buffer_m": 10},
                {"id": "site", "kind": "commercial", "x": -250, "z": -100, "buffer_m": 10},
            ],
            "receptors": [
                {"id": "curved-inside", "kind": "residential", "x": 0, "z": 109.75},
                {"id": "curved-boundary", "kind": "residential", "x": 0, "z": 110},
                {"id": "chord-only", "kind": "residential", "x": 0, "z": 0},
                {"id": "point-inside", "kind": "residential", "x": -259.75, "z": -100},
                {"id": "point-boundary", "kind": "residential", "x": -260, "z": -100},
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            result = audit_city_systems.audit(data, mode="unlimited", city_log=Path(folder) / "absent")
        self.assertEqual(
            [(issue["entities"]["source"], issue["entities"]["receptor"]) for issue in result["issues"]
             if issue["code"] == "NOISE_BUFFER_VIOLATION"],
            [("curve", "curved-inside"), ("site", "point-inside")],
        )

    def test_full_shares_view_only_with_specialties_that_normalize_first(self) -> None:
        fixture = Path(__file__).with_name("fixtures") / "source_aligned_sample.json"
        data = json.loads(fixture.read_text(encoding="utf-8"))
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(run_audit.find_buildable_zone, "find_buildable",
                         wraps=run_audit.find_buildable_zone.find_buildable) as buildable,
            patch.object(run_audit.audit_road_hierarchy, "audit", wraps=run_audit.audit_road_hierarchy.audit) as roads,
            patch.object(run_audit.audit_multimodal_transit, "audit",
                         wraps=run_audit.audit_multimodal_transit.audit) as transit,
            patch.object(run_audit.audit_city_systems, "audit", wraps=run_audit.audit_city_systems.audit) as systems,
        ):
            work = Path(folder)
            result = run_audit.run(
                data=data, suite="full", mode_arg="unlimited", save_id="audit-test", run_id="audit-test",
                revision="1", synthetic=True, out_dir=work, state_profile=work / "profile.json",
                timeseries=work / "timeseries.jsonl",
            )
        self.assertTrue(result["steps"]["schema"]["ok"])
        view = buildable.call_args.args[0]
        self.assertIs(view, roads.call_args.args[0])
        self.assertIs(view, transit.call_args.args[0])
        self.assertIs(data, systems.call_args.args[0])
        self.assertTrue(view["_source_aligned"])


if __name__ == "__main__":
    unittest.main()
