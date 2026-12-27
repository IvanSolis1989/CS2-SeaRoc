"""短暂停只交还确由本轮中断的运行，危险与未知的结果保持原状。"""
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import city_facts
import plan_executor as pe
import plan_preview as pp
import sim_hold
from test_plan_preview import PreviewCase


class NativeScene:
    def __init__(self, *, speed=4, advance_on_pause=False):
        self.speed, self.frame, self.advance_on_pause = speed, 12000, advance_on_pause
        self.session = {"sessionGuid": "scene-A", "loadGeneration": 2, "editsSinceCheckpoint": 3}
        self.tools = {"tools": [{"stage": "Idle"}], "hubPreviewCleanupPending": False,
                      "hubPreviewCleanupNeedsReload": False, "residue": {"temp": 0, "errorMarkers": 0, "definitions": 0}}
        self.vehicles = {"area": None, "deadlocks": {"count": 0, "items": []}}
        self.facts = {"schemaVersion": city_facts.SCHEMA_VERSION, "bridgeVersion": "0.9.0-searoc.12", "gameVersion": "1",
                      "cityName": "新港", "frameIndex": self.frame, "simulationPaused": True, "stalenessWarning": None,
                      "sections": {"water": {"ok": True, "data": {"buildingsWithoutWater": 0, "buildingsWithSewageBackup": 0}},
                                   "electricity": {"ok": True, "data": {"buildingsWithoutPower": 0}}}}
        self.posts, self.reads = [], []
        self.forced = None
        self.preview = (200, {"verdict": "pass", "unchanged": {"status": "PASS"}})

    def read(self, path, **params):
        self.reads.append(path)
        if path == "/state":
            return {"cityLoaded": True, "isLoading": False, "cityName": "新港", "session": dict(self.session),
                    "simulation": {"paused": self.speed == 0, "frameIndex": self.frame, "selectedSpeed": self.speed,
                                   "effectiveSpeed": self.speed, "forcedPause": self.forced}}
        return deepcopy({"/build/tools/status": self.tools, "/city/facts": self.facts, "/city/vehicles": self.vehicles,
                         "/city/overview": {"population": 1000},
                         "/ping": {"version": "0.9.0-searoc.12", "capabilities": ["hubJointPreview"]}}[path])

    def call(self, method, path, params, **kwargs):
        if method == "GET":
            return 200, self.read(path, **params)
        self.posts.append((path, params))
        if path == "/sim/control":
            if params.get("paused") and self.advance_on_pause:
                self.frame += 1
                self.facts["frameIndex"] = self.frame
            self.speed = params.get("speed", 0)
            return 200, {"paused": self.speed == 0, "selectedSpeed": self.speed}
        if path == pp.NETWORK:
            return self.preview
        raise AssertionError(f"不应调用 {path}")


