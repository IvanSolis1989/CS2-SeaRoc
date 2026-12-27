import contextlib
from functools import partial
import io
import json
from unittest.mock import patch

import test_plan_executor as cases


pe = cases.pe


class ObserveRepairTests(cases.ExecutorCase):
    def setUp(self):
        super().setUp()
        self.start(self.small_plan())
        self.city.facts = {"water": {"buildingsWithoutWater": 0, "buildingsWithSewageBackup": 0},
                           "electricity": {"buildingsWithoutPower": 0}}
        self.city_path = self.dir / "work-orders" / "plan-a-p1.json"

    def observe_cli(self, *flags, out="watch.json", hours="1", settle=False):
        order = self.order()
        record = cases.work_order_lock.acquire(
            **{key: order[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")}, lock_path=self.lock_path)
        try:
            argv = ["observe", "--wo", str(self.city_path), "--lock-token", record["token"], "--hours", hours,
                    "--out", str(self.dir / out), *flags]
            result = io.StringIO()
            with patch.object(pe, "observe", partial(pe.observe, transport=self.city, settle=settle)):
                with contextlib.redirect_stdout(result):
                    exit_code = pe.main(argv)
            receipt = json.loads(result.getvalue())
        finally:
            cases.work_order_lock.release(record["token"], lock_path=self.lock_path)
        return exit_code, receipt, json.loads((self.dir / out).read_text(encoding="utf-8"))

    def test_each_known_fault_hands_back_without_starting_an_already_paused_city(self):
        for field, channel, set_fault in (
            ("deadlocks", "traffic_fix", lambda: setattr(self.city, "deadlocks", 1)),
            ("no_water", "gap_fill", lambda: self.city.facts["water"].update(buildingsWithoutWater=1)),
            ("sewage_backup", "gap_fill", lambda: self.city.facts["water"].update(buildingsWithSewageBackup=1)),
            ("no_power", "gap_fill", lambda: self.city.facts["electricity"].update(buildingsWithoutPower=1)),
        ):
            with self.subTest(field=field):
                before, posts = self.city.frame, len(self.city.posts)
                set_fault()
                code, result, saved = self.observe_cli("--brief", out=f"{field}.json")
                self.assertEqual((code, result["code"], result["fault_handling"]), (0, "REPAIR_INCIDENT", "REPORT_AND_HANDOFF"), result)
                self.assertEqual(result["reason"]["new"], [field])
                self.assertEqual(self.city.frame, before)
                self.assertFalse(result["simulation"]["released"])
                self.assertEqual(self.city.speed, 0)
                self.assertEqual(self.city.posts[posts:], [])
                incident = result["last_positive_incidents"][field]
                self.assertEqual((incident["count"], incident["repair_channel"], incident["affected_scope"]), (1, channel, "UNVERIFIED"))
                self.assertEqual(saved["last_positive_incidents"][field], incident)
                self.assertIn(incident["source"]["endpoint"], ("/city/facts", "/city/vehicles"))
                self.city.deadlocks = 0
                self.city.facts["water"].update(buildingsWithoutWater=0, buildingsWithSewageBackup=0)
                self.city.facts["electricity"].update(buildingsWithoutPower=0)

    def test_positive_fault_does_not_take_over_preexisting_running_speed(self):
        self.city.deadlocks, self.city.speed = 2, 4
        code, result, saved = self.observe_cli("--brief", hours="5")
        self.assertEqual((code, result["code"], self.city.speed), (0, "REPAIR_INCIDENT", 4))
        self.assertTrue(result["simulation"]["released"])
        self.assertEqual([path for path, _ in self.city.posts], ["/sim/control", "/sim/run"])
        self.assertLessEqual(result["simulation"]["auto_pause_frame"], saved["target_frame"])
        self.assertEqual(float(self.city.posts[-1][1]["hours"]), 1.0)

    def test_same_output_can_finish_window_without_hanging_on_the_same_fault(self):
        self.city.deadlocks = 1
        code, result, started = self.observe_cli()
        self.assertEqual((code, result["code"], self.city.posts), (0, "REPAIR_INCIDENT", []))
        code, result, finished = self.observe_cli("--brief", hours="3")
        self.assertEqual((code, result["code"], self.city.frame), (0, "OBSERVE_DONE", started["target_frame"]))
        self.assertEqual(finished["target_frame"], started["target_frame"])
        self.assertEqual(self.city.posts, [("/sim/run", {"hours": "1.0"})])

    def test_shorter_than_bridge_minimum_rejects_before_any_control(self):
        self.city.speed = 4
        code, result, _ = self.observe_cli("--brief", hours="0.05")
        self.assertEqual((code, result["code"], self.city.speed, self.city.posts), (2, "BAD_INPUT", 4, []))

    def test_earliest_deadline_has_no_extra_run_after_exactly_point_one_hours(self):
        self.city.speed = 4
        code, result, saved = self.observe_cli("--brief", hours="0.1")
        self.assertEqual((code, result["code"], self.city.frame, self.city.speed), (0, "OBSERVE_DONE", saved["target_frame"], 0))
        self.assertEqual(self.city.posts, [("/sim/control", {"paused": "true"}), ("/sim/run", {"hours": "0.1", "speed": "4.0"})])

    def test_explicit_hard_stop_preserves_original_pause_and_records_native_details(self):
        self.city.deadlocks = 1
        self.city.deadlock_items = [{"vehiclesInLoop": 2, "vehiclesQueued": 3, "locations": [
            {"kind": "road", "entity": {"index": 738938, "version": 1}, "position": {"x": 4466, "z": -3622}}]}]
        before = self.city.frame
        code, result, _ = self.observe_cli("--stop-on-faults", "--brief")
        self.assertEqual((code, result["code"], self.city.frame, self.city.posts), (2, "STOP_LINE", before, []), result)
        incident = result["last_positive_incidents"]["deadlocks"]
        self.assertIsNone(incident["source"]["native_frame"])
        self.assertEqual(incident["source"]["locations_reported"][0]["vehicles_in_loop"], 2)
        self.assertEqual(incident["source"]["locations_reported"][0]["at"][0]["entity"], {"index": 738938, "version": 1})

    def test_known_deadlock_is_retained_when_water_field_is_unknown(self):
        self.city.deadlocks = 1
        self.city.facts["water"].pop("buildingsWithoutWater")
        get = self.city.get

        def truncated(path, params):
            if path == "/city/notifications":
                return {"total": 1, "returned": 0, "notifications": []}
            return get(path, params)

        before = self.city.frame
        with patch.object(self.city, "get", truncated):
            code, result, _ = self.observe_cli()
        self.assertEqual((code, result["code"], self.city.frame, self.city.posts), (2, "STOP_LINE", before, []), result)
        self.assertIsNone(result["last"]["no_water"])
        self.assertIn("读不到 no_water", result["reason"][0])
        self.assertEqual(result["last_positive_incidents"]["deadlocks"]["count"], 1)

    def test_warning_icon_fallback_retains_target_as_a_location_hint(self):
        self.city.facts["water"].pop("buildingsWithoutWater")
        target = {"index": 12, "version": 1}
        self.city.icons = [{"type": "Water Notification", "target": target, "location": {"x": 4, "z": 8}}] * 2
        code, result, _ = self.observe_cli()
        self.assertEqual(code, 0, result)
        incident = result["last_positive_incidents"]["no_water"]
        self.assertEqual((incident["count"], incident["source"]["unit"]), (1, "warning_icon_targets"))
        self.assertEqual(incident["source"]["locations_reported"][0]["target"], target)

    def test_truncated_notifications_keep_the_positive_lower_bound_and_still_stop(self):
        self.city.facts["water"].pop("buildingsWithoutWater")
        get = self.city.get

        def truncated(path, params):
            if path == "/city/notifications":
                return {"total": 2, "returned": 1, "notifications": [
                    {"type": "Water Notification", "target": {"index": 12, "version": 1}}]}
            return get(path, params)

        with patch.object(self.city, "get", truncated):
            code, result, _ = self.observe_cli()
        self.assertEqual((code, result["code"], self.city.posts), (2, "STOP_LINE", []))
        incident = result["last_positive_incidents"]["no_water"]
        self.assertIsNone(incident["count"])
        self.assertEqual(incident["count_lower_bound"], 1)
        self.assertFalse(incident["source"]["complete"])

    def test_recompiled_order_does_not_inherit_an_old_window_or_seen_fault(self):
        self.city.deadlocks = 1
        code, result, previous = self.observe_cli()
        self.assertEqual((code, result["code"]), (0, "REPAIR_INCIDENT"))
        self.next_revision()
        code, result, current = self.observe_cli(hours="2")
        self.assertEqual((code, result["code"], self.city.posts), (0, "REPAIR_INCIDENT", []))
        self.assertNotEqual(current["work_order_identity"], previous["work_order_identity"])
        self.assertGreater(current["target_frame"], previous["target_frame"])

    def test_water_positive_survives_vehicles_failure(self):
        self.city.facts["water"]["buildingsWithoutWater"] = 2
        get = self.city.get

        def missing(path, params):
            return (503, {"error": "vehicle scan unavailable"}) if path == "/city/vehicles" else get(path, params)

        with patch.object(self.city, "get", missing):
            code, result, _ = self.observe_cli()
        self.assertEqual((code, result["code"], self.city.posts), (2, "STOP_LINE", []))
        self.assertIsNone(result["last"]["deadlocks"])
        self.assertEqual(result["last"]["incident_sources"]["deadlocks"]["read_error"]["status"], 503)
        self.assertEqual(result["last_positive_incidents"]["no_water"]["count"], 2)

    def test_city_facts_staleness_cannot_turn_into_empty_icon_clearance(self):
        get = self.city.get

        def stale(path, params):
            reply = get(path, params)
            return dict(reply, stalenessWarning="city loading") if path == "/city/facts" else reply

        with patch.object(self.city, "get", stale):
            code, result, _ = self.observe_cli()
        self.assertEqual((code, result["code"], self.city.posts), (2, "STOP_LINE", []))
        self.assertIsNone(result["last"]["no_water"])
        self.assertEqual(result["last"]["incident_sources"]["no_water"]["staleness_warning"], "city loading")

    def test_no_visible_icons_do_not_prove_zero_when_native_field_is_missing(self):
        self.city.facts["water"].pop("buildingsWithoutWater")
        code, result, _ = self.observe_cli()
        self.assertEqual((code, result["code"], self.city.posts), (2, "STOP_LINE", []))
        self.assertIsNone(result["last"]["no_water"])
        self.assertTrue(result["last"]["incident_sources"]["no_water"]["complete"])

    def test_other_view_failures_keep_the_four_observed_faults(self):
        self.city.deadlocks = 1
        self.city.facts["electricity"]["buildingsWithoutPower"] = 2
        get = self.city.get

        def failed(path, params):
            return (503, {"error": "view unavailable"}) if path in ("/city/traffic", "/city/overview") else get(path, params)

        with patch.object(self.city, "get", failed):
            code, result, _ = self.observe_cli()
        self.assertEqual((code, result["code"], self.city.posts), (2, "STOP_LINE", []))
        self.assertEqual(set(result["last_positive_incidents"]), {"deadlocks", "no_power"})
        self.assertEqual(set(result["last"]["read_errors"]), {"/city/overview", "/city/traffic"})

    def test_settlement_failure_keeps_already_observed_fault(self):
        self.city.deadlocks = 1
        with patch.object(pe, "settle_growth", side_effect=pe.Halt("BRIDGE_READ_FAILED", "growth source unavailable")):
            code, result, saved = self.observe_cli(settle=True)
        self.assertEqual((code, result["code"], self.city.posts), (2, "BRIDGE_READ_FAILED", []))
        self.assertEqual(saved["last_positive_incidents"]["deadlocks"]["count"], 1)

    def test_read_that_uses_up_time_budget_does_not_start_next_segment(self):
        now = 0.0
        self.city.speed = 4
        get = self.city.get

        def slow_read(path, params):
            nonlocal now
            if path == "/city/traffic":
                now = 2.0
            return get(path, params)

        with patch.object(self.city, "get", slow_read), patch.object(pe.time, "monotonic", lambda: now):
            code, result, _ = self.observe_cli("--brief", "--max-seconds", "1")
        self.assertEqual((code, result["code"], result["readings"], self.city.speed), (0, "LIMIT_REACHED", 1, 0))
        self.assertEqual(self.city.posts, [("/sim/control", {"paused": "true"})])

    def test_final_state_read_at_deadline_prevents_releasing_original_speed(self):
        now, observed = 0.0, False
        self.city.speed, self.city.deadlocks = 4, 1
        get = self.city.get
        simulation = pe.sim_hold.Hold.simulation

        def read(path, params):
            nonlocal observed
            if path == "/city/vehicles":
                observed = True
            return get(path, params)

        def final_state(hold):
            nonlocal now
            state = simulation(hold)
            if observed:
                now = 1.0
            return state

        with patch.object(self.city, "get", read), patch.object(pe.sim_hold.Hold, "simulation", final_state), \
             patch.object(pe.time, "monotonic", lambda: now):
            code, result, _ = self.observe_cli("--brief", "--max-seconds", "1")
        self.assertEqual((code, result["code"], self.city.speed), (0, "REPAIR_INCIDENT", 0))
        self.assertEqual(result["simulation"], {"released": False, "why": "已到本次观察时间上限"})
        self.assertEqual(self.city.posts, [("/sim/control", {"paused": "true"})])

    def test_popup_pause_stays_in_place_even_with_a_reportable_fault(self):
        self.city.forced, self.city.deadlocks = "popup", 1
        before = self.city.frame
        code, result, _ = self.observe_cli("--brief")
        self.assertEqual((code, result["code"], self.city.frame, self.city.posts), (2, "SIM_HELD", before, []), result)
        self.assertFalse(result["simulation"]["released"])
        self.assertEqual(result["last_positive_incidents"]["deadlocks"]["count"], 1)

    def test_other_stop_limits_remain_active_alongside_reported_faults(self):
        self.city.deadlocks, self.city.per_hour = 1, 500
        code, result, _ = self.observe_cli("--keep-observing-faults")
        self.assertEqual((code, result["code"]), (2, "STOP_LINE"), result)
        self.assertIn("人口", result["reason"][0])
        self.assertEqual(result["last_positive_incidents"]["deadlocks"]["count"], 1)

    def test_fault_receipt_cannot_replace_full_or_repair_specific_approval(self):
        self.city.deadlocks = 1
        code, result, _ = self.observe_cli()
        self.assertEqual(code, 0, result)
        self.audit(build_allowed=False)
        self.assertEqual(self.run_order()["code"], "AUDIT_BLOCKED")
        self.audit(build_allowed=False, traffic_fix_allowed=True, traffic_fix=[{"key": "SHORT_LINK_SPILLBACK_RISK"}])
        self.assertEqual(self.run_order(gap_fill_approval=result)["code"], "TRAFFIC_FIX_APPROVAL_REQUIRED")
