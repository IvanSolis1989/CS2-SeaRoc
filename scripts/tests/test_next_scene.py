from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import city_plan
import next_scene
import plan_parts


class NextSceneTests(unittest.TestCase):
    def test_demo_cli_writes_nine_matching_deterministic_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.assertEqual(next_scene.main(["--demo", "--out", str(out)]), 0)
            first = {f.name: f.read_bytes() for f in out.iterdir()}
            self.assertEqual(len(first), 18)
            self.assertEqual(next_scene.main(["--demo", "--out", str(out)]), 0)
            self.assertEqual(first, {f.name: f.read_bytes() for f in out.iterdir()})
            for scene in next_scene.THEMES:
                choices = []
                for variant in next_scene.VARIANTS:
                    name = f"{scene}-{variant}"
                    board = json.loads(first[name + ".json"])
                    svg = ET.fromstring(first[name + ".svg"])
                    groups = {node.attrib.get("id") for node in svg.iter()}
                    self.assertTrue({"roads", "buildings", "walking", "planting", "entrances", "protection"} <= groups)
                    self.assertEqual(svg.get("viewBox"), "0 0 1080 720")
                    self.assertEqual(board["status"], "DESIGN_ONLY")
                    self.assertIsNone(board["authorization"])
                    self.assertEqual(board["geometry_basis"], "illustrative")
                    self.assertGreater(board["placement_summary"]["basic"], 0)
                    self.assertGreater(board["placement_summary"]["decoration"], 0)
                    self.assertEqual(len(board["placements"]), len({v["id"] for v in board["placements"]}))
                    choices.append([p["geometry"] for p in board["placements"] if p["kind"] == "tree"])
                self.assertEqual(len({str(choice) for choice in choices}), 3)

    def test_world_coordinates_follow_rotated_frontage_and_override_entrance(self):
        site = next_scene.demo_site("west-gate")

        def rotate(p):
            x, z = p
            return (100 - z, 900 + x)

        site["boundary"] = [rotate(p) for p in site["boundary"]]
        site["frontage"] = [rotate(p) for p in site["frontage"]]
        site["source"] = {"kind": "supplied", "label": "rotated test diagram"}
        site["entrances"] = {"walk-west": rotate((26, 4))}
        result = next_scene.generate("west-gate", "formal", site)
        self.assertEqual(result["geometry_basis"], "provided_geometry")
        self.assertEqual(result["entrances"]["walk-west"]["source"], "provided")
        west = next(p for p in result["placements"] if p["id"] == "walk-west")
        self.assertEqual(west["geometry"]["points_xz"][0], rotate((26, 4)))
        self.assertEqual(west["relative"]["frontage_angle_from_east_deg"], 90.0)

    def test_bent_frontage_accumulates_native_coordinate_distances(self):
        front = next_scene.Frontage([(0, 0), (30, 0), (30, 40)], "left", 100)
        self.assertEqual(front.length, 70)
        self.assertEqual(front.locate(50, 4), ((26, 20), 90))
        self.assertEqual(front.project((26, 20)), (50, 4))
        right = next_scene.Frontage([(0, 0), (30, 0), (30, 40)], "right", 100)
        self.assertEqual(right.locate(50, 4), ((34, 20), 90))
        self.assertEqual(right.project((34, 20)), (50, 4))

    def test_narrow_reserve_and_footprint_suppress_paths_and_decoration(self):
        site = next_scene.demo_site("west-gate")
        site["protection"] = [
            {"label": "既有花坛", "polygon": [[58, 36], [62, 36], [62, 51], [58, 51]]},
            {"label": "埋件保护", "polygon": [[0, 120], [210, 120], [210, 132], [0, 132]]},
        ]
        board = next_scene.generate("west-gate", "formal", site)
        skipped = {p["id"] for p in board["suppressed"]}
        self.assertIn("walk-west", skipped)
        self.assertTrue(any(i.startswith("tree-wall-") for i in skipped))
        self.assertIn("walk-east", board["planning_handoff"]["walk_candidate_ids"])
        self.assertNotIn("walk-west", board["planning_handoff"]["walk_candidate_ids"])

    def test_ground_registry_reserves_require_matching_save_identity(self):
        site = next_scene.demo_site("west-gate")
        site["source"].update({"save_id": "offline-plan", "synthetic": True})
        values = [{"name": "地面保护", "rect": [23, 17, 27, 32], "z_layer": "0m"},
                  {"name": "地下保护", "rect": [214, 17, 217, 31], "z_layer": "-20m"}]
        registry = {"save_id": "offline-plan", "synthetic": True, "reserved_corridors": values}
        unchanged = copy.deepcopy(registry)
        board = next_scene.generate("west-gate", "formal", site, registry)
        self.assertEqual(registry, unchanged)
        self.assertNotIn("walk-west", board["planning_handoff"]["walk_candidate_ids"])
        self.assertIn("walk-east", board["planning_handoff"]["walk_candidate_ids"])
        with self.assertRaisesRegex(ValueError, "同存档"):
            next_scene.generate("west-gate", "formal", site, dict(registry, save_id="different"))

    def test_planning_draft_has_connected_reusable_nodes_and_path_links(self):
        root = Path(__file__).resolve().parents[2]
        for scene in next_scene.THEMES:
            result = next_scene.generate(scene, "formal", next_scene.demo_site(scene), base_only=True)
            draft = result["planning_handoff"]["candidate_set"]
            self.assertTrue(draft["links"])
            self.assertFalse(any(p["tier"] == "decoration" for p in result["placements"]))
            self.assertTrue(all("phase" not in row for row in draft["links"]))
            self.assertTrue(all(plan_parts.owner("links", row) == "active-parking-agent" for row in draft["links"]))
            adjacency = {row["id"]: set() for row in draft["nodes"]}
            for row in draft["links"]:
                adjacency[row["from"]].add(row["to"])
                adjacency[row["to"]].add(row["from"])
            walked, stack = set(), [next(iter(adjacency))]
            while stack:
                entry = stack.pop()
                if entry not in walked:
                    walked.add(entry)
                    stack.extend(adjacency[entry] - walked)
            self.assertEqual(walked, set(adjacency), scene)
            plan = json.loads((root / "docs/examples/city-plan.sample.json").read_text(encoding="utf-8"))
            plan["nodes"] += draft["nodes"]
            plan["links"] += [dict(link, phase=1) for link in draft["links"]]
            new_ids = walked | {p["id"] for p in draft["links"]}
            self.assertEqual([e for e in city_plan._format_errors(plan) if set(e["ids"]) & new_ids], [])

    def test_concave_boundary_rejects_crossing_even_when_points_are_inside(self):
        polygon = [(0, 0), (80, 0), (80, 80), (55, 80), (55, 20), (25, 20), (25, 80), (0, 80)]
        self.assertFalse(next_scene._fits([(10, 50), (70, 50)], "line", 2, polygon, []))
        self.assertTrue(next_scene._fits([(10, 8), (70, 8)], "line", 2, polygon, []))

    def test_bad_input_and_nonmatching_existing_output_are_rejected(self):
        site = next_scene.demo_site("east-hill")
        site["inward"] = "right"
        with self.assertRaisesRegex(ValueError, "没有朝向"):
            next_scene.generate("east-hill", "formal", site)
        site["inward"] = "left"
        site["boundary"] = [(0, 0), (8, 8), (0, 8), (8, 0)]
        with self.assertRaisesRegex(ValueError, "退化|自交"):
            next_scene.generate("east-hill", "formal", site)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            path = out / "west-gate-formal.json"
            path.write_text("keep", encoding="utf-8")
            with self.assertRaises(SystemExit) as ctx:
                next_scene.main(["--demo", "--out", tmp])
            self.assertEqual(ctx.exception.code, 2)
            self.assertEqual(path.read_text(encoding="utf-8"), "keep")
            self.assertEqual(list(out.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