class PauseHandoffTests(unittest.TestCase):
    def setup_scene(self, **kwargs):
        scene = NativeScene(**kwargs)
        hold = sim_hold.Hold(scene.call)
        with patch.object(sim_hold, "SETTLE_S", 0):
            hold.pause()
        order = {"city_name": "新港", "steps": []}
        job = SimpleNamespace(order=order, bridge=scene, plan={}, skip=set(), sent=0, red=False, clock=scene.frame)
        return scene, hold, job

    def test_no_operation_partial_restores_only_the_previous_speed(self):
        scene, hold, job = self.setup_scene()
        handoff = pe._close_run(hold, job, "PHASE_PARTIAL")
        self.assertEqual(handoff, {"released": True, "paused": False, "speed": 4})
        self.assertEqual(scene.posts, [("/sim/control", {"paused": True}), ("/sim/control", {"speed": 4})])

    def test_partial_without_ownership_clearance_or_current_stop_lines_stays_paused(self):
        for mismatch in ("timer_may_have_expired", "player_paused", "new_load", "changed_edits", "not_idle", "residue",
                         "missing_cleanup_flag", "stale_facts", "scoped_vehicles", "missing_deadlock_list", "already_sent", "red_order"):
            with self.subTest(mismatch=mismatch):
                scene, hold, job = self.setup_scene(speed=0 if mismatch == "player_paused" else 4,
                                                    advance_on_pause=mismatch == "timer_may_have_expired")
                if mismatch == "new_load":
                    scene.session["loadGeneration"] += 1
                elif mismatch == "changed_edits":
                    scene.session["editsSinceCheckpoint"] += 1
                elif mismatch == "not_idle":
                    scene.tools["tools"][0]["stage"] = "Apply"
                elif mismatch == "residue":
                    scene.tools["residue"]["temp"] = 1
                elif mismatch == "missing_cleanup_flag":
                    del scene.tools["hubPreviewCleanupPending"]
                elif mismatch == "stale_facts":
                    scene.facts["stalenessWarning"] = "stale"
                elif mismatch == "scoped_vehicles":
                    scene.vehicles["area"] = {"radius": 1}
                elif mismatch == "missing_deadlock_list":
                    del scene.vehicles["deadlocks"]["items"]
                elif mismatch == "already_sent":
                    job.sent = 1
                elif mismatch == "red_order":
                    job.red = True
                handoff = pe._close_run(hold, job, "PHASE_PARTIAL")
                self.assertFalse(handoff["released"], handoff)
                if mismatch == "timer_may_have_expired":
                    self.assertIn("PAUSE_OWNERSHIP_UNVERIFIED", handoff.get("error", ""))
                self.assertEqual(scene.speed, 0)
                self.assertFalse(any("speed" in args for _, args in scene.posts))

    def test_deadlock_is_reported_without_reading_later_lines_or_resuming(self):
        scene, hold, job = self.setup_scene()
        scene.vehicles["deadlocks"] = {"count": 1, "items": [{"vehiclesInLoop": 2}]}
        handoff = pe._close_run(hold, job, "PHASE_PARTIAL")
        self.assertEqual(handoff["stop_line"]["deadlocks"], 1)
        self.assertNotIn("/city/facts", scene.reads)
        self.assertEqual(scene.speed, 0)

    def test_full_completion_cannot_start_a_game_already_paused(self):
        scene, hold, job = self.setup_scene(speed=0)
        self.assertEqual(hold.origin, "already_paused")
        self.assertFalse(pe._close_run(hold, job, "PHASE_DONE")["released"])
        self.assertEqual(scene.posts, [])

    def test_brief_construction_initial_popup_stays_until_ui_is_handled(self):
        scene = NativeScene(speed=0)
        scene.forced = "popup"
        hold = sim_hold.Hold(scene.call)
        with self.assertRaises(pe.Halt) as raised:
            pe._settle_initial_popup(scene, {"city_name": "新港"}, hold, allow_popup_dismiss=False)
        self.assertEqual((raised.exception.code, hold.origin), ("POPUP_NEEDS_MAYOR", "interface_paused"))
        self.assertEqual(scene.posts, [])

    def test_empty_200_and_busy_preview_do_not_release(self):
        for response, idle, code in ((200, True, "PREVIEW_CLEANUP_UNKNOWN"), (409, False, "TOOLS_BUSY")):
            with self.subTest(code=code):
                scene, hold, job = self.setup_scene()
                scene.preview = (response, {} if response == 200 else {"error": "a grid job is running; nothing was built"})
                look = pp._Look(scene, hold, 0)
                with patch.object(look, "tools_idle", return_value=idle), self.assertRaises(pe.Halt) as raised:
                    look.dry_call(pp.NETWORK, {})
                self.assertEqual(raised.exception.code, code)
                self.assertTrue(look.cleanup_pending)
                pp._give_back(hold, {"code": code}, cleanup_pending=look.cleanup_pending, verified=True)
                self.assertEqual(scene.speed, 0)

    def test_same_frame_real_preview_validates_and_manual_resume_refuses_restore(self):
        scene, hold, job = self.setup_scene()
        look = pp._Look(scene, hold, 0)
        look.order, look.frame = job.order, job.clock
        look.dry_call(pp.NETWORK, {})
        look.check_handoff()
        scene.session["loadGeneration"] += 1
        with self.assertRaises(pe.Halt) as raised:
            look.check_handoff()
        self.assertEqual(raised.exception.code, "PAUSE_SCENE_CHANGED")
        pp._give_back(hold, {"code": "GAME_RESUMED"}, verified=True)
        self.assertFalse(any("speed" in args for _, args in scene.posts))


class PreviewHandoffResultTests(PreviewCase):
    def test_unknown_pause_ownership_preserves_completed_preview(self):
        with patch.object(pp._Look, "check_handoff", side_effect=pe.Halt("PAUSE_OWNERSHIP_UNVERIFIED", "控速前后跨帧")):
            text = self.look()
        record = self.record()
        self.assertTrue(self.finished, text)
        self.assertIsNone(record["stop"])
        self.assertEqual(record["simulation_handoff"]["code"], "PAUSE_OWNERSHIP_UNVERIFIED")
        self.assertEqual(self.city.speed, 0)
        self.assertFalse(self.lock_path.exists())


if __name__ == "__main__":
    unittest.main()
