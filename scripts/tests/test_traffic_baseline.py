"""Check the isolated test scope using the existing baseline-save transport."""
from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path
from unittest.mock import patch

import test_rollback_slots as base
from traffic_execute import ISOLATED_PROFILE


class Game(base.FakeGame):
    def __init__(self):
        super().__init__()
        self.traffic_profile = ISOLATED_PROFILE
        self.traffic_scene = "save-fixture.1"
        self.switch_before_save = False

    def get(self, path):
        result = super().get(path)
        if path == "/state" and result.get("session") is not None:
            result["session"].update(trafficRuntimeProfile=self.traffic_profile, nextTrafficScene=self.traffic_scene)
        return result

    def save(self, params):
        if self.switch_before_save:
            self.traffic_scene = "another-instance.1"
        if "expectTrafficScene" in params and (
            params["expectTrafficScene"], params["expectSession"], params["expectLoadGeneration"]
        ) != (self.traffic_scene, self.city, str(self.generation)):
            return 409, {"error": "TRAFFIC_SAVE_SCENE_MISMATCH"}
        return super().save(params)


class TrafficBaselineTests(base.RollbackCase):
    def setUp(self):
        super().setUp()
        self.game = Game()
        self.order = self.logs / "traffic-order.json"
        self.order.write_text(json.dumps({
            "save_id": base.SAVE_ID, "run_id": "run", "wo_id": "WO-12", "synthetic": False, "revision": 7,
            "steps": [{"route": "/build/traffic/lanes", "expect": {"kind": "traffic_control", "isolated_test": True}}],
            "construction_snapshot": {"traffic_runtime_profile": ISOLATED_PROFILE, "traffic_scene": self.game.traffic_scene,
                                      "scene": [self.game.city, self.game.instigator, self.game.generation,
                                                self.game.loaded_frame, self.game.world["frame"]]},
        }), encoding="utf-8")

    def test_wrong_profile_load_and_legacy_bridge_cannot_save_any_slot(self):
        for field, invalid in (("traffic_profile", None), ("traffic_scene", "another.1"), ("generation", 2), ("old_bridge", True)):
            with self.subTest(field=field):
                original = getattr(self.game, field)
                setattr(self.game, field, invalid)
                result = self.job("save", traffic_order=self.order)
                self.assertEqual(result["code"], "TRAFFIC_BASELINE_SCENE_MISMATCH", result)
                self.assertFalse(self.game.posts)
                self.assertFalse(self.game.files)
                setattr(self.game, field, original)
        self.assertEqual(self.job("save", traffic_order=self.order)["code"], "SAVED")
        self.assertEqual(len(self.saved()), 1)

    def test_wrong_work_order_and_wrong_scene_during_brief_or_archive_never_write(self):
        result = self.job("save", wo="other", traffic_order=self.order)
        self.assertEqual(result["code"], "TRAFFIC_BASELINE_ORDER_MISMATCH", result)
        self.game.traffic_profile = None
        for command, opts in (("save", {"brief": True}), ("archive", {})):
            result = self.job(command, traffic_order=self.order, **opts)
            self.assertEqual(result["code"], "TRAFFIC_BASELINE_SCENE_MISMATCH", result)
            self.assertEqual(self.game.posts, [])
        ordinary = self.job("save")
        self.assertEqual(ordinary["code"], "SAVED", ordinary)
        self.assertEqual(len(self.saved()), 1)

    def test_scene_switch_after_get_cannot_reach_actual_native_save(self):
        self.game.switch_before_save = True
        result = self.job("save", traffic_order=self.order)
        self.assertEqual(result["code"], "TRAFFIC_SAVE_SCENE_MISMATCH", result)
        self.assertFalse(self.game.files)
        self.assertIsNone(self.ledger()["pending"])
        [(route, request)] = self.game.posts
        self.assertEqual(route, "/game/save")
        self.assertEqual(request, {"name": base.S1, "expectTrafficScene": "save-fixture.1",
                                   "expectSession": "guid-A", "expectLoadGeneration": "1"})

    def test_named_single_and_batch_driver_do_not_treat_missing_marker_as_ordinary_save(self):
        root = Path(__file__).resolve().parents[2]
        with patch.object(sys, "path", sys.path[:]):
            z3 = runpy.run_path(str(root / "scripts" / "release-tools" / "z3" / "run.py"))
        scope = z3["_traffic_baseline_order"]
        for route, control in (("/build/traffic/lanes", {"kind": "turn"}),
                               ("/build/traffic/signals", {"operation": "protectedTurn"}),
                               ("/build/traffic/signals", {"operation": "exclusivePedestrian"})):
            step = {"route": route, "params": {"changes": control}, "expect": {}}
            with self.assertRaisesRegex(ValueError, "TRAFFIC_BASELINE_ORDER_MISMATCH"):
                scope(self.order, [step])
            self.assertEqual(scope(self.order, [{**step, "expect": {"isolated_test": True}}]), self.order)
        self.assertIsNone(scope(self.order, [{"route": "/build/traffic/signals",
                                              "params": {"changes": {"operation": "greenWaveMemberOffset"}}}]))

    def test_isolated_archive_retains_city_baseline_and_writes_one_checkpoint(self):
        self.assertEqual(self.job("save", traffic_order=self.order)["code"], "SAVED")
        archive = self.job("archive", traffic_order=self.order)
        self.assertTrue(archive["ok"], archive)
        self.assertEqual(len(self.saved()), 2)
        self.assertEqual(tuple(self.ledger()["slots"]), (base.S1,))
