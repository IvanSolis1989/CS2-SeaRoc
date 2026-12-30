"""Offline tests for the TLE offset review and the normal planning handoff."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_city_plan import sample, snapshot

import city_plan
import plan_parts
import traffic_execute
import traffic_optimize
import traffic_timing as tt


ROOT = Path(tt.__file__).resolve().parent.parent
NODE = "102:3"
ITEM = "TLE-phase-2-offset"


def report(observation=None, node=NODE, steps=21):
    return tt.review_offset(tt._demo_observation() if observation is None else observation, node, steps, "test-digest")


class TrafficTimingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.plan = sample()
        self.plan["phases"] = [{"no": 1}, {"no": 2}]
        self.plan_path = self.directory / "plans" / "base.json"
        self.plan_path.parent.mkdir()

    def test_each_member_and_full_group_before_after(self):
        observation = tt._demo_observation()
        original = copy.deepcopy(observation)
        draft = report(observation)
        self.assertEqual(observation, original)
        members = draft["members"]
        self.assertEqual([row["node"] for row in members], [{"index": 101, "version": 1}, {"index": 102, "version": 3}])
        self.assertEqual([row["configuration_changed"] for row in members], [False, True])
        self.assertEqual(members[0]["before"], members[0]["proposed"])
        self.assertEqual(members[1]["before"], {"offsetSteps": 12, "offsetLocked": False})
        self.assertEqual(members[1]["proposed"], {"offsetSteps": 21, "offsetLocked": True})
        full_diff = draft["configuration_diff"]
        self.assertEqual(full_diff["before"], original["data"]["coordination"])
        self.assertEqual(full_diff["before"]["members"][0], full_diff["proposed"]["members"][0])
        self.assertEqual(draft["offset_unit"], "TLE steps")

    def test_explicit_native_offset_can_lock_the_same_value(self):
        self.assertTrue(report(steps=12)["members"][1]["configuration_changed"])

    def test_keeps_native_diagnostic_states_and_nullable_fields(self):
        observed = tt._demo_observation()
        group = observed["data"]["coordination"]
        group.update(state="Inactive", autoCycle=True)
        group["members"][1].update(fit="Unknown", phaseCount=None, localCycleSteps=None)
        difference = report(observed)["configuration_diff"]
        self.assertEqual(difference["before"], group)
        self.assertIsNone(difference["proposed"]["members"][1]["phaseCount"])
        self.assertEqual(difference["proposed"]["members"][1]["fit"], "Unknown")

    def test_native_cycle_controls_range_beyond_the_previous_599_limit(self):
        observed = tt._demo_observation()
        observed["data"]["coordination"]["cycle"] = 650.5
        self.assertEqual(report(observed, steps=649)["members"][1]["proposed"]["offsetSteps"], 649)
        with self.assertRaisesRegex(ValueError, "OFFSET_UNVERIFIED"):
            report(observed, steps=650)

    def test_leader_wrong_scene_duplicate_member_missing_value_or_range_have_no_draft(self):
        for case in ("leader", "wrong-version", "missing-scene", "missing-session", "duplicate", "missing-offset", "outside-cycle"):
            with self.subTest(case=case):
                observation, node, steps = tt._demo_observation(), NODE, 21
                members = observation["data"]["coordination"]["members"]
                if case == "leader":
                    node = observation["node"] = "101:1"
                elif case == "wrong-version":
                    node = "102:4"
                elif case == "missing-scene":
                    del observation["scene"]
                elif case == "missing-session":
                    del observation["sessionGuid"]
                elif case == "duplicate":
                    members.append(copy.deepcopy(members[-1]))
                elif case == "missing-offset":
                    del members[-1]["offsetSteps"]
                elif case == "outside-cycle":
                    steps = 60
                with self.assertRaises(ValueError):
                    report(observation, node, steps)

    def test_no_draft_for_approved_phase_or_reused_id(self):
        approval_path = self.plan_path.with_name(f"{self.plan['proposal_id']}.approval.json")
        approval_path.write_text(json.dumps({"records": [{"phases": [1]}]}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "PHASE_ALREADY_IN_USE"):
            tt.make_part(report(), self.plan, self.plan_path, 1, ITEM)
        with self.assertRaisesRegex(ValueError, "ITEM_ID_IN_USE"):
            tt.make_part(report(), self.plan, self.plan_path, 2, self.plan["nodes"][0]["id"])
        with self.assertRaisesRegex(ValueError, "PHASE_NOT_FOUND"):
            tt.make_part(report(), self.plan, self.plan_path, 3, ITEM)

    def test_full_original_and_proposed_group_survives_plan_fingerprint_and_compiler(self):
        draft = report()
        part = tt.make_part(draft, self.plan, self.plan_path, 2, ITEM)
        self.assertEqual(set(part), {"agent", "base_sha256", "set", "notes"})
        merged, _, _, _, refused = plan_parts.combine(self.plan, {part["agent"]: part}, self.plan_path)
        self.assertEqual(refused, [])
        self.assertEqual(merged["phases"], self.plan["phases"])
        self.assertFalse(city_plan.frozen_differences(self.plan, merged, [1]))
        [item] = merged["traffic_controls"]
        self.assertEqual(item["configuration_diff"], draft["configuration_diff"])
        self.assertEqual(item["configuration_source"], draft["group_observation"])
        self.assertEqual(traffic_execute.plan_step(item)["expect"]["configuration_diff"], draft["configuration_diff"])
        self.assertEqual(traffic_execute.plan_step(item)["expect"]["configuration_source"], draft["group_observation"])
        expected = city_plan.plan_sha256(merged)
        altered_source = copy.deepcopy(merged)
        altered_source["traffic_controls"][0]["configuration_source"]["loadGeneration"] += 1
        self.assertNotEqual(city_plan.plan_sha256(altered_source), expected)
        for side in ("before", "proposed"):
            altered = copy.deepcopy(merged)
            altered["traffic_controls"][0]["configuration_diff"][side]["members"][0]["offsetSteps"] = 2
            self.assertNotEqual(city_plan.plan_sha256(altered), expected)

    def test_live_dto_shaped_files_enter_normal_planning_check_and_never_overwrite(self):
        source = self.directory / "saved-signal-readback.json"
        source.write_text(json.dumps(tt._demo_observation()), encoding="utf-8")
        self.plan_path.write_text(json.dumps(self.plan), encoding="utf-8")
        snap = self.directory / "snapshot.json"
        snap.write_text(json.dumps(snapshot()), encoding="utf-8")
        part_path = self.plan_path.with_suffix(".parts") / "traffic-control-agent.json"
        part_path.parent.mkdir()
        draft_args = [
            sys.executable, "scripts/traffic_timing.py", "--observation", str(source), "--node", NODE,
            "--offset-steps", "21", "--plan", str(self.plan_path), "--phase", "2", "--id", ITEM,
            "--part-out", str(part_path),
        ]

        def run(args):
            return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False)

        created = run(draft_args)
        self.assertEqual(created.returncode, 0, created.stderr)
        created_report = json.loads(created.stdout)
        self.assertEqual(created_report["source_sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
        original_part = part_path.read_bytes()
        self.assertEqual(json.loads(original_part), created_report["part"])
        checked = run([sys.executable, "scripts/plan_parts.py", "check", "--plan", str(self.plan_path),
                       "--part", str(part_path), "--snapshot", str(snap), "--phases", "2"])
        self.assertEqual(checked.returncode, 0, checked.stderr or checked.stdout)
        self.assertTrue(json.loads(checked.stdout)["ok"])
        duplicate = run(draft_args)
        self.assertEqual(duplicate.returncode, 2)
        self.assertEqual(part_path.read_bytes(), original_part)

    def test_optimizer_model_does_not_replace_explicit_steps_or_wrap_invalid_suggestion(self):
        model = traffic_optimize.demo()
        observed = tt._demo_observation()
        observed.update(node="2:1", sessionGuid=model["identity"]["session_guid"],
                        loadGeneration=model["identity"]["load_generation"], frame=model["identity"]["frame_index"])
        coordination = observed["data"]["coordination"]
        coordination.update(cycle=75.0)
        coordination["members"][-1]["node"] = {"index": 2, "version": 1}
        plan = {**self.plan, "save_id": "demo", "synthetic": True}
        reviewed = report(observed, "2:1", 19)
        converted = tt.compare_model(model, "eastbound-demo", observed, reviewed, plan)
        self.assertEqual(converted["model_offset_s"], 22.5)
        self.assertEqual(converted["nearest_step"], 21)
        self.assertAlmostEqual(converted["nearest_step_timing_s"], 22.4000007, places=6)
        self.assertAlmostEqual(converted["nearest_step_error_s"], -0.1, places=5)
        self.assertAlmostEqual(converted["model_cycle_step_equivalent"], 75, places=4)
        self.assertEqual(tt.make_part(reviewed, plan, self.plan_path, 2, ITEM)
                         ["set"]["traffic_controls"][0]["changes"]["offsetSteps"], 19)
        model["corridors"][0]["stops"][1]["offset_s"] = 79.9
        constrained = tt.compare_model(model, "eastbound-demo", observed, reviewed, plan)
        self.assertEqual(constrained["nearest_step"], 75)
        self.assertFalse(constrained["nearest_step_in_native_range"])
        self.assertEqual(constrained["requested_offset_steps"], 19)
        model["identity"]["frame_index"] += 1
        with self.assertRaisesRegex(ValueError, "MODEL_SCOPE_MISMATCH"):
            tt.compare_model(model, "eastbound-demo", observed, reviewed, plan)

    def test_demo_contains_positive_and_refusals(self):
        demo = tt.demo()
        self.assertTrue(demo["synthetic"])
        self.assertEqual(demo["example"]["status"], "REVIEW_REQUIRED")
        self.assertEqual(set(demo["refused"]), {"unchanged", "wrong_version", "out_of_cycle", "unobservable"})


if __name__ == "__main__":
    unittest.main()
