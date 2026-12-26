"""Paused TIA preflight uses native evidence and an entirely GET-only bridge path."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_junction_brief as brief


MISSING = object()


class PausedBridge(brief.BriefBridge):
    def __init__(self):
        super().__init__(speed=0)
        self.selected_speed = 0
        self.effective_speed = 0.0
        self.paused = True
        self.forced_pause = "popup"
        self.omit_session_field = None

    def state(self, query):
        result = super().state(query)
        sim = result["simulation"]
        for key, value in (("paused", self.paused), ("selectedSpeed", self.selected_speed),
                           ("effectiveSpeed", self.effective_speed), ("forcedPause", self.forced_pause)):
            if value is MISSING:
                sim.pop(key, None)
            else:
                sim[key] = value
        if self.omit_session_field:
            del result["session"][self.omit_session_field]
        return result

    def receive(self, *, method, **kwargs):
        if method != "GET":
            raise AssertionError(f"read-only entry attempted {method}")
        return super().receive(method=method, **kwargs)


class PausedPreflightTests(unittest.TestCase):
    def setUp(self):
        self.fixture = brief.JunctionBriefTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.out = self.fixture.review_path

    def read_only(self, bridge, *extra, expected_frame=None, lock_token=None, preflight=True,
                  role="snapshot-analyst", **identity):
        where = ("--site", "0,0,20") if "--append" not in extra else ()
        args = ["sample", "--paused-read-only", *where, *extra, "--out", self.out,
                "--expected-frame", bridge.frame if expected_frame is None else expected_frame,
                "--proposal-id", brief.PROPOSAL]
        if preflight:
            args.append("--preflight")
        if lock_token is not None:
            args.extend(("--lock-token", lock_token))
        args.extend(arg for name, value in (brief.IDENTITY | identity).items()
                    for arg in ("--" + name.replace("_", "-"), value))
        guard = brief.bridge_guard
        with (patch.object(guard, "_urllib_transport", bridge.receive),
              patch.object(guard, "guarded_request", wraps=guard.guarded_request) as requests,
              patch.object(brief.jr.cap, "ShortPause", side_effect=AssertionError("read-only created ShortPause"))
              as short_pause):
            try:
                return self.fixture.run_tool(brief.jr, *args)
            finally:
                short_pause.assert_not_called()
                self.assertTrue(all(call.args[0] == "GET" for call in requests.call_args_list))
                self.assertTrue(all(call.kwargs["role"] == role for call in requests.call_args_list))
                self.assertTrue(all(method == "GET" for method, _, _ in bridge.events))
                self.assertEqual(bridge.speed, 0)

    def assert_refused(self, bridge, **options):
        code, result = self.read_only(bridge, **options)
        self.assertNotEqual(code, 0, result)
        self.assertFalse(self.out.exists(), result)
        return result

    def test_popup_pause_is_readable_without_a_lock_or_popup_control(self):
        bridge = PausedBridge()
        self.assertFalse(self.fixture.lock_path.exists())
        bridge.on_traffic = lambda: setattr(bridge, "forced_pause", None)
        code, result = self.read_only(bridge)
        self.assertEqual((code, result["status"], result["basis"]),
                         (0, "PREFLIGHT_NEEDS_SECOND_SAMPLE", "approach"), result)
        report = json.loads(self.out.read_bytes())
        self.assertEqual(report["kind"], brief.jr.PREFLIGHT_KIND)
        self.assertEqual(report["samples"][0]["frame_index"], bridge.frame)
        self.assertEqual(set(bridge.checkpoints), {(bridge.frame, bridge.generation, 0.0)})
        self.assertGreaterEqual(len(bridge.checkpoints), 2)
        self.assertTrue(bridge.traffic_calls)
        sim = result["observation"]["simulation"]
        self.assertEqual(sim["forcedPause"], "popup")
        self.assertIsNone(sim["forcedPause_after"])
        self.assertEqual(sim["popup_name"], "UNKNOWN")
        self.assertIs(sim["read_only"], True)
        self.assertEqual((sim["selectedSpeed"], sim["effectiveSpeed"]), (0, 0))
        self.assertNotIn("junction_review", self.fixture.sheet()[1])

    def test_observation_lock_selects_builder_get_without_releasing_lock(self):
        self.fixture.acquire()
        bridge = PausedBridge()
        token = self.fixture.lock_token
        lock_before = self.fixture.lock_path.read_bytes()
        code, result = self.read_only(bridge, lock_token=token, role="builder-ops")
        self.assertEqual((code, result["status"]), (0, "PREFLIGHT_NEEDS_SECOND_SAMPLE"), result)
        self.assertTrue(bridge.events)
        self.assertEqual(self.fixture.lock_path.read_bytes(), lock_before)

    def test_invalid_lock_token_or_identity_cannot_read_or_control(self):
        self.fixture.acquire()
        for changes in ({"lock_token": uuid4().hex}, {"run_id": "other-run"}, {"save_id": "other-save"},
                        {"wo_id": "other-work-order"}, {"revision": brief.IDENTITY["revision"] + 1}):
            with self.subTest(keys=list(changes)):
                options = {"lock_token": self.fixture.lock_token, **changes}
                bridge = PausedBridge()
                result = self.assert_refused(bridge, role="builder-ops", **options)
                self.assertIn(result["status"], {"LOCK_MISMATCH", "BRIDGE_LOCK_TOKEN_MISMATCH"}, result)
                self.assertEqual(bridge.events, [])

    def test_unlocked_observation_still_requires_matching_city_identity(self):
        bridge = PausedBridge()
        bridge.session_guid = str(uuid4())
        result = self.assert_refused(bridge)
        self.assertEqual(result["status"], "TIA_BRIEF_SCENE_CHANGED", result)
        self.assertFalse(bridge.traffic_calls)

    def test_exact_frame_and_native_zero_speeds_are_required(self):
        for field, value in (
            ("paused", False), ("selected_speed", MISSING), ("selected_speed", 0.25),
            ("selected_speed", False), ("effective_speed", MISSING), ("effective_speed", 0.25),
            ("effective_speed", False), ("effective_speed", "0"), ("effective_speed", float("nan")),
        ):
            with self.subTest(field=field, value=value):
                bridge = PausedBridge()
                setattr(bridge, field, value)
                self.assert_refused(bridge)
                self.assertFalse(bridge.traffic_calls)

        bridge = PausedBridge()
        self.assert_refused(bridge, expected_frame=bridge.frame - 1)
        self.assertFalse(bridge.traffic_calls)

    def test_no_evidence_if_the_load_frame_or_edit_count_changes(self):
        for field in ("frame", "generation", "edits", "session_guid", "effective_speed"):
            with self.subTest(field=field):
                bridge = PausedBridge()
                if field == "session_guid":
                    bridge.on_traffic = lambda: setattr(bridge, "session_guid", str(uuid4()))
                else:
                    bridge.change_on_traffic = field
                self.assert_refused(bridge)
                self.assertTrue(bridge.traffic_calls)
        for key in ("sessionGuid", "loadGeneration", "editsSinceCheckpoint"):
            with self.subTest(missing=key):
                bridge = PausedBridge()
                bridge.omit_session_field = key
                self.assert_refused(bridge)
                self.assertFalse(bridge.traffic_calls)

    def test_native_deadlock_and_each_water_power_and_sewage_stop(self):
        for key in ("deadlocks", *brief.FACT_FIELDS):
            with self.subTest(key=key):
                bridge = PausedBridge()
                if key == "deadlocks":
                    bridge.deadlock_on_read = 1
                else:
                    bridge.health[key] = 4
                result = self.assert_refused(bridge)
                self.assertEqual(result["status"], "TIA_BRIEF_STOP_LINE", result)
                self.assertFalse(bridge.traffic_calls)

        bridge = PausedBridge()
        bridge.late_service_outage = "sewage_backup"
        result = self.assert_refused(bridge)
        self.assertEqual(result["status"], "TIA_BRIEF_STOP_LINE", result)
        self.assertTrue(bridge.traffic_calls)

    def test_unknown_stop_lines_or_incomplete_approaches_are_not_success(self):
        for omission in ("no_power", "missing_approach", "unreadable_inbound", "omit_directional_page", "fail_read"):
            with self.subTest(omission=omission):
                bridge = PausedBridge()
                if omission == "no_power":
                    del bridge.health["no_power"]
                else:
                    setattr(bridge, omission, "/city/traffic" if omission == "fail_read" else True)
                self.assert_refused(bridge)

    def test_existing_formal_output_is_preserved(self):
        self.fixture.acquire()
        offline = brief.BriefBridge(speed=0)
        code, result = self.fixture.first(offline)
        self.assertEqual(code, 0, result)
        self.assertEqual(self.fixture.posts(offline), [])
        before = self.out.read_bytes()

        bridge = PausedBridge()
        code, result = self.read_only(bridge)
        self.assertNotEqual(code, 0, result)
        self.assertEqual(result["status"], "REVIEW_OUTPUT_CONFLICT", result)
        self.assertEqual(bridge.events, [])
        self.assertEqual(self.out.read_bytes(), before)

    def test_preflight_cannot_be_used_as_first_formal_sample(self):
        bridge = PausedBridge()
        code, result = self.read_only(bridge)
        self.assertEqual(code, 0, result)
        before = self.out.read_bytes()
        new = {"run_id": "later", "revision": brief.IDENTITY["revision"] + 1}
        self.fixture.acquire(**new)

        bridge = PausedBridge()
        bridge.frame += 262144
        code, result = self.fixture.sample(bridge, "--append", self.out, **new)
        self.assertNotEqual(code, 0, result)
        self.assertEqual(result["status"], "SAMPLE_SCOPE_MISMATCH", result)
        self.assertEqual(bridge.events, [])
        self.assertEqual(self.out.read_bytes(), before)

    def test_read_only_mode_requires_explicit_preflight(self):
        bridge = PausedBridge()
        with self.assertRaises(SystemExit) as error, contextlib.redirect_stderr(io.StringIO()):
            self.read_only(bridge, preflight=False)
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(bridge.events, [])
        self.assertFalse(self.out.exists())
