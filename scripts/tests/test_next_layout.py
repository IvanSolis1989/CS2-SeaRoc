from __future__ import annotations

import copy
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from test_city_plan import snapshot
import city_plan
import next_layout
import next_scene
import plan_parts


class NextLayoutTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"schema_version": 1, "proposal_id": "layout-test", "save_id": "sample-plan-save",
                     "run_id": "snap-1", "synthetic": True, "revision": 1,
                     "phases": [{"no": 1}], "nodes": [], "links": [], "facilities": []}
        self.site = next_scene.demo_site("east-hill")
        self.illustrative = next_scene.generate("east-hill", "formal", self.site)
        self.site["source"] = {"kind": "provided", "label": "synthetic_placement_fixture"}
        self.scene = next_scene.generate("east-hill", "formal", self.site)
        self.school = next(row for row in self.scene["placements"] if row["kind"] == "school")
        self.tree = next(row for row in self.scene["placements"] if row["kind"] == "tree")
        self.at = [sum(axis) / len(axis) for axis in zip(*self.school["geometry"]["points_xz"])]
        self.spruce = {"name": "Spruce sample", "kind": "tree", "locked": False,
                       "existingPlacementRoute": "/build/place"}
        self.school_info = {"name": "ElementarySchool01", "building": {"lotMeters": {"width": 32, "depth": 24}},
                            "service": {"studentCapacity": 1000}}
        self.path_info = {"name": "Pavement Path", "network": {"layers": "Pathway", "width": 3, "maxSlope": 0.2}}
        self.road = {"prefab": "Highway", "from": [-3400, 0], "to": [-600, 0],
                     "controls": [[-2466, 0], [-1533, 0]], "y": [100, 100], "native": True}

    def bind(self, scene=None):
        scene = self.scene if scene is None else scene
        draft = next_layout.convert_layout(scene, self.plan)
        return {"scene_sha256": draft["scene_sha256"], "base_sha256": draft["base_sha256"], "phase": 1,
                "buildings": {self.school["id"]: {"prefab": "ElementarySchool01", "service": "education",
                                                 "at": self.at, "rotation": 135}},
                "trees": {self.tree["id"]: self.spruce["name"]},
                "tree_catalog": {"category": "tree", "totalMatches": 1, "returned": 1, "prefabs": [self.spruce]},
                "walk_prefab": "Pavement Path", "prefabs": {info["name"]: info for info in (self.school_info, self.path_info)},
                "roadside_upgrades": [{"id": "frontage", "side": "left", "upgrades": ["trees", "lighting"],
                                       "segments": [self.road]}]}

    def test_actual_scene_uses_standard_parts_and_compiles_native_routes(self):
        original = copy.deepcopy(self.plan)
        with tempfile.TemporaryDirectory() as temp:
            plan_path = Path(temp) / "layout-test.json"
            draft = next_layout.convert_layout(self.scene, self.plan, self.bind())
            parts = draft["parts"]
            for owner, part in parts.items():
                path = Path(temp) / f"{owner}.json"
                path.write_text(json.dumps(part), encoding="utf-8")
                self.assertEqual(plan_parts.load_part(path), part)
            terrain = snapshot()
            merged, changes, _, refusals = plan_parts.assemble(self.plan, parts, plan_path, terrain)
            checked = plan_parts.check(self.plan, Path(temp) / f"{plan_parts.PUBLIC}.json", plan_path, terrain, [1])
            self.assertTrue(checked["ok"])
        self.assertEqual(refusals, [])
        self.assertEqual({owner for owner, _ in changes.values()}, {plan_parts.PUBLIC, plan_parts.PARKING, plan_parts.ROAD})
        self.assertEqual(city_plan._format_errors(merged), [])
        self.assertEqual(self.plan, original)
        facility = merged["facilities"][0]
        built = city_plan._site(merged, facility, {})
        self.assertEqual((built.at, built.rotation), (tuple(self.at), 135))
        steps = city_plan.phase_steps(merged, 1)
        self.assertEqual([step["route"] for step in steps if step.get("source") == facility["id"]], ["/build/place"])
        upgrades = [step for step in steps if step.get("source") == merged["upgrades"][0]["id"]]
        self.assertEqual(upgrades[0]["route"], "/build/upgrade")
        self.assertEqual(upgrades[0]["params"], {"upgrades": "trees,lighting", "side": "left"})
        self.assertEqual(upgrades[0]["expect"]["path"], [self.road["from"], *self.road["controls"], self.road["to"]])
        self.assertEqual(draft["tree_candidates"][0]["bridge_capability"], "/build/place")
        self.assertNotIn(self.spruce["name"], merged["prefabs"])
        self.assertEqual(draft["tree_candidates"][0]["status"], "NO_TREE_PLAN_READBACK")
        self.assertGreater(draft["unplaced_by_kind"]["tree"], 0)
        self.assertTrue(draft["asset_variations"])
        self.assertTrue(all(row["native_width_m"] == 3 for row in draft["asset_variations"]))
        self.assertIn("paving", draft["unplaced_by_kind"])
        self.assertIsNone(draft["authorization"])

    def test_illustrative_and_unbound_data_produces_no_parts(self):
        for scene, bindings in ((self.illustrative, self.bind(self.illustrative)), (self.scene, None)):
            with self.subTest(scene=scene["geometry_basis"]):
                draft = next_layout.convert_layout(scene, self.plan, bindings)
                self.assertEqual(draft["parts"], {})
                self.assertEqual(draft["tree_candidates"], [])
                expected = len(scene["placements"]) + int(bindings is not None)
                self.assertEqual(len(draft["unplaced"]), expected)
        demo = next_layout.convert_layout(self.illustrative, self.plan)
        self.assertEqual({row["reason"] for row in demo["unplaced"]}, {"ILLUSTRATIVE_GEOMETRY"})

    def test_missing_and_mismatched_assets_are_listed(self):
        binding = self.bind()
        binding["tree_catalog"]["prefabs"] = [{**self.spruce, "locked": True}]
        binding["prefabs"]["ElementarySchool01"] = {"name": "AnyOtherPrefab", "building": self.school_info["building"]}
        binding["prefabs"]["Pavement Path"] = {**self.path_info, "network": {"layers": "Road", "width": 3, "maxSlope": 0.2}}
        binding["roadside_upgrades"][0]["upgrades"].append("bikeLane")
        result = next_layout.convert_layout(self.scene, self.plan, binding)
        self.assertEqual(result["parts"], {})
        self.assertEqual(result["tree_candidates"], [])
        reasons = {row["reason"] for row in result["unplaced"]}
        self.assertTrue({"TREE_PREFAB_UNBOUND_OR_UNVERIFIED", "BUILDING_PREFAB_OR_LOT_UNVERIFIED",
                         "WALK_PREFAB_UNBOUND_OR_UNVERIFIED", "UPGRADE_WITHOUT_LEGACY_DESIGN_CHANNEL"} <= reasons)

    def test_tree_catalog_checks_actual_legacy_or_next_shape_and_rejects_partial_result(self):
        binding = self.bind()
        binding["tree_catalog"] = {"kind": "tree", "status": "CATALOG", "matches": 1,
                                   "truncated": False, "rows": [self.spruce]}
        self.assertEqual(len(next_layout.convert_layout(self.scene, self.plan, binding)["tree_candidates"]), 1)
        binding["tree_catalog"].update(matches=2, truncated=True)
        self.assertEqual(next_layout.convert_layout(self.scene, self.plan, binding)["tree_candidates"], [])
        binding = self.bind()
        binding["tree_catalog"]["totalMatches"] = 2
        self.assertEqual(next_layout.convert_layout(self.scene, self.plan, binding)["tree_candidates"], [])

    def test_stale_bindings_bad_geometry_and_plan_collisions(self):
        bindings = self.bind()
        stale = copy.deepcopy(self.scene)
        stale["variant"] = "natural"
        with self.assertRaisesRegex(ValueError, "指纹"):
            next_layout.convert_layout(stale, self.plan, bindings)
        stale = {**bindings, "base_sha256": "bad"}
        with self.assertRaisesRegex(ValueError, "指纹"):
            next_layout.convert_layout(self.scene, self.plan, stale)
        bindings["buildings"][self.school["id"]]["at"] = [-6000, -6000]
        draft = next_layout.convert_layout(self.scene, self.plan, bindings)
        self.assertIn("BUILDING_ANCHOR_OUTSIDE_DESIGN", {row["reason"] for row in draft["unplaced"]})
        item_id = draft["parts"][plan_parts.ROAD]["set"]["upgrades"][0]["id"]
        self.plan["facilities"].append({"id": item_id})
        with self.assertRaisesRegex(ValueError, "覆盖原方案"):
            next_layout.convert_layout(self.scene, self.plan, self.bind())

    def test_cli_writes_new_detached_folder_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scene, plan, bindings, out = [root / name for name in ("scene.json", "base.json", "bindings.json", "draft")]
            for path, data in ((scene, self.scene), (plan, self.plan), (bindings, self.bind())):
                path.write_text(json.dumps(data), encoding="utf-8")
            args = ["--scene", str(scene), "--plan", str(plan), "--bindings", str(bindings), "--out-dir", str(out)]
            with redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(next_layout.main(args), 0)
            draft = json.loads(printed.getvalue())
            self.assertEqual(json.loads((out / "layout-review.json").read_text(encoding="utf-8")), draft)
            for owner, fragment in draft["parts"].items():
                self.assertEqual(plan_parts.load_part(out / f"{owner}.json"), fragment)
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                next_layout.main(args)
            self.assertEqual(error.exception.code, 1)
            formal = root / "layout-test.parts"
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                next_layout.main([*args[:-1], str(formal)])
            self.assertFalse(formal.exists())
            self.assertEqual(json.loads((out / "layout-review.json").read_text(encoding="utf-8")), draft)
