"""Regression tests for the read-only operations feed."""
import json
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import next_ops
from run_audit import _traffic_readings


IDENTITY = {"save_id": "observed-save", "revision": 3, "run_id": "ops-run", "synthetic": False}
SHA = "a" * 64


class OperationsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.audit = self.root / "audit"
        self.orders = self.root / "orders"
        self.approvals = self.root / "plans"
        for folder in (self.audit, self.orders, self.approvals):
            folder.mkdir()
        self.options = next_ops.parse_args([
            "--audit-dir", str(self.audit), "--orders-dir", str(self.orders),
            "--approval-dir", str(self.approvals), "--decisions", str(self.root / "pending-decisions.json"),
        ])
        self.feed = next_ops.Feed(self.options)

    def file(self, path, data):
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def sample(self, frame, deadlocks, *, full=True, load=2, as_name="audit_summary.json", **overrides):
        report = {
            **IDENTITY, "identity": IDENTITY, "pipeline_ok": True, "identity_ok": True,
            "coverage_complete": full, "sample_or_full": "full" if full else "sample",
            "generated_at": f"2026-12-28T10:{frame % 60:02d}:00+08:00",
            "traffic_readings": {"deadlocks": deadlocks, "low_flow_queues": 0},
            "traffic_history": {"observed-save|live": [{"frame": frame, "load": ["session-source", load]}]},
            **overrides,
        }
        return self.file(self.audit / as_name, report)

    def test_live_alert_dedup_partial_and_true_recovery(self):
        self.sample(1, 2)
        first = self.feed.poll(watch=True)
        self.assertEqual([(x["change"], x["severity"]) for x in first["events"]], [("new", "urgent")])
        self.sample(1, 2, as_name="audit_summary_copy.json")
        self.assertEqual(self.feed.poll(watch=True)["events"], [])
        self.sample(2, 3)
        self.assertEqual(self.feed.poll(watch=True)["events"], [])
        self.sample(3, 0, full=False)
        self.assertEqual(self.feed.poll(watch=True)["events"], [])
        self.sample(2, 0)
        self.assertEqual(self.feed.poll(watch=True)["events"], [])
        self.sample(4, 0, load=3)
        self.assertEqual(self.feed.poll(watch=True)["events"], [])
        self.sample(5, 0)
        recovered, = self.feed.poll(watch=True)["events"]
        self.assertEqual((recovered["change"], recovered["status"], recovered["peak"]), ("recovered", "resolved", 3))
        self.assertEqual(recovered["observations"], 2)
        self.assertEqual((recovered["first"]["frame"], recovered["latest"]["frame"]), (1, 5))

    def test_null_or_unanchored_reading_does_not_resolve(self):
        self.sample(1, 1)
        self.feed.poll(watch=True)
        self.sample(2, None)
        self.assertEqual(self.feed.poll(watch=True)["events"], [])
        self.sample(3, 0, traffic_history={})
        self.assertEqual(self.feed.poll(watch=True)["events"], [])
        self.sample(4, 0, traffic_readings={"deadlocks": 0, "low_flow_queues": None})
        self.assertEqual(self.feed.poll(watch=True)["events"], [])

    def test_first_observation_on_a_new_road_does_not_clear_existing_queue_alarm(self):
        def readings(road=None, previous=None):
            owner = {"index": road, "version": 1}
            return _traffic_readings({
                "traffic": {"bottlenecks": {"count": 0}, "worstRoads": [{"road": owner, "flowPercent": 8}]},
                "vehicles": {"deadlocks": {"count": 0}, "queueHeads": [
                    {"vehiclesQueued": 20, "location": {"kind": "road", "entity": owner}}
                ] if road is not None else []},
            }, previous)

        first = readings(1)
        self.assertEqual(first["low_flow_queues"], 1)
        self.sample(10, 0, traffic_readings=first)
        opened, = self.feed.poll(watch=True)["events"]
        self.assertEqual(opened["code"], "TRAFFIC_LOW_FLOW_QUEUE")

        watch = readings(2, {"frame": 10, "jammed": first["jammed"]})
        self.assertEqual((watch["low_flow_queues"], len(watch["low_flow_watch"])), (0, 1))
        self.sample(11, 0, traffic_readings=watch)
        waiting = self.feed.poll(watch=True)
        self.assertFalse(waiting["events"])
        self.assertEqual(waiting["traffic_trends"][0]["values"]["low_flow_watch"], 1)

        self.sample(12, 0, traffic_readings=readings())
        recovered, = self.feed.poll(watch=True)["events"]
        self.assertEqual((recovered["code"], recovered["change"], recovered["latest"]["frame"]),
                         ("TRAFFIC_LOW_FLOW_QUEUE", "recovered", 12))

    def test_versioned_object_and_complete_forecast_closing(self):
        path = self.audit / "audit_city_systems.json"
        self.file(path, {**IDENTITY, "frame": 1, "load": ["session-source", 2],
                         "summary": {"issues_total": 3}, "issues": [
            {"code": "POWER_SHORTAGE", "severity": "T1", "entities": {"building": {"index": 99, "version": version}}}
            for version in (1, 2)
        ]})
        self.sample(1, 0, steps={"city_systems": {"output": str(path)}})
        events = self.feed.poll(watch=True)["events"]
        self.assertEqual({e["object"] for e in events}, {"实体 99:1", "实体 99:2"})
        self.assertTrue(all(e["completeness"] == "partial" and e["severity"] == "urgent" for e in events))
        self.sample(2, 0)
        self.assertFalse(self.feed.poll(watch=True)["events"])
        path = self.audit / "audit_forecast.json"
        self.file(path, {**IDENTITY, "frame": 3, "load": ["session-source", 2], "forecasts": [
            {"metric": "elementary_saturation_pct", "severity": "breached", "status": "OK", "current": 120}
        ]})
        self.sample(3, 0, steps={"forecast": {"output": str(path)}})
        self.assertEqual(self.feed.poll(watch=True)["events"][0]["severity"], "critical")
        self.file(path, {**IDENTITY, "forecasts": [
            {"metric": "elementary_saturation_pct", "severity": "ok", "status": "OK", "current": 90}
        ]})
        self.sample(4, 0, steps={"forecast": {"output": str(path), "forecasts": 1}})
        self.assertFalse(self.feed.poll(watch=True)["events"])
        self.file(path, {**IDENTITY, "frame": 5, "load": ["session-source", 2], "forecasts": [
            {"metric": "elementary_saturation_pct", "severity": "ok", "status": "OK", "current": 90}
        ]})
        self.sample(5, 0, steps={"forecast": {"output": str(path), "forecasts": 1}})
        self.assertEqual(self.feed.poll(watch=True)["events"][0]["status"], "resolved")

    def test_detail_cannot_borrow_summary_frame_or_cross_load(self):
        path = self.audit / "audit_city_systems.json"
        detail = {**IDENTITY, "frame": 1, "load": ["session-source", 2], "issues": [
            {"code": "HISTORICAL_OUTAGE", "severity": "critical", "entities": {"building": "99:1"}}
        ]}
        self.file(path, detail)
        self.sample(1, 0, steps={"city_systems": {"output": str(path)}})
        old, = self.feed.poll(watch=True)["events"]
        self.assertEqual((old["code"], old["latest"]["frame"]), ("HISTORICAL_OUTAGE", 1))

        def sample_with_current_summary(frame):
            return self.sample(frame, 0, steps={"city_systems": {
                "output": str(path), "health_findings": {"critical": [
                    {"code": "EDUCATION_CAPACITY_OVERFLOW", "detail": "摘要原有当轮发现。"}
                ]},
            }, "forecast": {"status": "BREACHED"}})

        sample_with_current_summary(2)
        after = self.feed.poll(watch=True)["events"]
        active = [item for item in after if item["status"] == "active"]
        self.assertEqual({(item["code"], item["latest"]["frame"]) for item in active}, {
            ("EDUCATION_CAPACITY_OVERFLOW", 2), ("FORECAST_HEALTH", 2),
        })
        self.assertTrue(all(item["sources"] == [str(self.audit / "audit_summary.json")] for item in active))
        self.file(path, {key: value for key, value in detail.items() if key != "frame"})
        sample_with_current_summary(3)
        update, = self.feed.poll(watch=True)["events"]
        self.assertEqual(update["status"], "diagnostic")

        self.file(path, {**detail, "frame": 4, "load": ["session-source", 1]})
        sample_with_current_summary(4)
        current = self.feed.poll(watch=False)["events"]
        historical, = [item for item in current if item["code"] == "HISTORICAL_OUTAGE"]
        self.assertEqual((historical["latest"]["frame"], historical["observations"]), (1, 1))

    def test_warning_details_without_frames_have_a_separate_diagnostic_count(self):
        path = self.audit / "audit_city_systems.json"
        detail = {**IDENTITY, "truncated": True, "issues": [
            {"code": "HIGH_EXAMPLE", "severity": "high"},
            {"code": "WARNING_EXAMPLE", "severity": "warning"},
            {"code": "INFO_EXAMPLE", "severity": "info"},
        ]}
        self.file(path, detail)
        self.sample(1, 0, steps={"city_systems": {"output": str(path)}})
        result = self.feed.poll(watch=True)
        event, = result["events"]
        self.assertEqual((event["code"], event["severity"], event["status"]),
                         ("OPS_UNBOUND_DETAILS", "info", "diagnostic"))
        self.assertNotIn("latest", event)
        self.assertFalse(self.feed.active)
        unbound, = result["unbound_details"]
        self.assertEqual((unbound["binding_status"], unbound["listed_count"]), ("DETAIL_FRAME_MISSING", 2))
        self.assertEqual(unbound["by_source_severity"], {"high": 1, "warning": 1})
        self.assertNotIn("frame", unbound)
        self.assertFalse(self.feed.poll(watch=True)["events"])

        self.file(path, {**detail, "revision": 2, "run_id": "past-run"})
        self.sample(2, 0, steps={"city_systems": {"output": str(path)}})
        older = self.feed.poll(watch=True)
        file_note, = older["unbound_details"]
        self.assertEqual((file_note["binding_status"], file_note["identity"]["run_id"]),
                         ("REVISION_OR_RUN_MISMATCH", "past-run"))
        self.assertFalse(self.feed.active)

        self.file(path, {**detail, "frame": 3, "load": ["session-source", 2]})
        self.sample(3, 0, steps={"city_systems": {"output": str(path)}})
        bound = self.feed.poll(watch=True)
        self.assertFalse(bound["unbound_details"])
        self.assertEqual({item["code"] for item in bound["events"]}, {"HIGH_EXAMPLE", "WARNING_EXAMPLE"})

    def test_wrong_detail_identity_and_raw_path_are_not_loaded(self):
        raw = self.audit / "raw_cannot_read.json"
        raw.write_text("bogus", encoding="utf-8")
        wrong = self.audit / "audit_city_systems.json"
        self.file(wrong, {**IDENTITY, "save_id": "different-save", "revision": 2,
                          "issues": [{"code": "BAD", "severity": "critical"}]})
        self.sample(1, 0, steps={
            "city_systems": {"output": str(wrong)},
            "city_growth": {"output": str(raw)},
        })
        result = self.feed.poll(watch=True)
        self.assertFalse(result["events"])
        self.assertNotIn(raw, self.feed.inputs.cache)
        self.assertFalse(result["input_errors"])

    def test_work_order_routes_pending_unknown_receipt_and_verified(self):
        self.file(self.approvals / "plan.approval.json", {
            "proposal_id": "plan", "save_id": IDENTITY["save_id"], "synthetic": False, "phases": [5],
            "approved_by": "mayor", "evidence": "decision", "plan_sha256": SHA,
            "approved_at": "2026-12-28T10:00:00+08:00",
        })
        sent_at = "2026-12-28T10:00:07+08:00"
        plan_path = self.file(self.approvals / "plan.json", {"proposal_id": "plan", "changed": True})
        self.file(self.orders / "plan-p5.json", {
            **IDENTITY, "wo_id": "plan-p5", "proposal_id": "plan", "phase": 5, "plan_sha256": SHA,
            "plan": str(plan_path),
            "compiled_at": "2026-12-28T10:00:03+08:00",
            "last_stop": {"code": "STEP_UNKNOWN", "op_id": "second", "at": "2026-12-28T10:00:18+08:00",
                          "simulation": {"paused_seconds": 6}},
            "steps": [
                {"op_id": "first", "state": "pending", "attempts": 0, "result": {}},
                {"op_id": "second", "state": "pending", "attempts": 1, "result": {"sent_at": sent_at}},
                {"op_id": "third", "state": "ok", "result": {"verified": "receipt_only", "sent_at": sent_at}},
                {"op_id": "fourth", "state": "ok", "result": {"sent_at": sent_at}},
                {"op_id": "fifth", "state": "pending", "result": {"blocked": {"code": "MAYOR_HOLD"}}},
            ],
        })
        payload = self.feed.poll(watch=True)
        queue, = payload["work_orders"]
        self.assertEqual((queue["approval_record_status"], queue["plan_digest_status"]), ("MATCHED", "UNVERIFIED"))
        self.assertNotIn(plan_path, self.feed.inputs.cache)
        self.assertEqual([queue[key][0]["op_id"] for key in (
            "approval_record_matched", "unresolved", "receipt_only", "readback", "awaiting_decision"
        )], ["first", "second", "third", "fourth", "fifth"])
        self.assertEqual(queue["unresolved"][0]["timing"]["wall_seconds"]["sent_to_run_stop"], 11)
        self.assertIsNone(queue["readback"][0]["timing"]["wall_seconds"]["sent_to_readback"])
        self.assertIn("不得重发", payload["events"][0]["action"])
        self.assertFalse(self.feed.poll(watch=True)["events"])
        (self.approvals / "plan.approval.json").unlink()
        queue, = self.feed.poll(watch=True)["work_orders"]
        self.assertEqual(queue["approval_record_status"], "NOT_MATCHED")
        self.assertEqual(len(queue["awaiting_decision"]), 2)
        self.assertEqual(len(queue["unresolved"]), 1)

    def test_invalid_json_and_conflicting_identity_are_visible(self):
        broken = self.audit / "audit_summary_broken.json"
        broken.write_text("{", encoding="utf-8")
        conflict = self.sample(1, 2, identity={**IDENTITY, "synthetic": True})
        output = self.feed.poll(watch=False)
        self.assertEqual(set(output["input_errors"]), {str(broken), str(conflict)})
        self.assertEqual(output["events"], [])

    def test_invalid_interval(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            next_ops.parse_args(["--interval", "nan"])

    def test_formal_summary_uses_string_revision(self):
        self.sample(1, 1, revision="3")
        event, = self.feed.poll(watch=True)["events"]
        self.assertEqual(event["latest"]["revision"], 3)
        self.sample(2, 0, revision="4")
        output = self.feed.poll(watch=True)
        self.assertEqual(len(output["input_errors"]), 1)
        self.assertFalse(output["events"])

    def test_carried_pending_steps_are_historical_but_current_unknown_remains_urgent(self):
        self.file(self.orders / "plan-p5.json", {
            **IDENTITY, "wo_id": "plan-p5", "steps": [
                {"op_id": "carried", "state": "pending", "was_sent": True, "attempts": 0,
                 "result": {"sent_frame": 415, "sent_revision": 2}},
                {"op_id": "current", "state": "unknown", "was_sent": True, "attempts": 1,
                 "result": {"sent_frame": 500, "sent_revision": 3}},
            ],
        })
        output = self.feed.poll(watch=True)
        queue, = output["work_orders"]
        self.assertEqual(queue["historical_readback"][0]["op_id"], "carried")
        self.assertEqual(queue["unresolved"][0]["op_id"], "current")
        self.assertEqual([(event["code"], event["severity"]) for event in output["events"]],
                         [("ORDER_UNRESOLVED", "urgent"), ("ORDER_HISTORICAL_READBACK", "info")])


if __name__ == "__main__":
    unittest.main()
