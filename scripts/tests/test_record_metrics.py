"""由快照登记时序：口径、归档、冷却转记与拒绝条件。"""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import city_facts  # noqa: E402
import record_metrics  # noqa: E402
import run_audit  # noqa: E402
from test_capture_snapshot import FakeBridge, run as capture  # noqa: E402
from test_city_facts import CHECKED, facts_block, garbage, power  # noqa: E402


class RecordMetricsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.file = self.dir / "timeseries.jsonl"
        self.base = capture(FakeBridge(20, 20, 3))[0]
        self.base["services"]["electricity"].update({
            "production": 1_500_000, "consumption": 1_000_000, "fulfilledConsumption": 1_000_000, "import": 0, "export": 0})

    def snapshot(self, *, run="run-1", revision="1", frame=5000, date="2027-03-15 09:30"):
        s = copy.deepcopy(self.base)
        s.update(run_id=run, revision=revision)
        s["state"]["simulation"].update(frameIndex=frame, gameDateTime=date)
        s["coverage"].update(start_frame=frame, end_frame=frame)
        return s

    def record(self, snapshot, **kwargs):
        return record_metrics.record(snapshot, self.file, **kwargs)

    def rows(self, path=None):
        return [json.loads(line) for line in (path or self.file).read_text(encoding="utf-8").splitlines()]

    def forecast(self, snapshot):
        result = run_audit.run(data=snapshot, suite="full", mode_arg="unlimited", save_id="save-1", synthetic=False,
                               revision=snapshot["revision"], state_profile=self.dir / "profile.json",
                               timeseries=self.file, out_dir=self.dir / "out")
        return result["forecast_health"]

    def test_a_recorded_snapshot_ends_the_no_data_block(self):
        snapshot = self.snapshot()
        self.assertEqual(self.forecast(snapshot)["status"], "NO_DATA")
        result = self.record(snapshot)
        # 150 MW 发电、100 MW 用电，余量按用电量计为 50%。
        self.assertEqual(result["row"]["metrics"]["power_reserve_pct"], 50.0)
        self.assertEqual(result["row"]["t"], "2027-03")
        self.assertIn("elementary_saturation_pct", result["skipped"])
        self.assertTrue(self.forecast(snapshot)["health_ok"], self.forecast(snapshot))

    def test_a_low_reserve_is_recorded_as_a_red_line_but_bought_power_is_not(self):
        native = self.base["services"]["electricity"]
        native.update({"production": 1_100_000})
        self.record(self.snapshot())
        self.assertEqual(self.forecast(self.snapshot())["t1_redline_override"], 1)
        native.update({"production": 200_000, "import": 800_000})
        result = self.record(self.snapshot(run="run-2", frame=6000))
        self.assertNotIn("power_reserve_pct", result["row"]["metrics"])
        self.assertIn("外购电", result["skipped"]["power_reserve_pct"])

    def test_a_new_revision_archives_old_rows_and_keeps_running_cooldowns(self):
        self.record(self.snapshot(date="2027-01-10 08:00"), interventions=[{"type": "tax_fare", "name": "住宅税+2%"}])
        self.record(self.snapshot(run="run-2", frame=6000, date="2027-02-10 08:00"),
                    interventions=[{"type": "transit_grade", "name": "1 号线"}])
        current = self.snapshot(run="run-3", revision="2", frame=7000, date="2027-03-20 08:00")
        result = self.record(current)
        self.assertEqual([r["run_id"] for r in self.rows()], ["run-3"])
        # 税率冷却 2 个月已满，轨交冷却 3 个月未满，保留原日期。
        self.assertEqual(result["row"]["interventions"],
                         [{"t": "2027-02", "frame": 6000, "type": "transit_grade", "name": "1 号线"}])
        archive = self.dir / "archive" / "timeseries-save-1-r1.jsonl"
        self.assertEqual([r["run_id"] for r in self.rows(archive)], ["run-1", "run-2"])
        self.assertNotEqual(self.forecast(current)["status"], "IDENTITY_BLOCKED")

    def test_rows_from_an_abandoned_timeline_do_not_shape_the_trend(self):
        self.record(self.snapshot(frame=5000))
        self.record(self.snapshot(run="run-2", frame=9000, date="2027-05-01 00:00"))
        self.record(self.snapshot(run="run-3", frame=6000, date="2027-04-01 00:00"))
        self.assertEqual([r["run_id"] for r in self.rows()], ["run-1", "run-3"])
        self.assertEqual(len(self.rows(self.dir / "archive" / "timeseries-save-1-r1-abandoned.jsonl")), 1)

    def test_loading_an_older_save_keeps_only_what_was_done_before_it(self):
        self.record(self.snapshot(frame=5000), interventions=[{"type": "school", "name": "小学"}])
        self.record(self.snapshot(run="run-2", revision="2", frame=9000, date="2027-05-01 00:00"),
                    interventions=[{"type": "tax_fare", "name": "住宅税+2%"}])
        result = self.record(self.snapshot(run="run-3", revision="2", frame=6000, date="2027-04-01 00:00"))
        self.assertEqual([(e["name"], e["t"]) for e in result["row"]["interventions"]], [("小学", "2027-03")])

    def test_a_growing_town_with_plenty_of_supply_is_not_about_to_run_out(self):
        native = self.base["services"]["electricity"]
        for run, (demand, frame) in enumerate(((45_000, 5000), (110_000, 6000), (220_000, 7000)), start=1):
            native.update({"production": 2_000_000, "consumption": demand, "fulfilledConsumption": demand})
            snapshot = self.snapshot(run=f"run-{run}", frame=frame)
            self.record(snapshot)
            self.assertTrue(self.forecast(snapshot)["health_ok"], (demand, self.forecast(snapshot)))
        # 用量逼近能力时照样要报：200 MW 对 150、165 MW，负载率每步升 7.5 个百分点，红线在 83.3%。
        self.file.unlink()
        for run, demand in enumerate((1_500_000, 1_650_000), start=7):
            native.update({"consumption": demand, "fulfilledConsumption": demand})
            snapshot = self.snapshot(run=f"run-{run}", frame=run * 1000)
            self.record(snapshot)
        self.assertEqual(self.forecast(snapshot)["critical"], 1)

    def test_garbage_load_is_recorded_whenever_it_decides_anything(self):
        for data, load, reason in ((garbage(9800, 10_000), 98.0, None), (garbage(9800, 10_000, capacity=900_000), None, "填埋余量"),
                                   (garbage(500, 0), None, "还没有垃圾处理设施")):
            with patch.object(city_facts, "REGISTRY_PATH", self.dir / "verified.json"):
                snapshot = capture(FakeBridge(20, 20, 3, facts=facts_block(garbage=data)))[0]
                city_facts.confirm(capture(FakeBridge(20, 20, 3, facts=facts_block()))[0], ["garbage"], **CHECKED)
                metrics, skipped = record_metrics.metrics_of(snapshot)
            self.assertEqual(metrics.get("garbage_load_pct"), load)
            self.assertIn(reason or "", skipped.get("garbage_load_pct", ""))

    def test_switching_to_checked_readings_does_not_look_like_a_collapse(self):
        with patch.object(city_facts, "REGISTRY_PATH", self.dir / "verified.json"):
            facts = facts_block(electricity=power(500_000, 200_000))
            self.base = capture(FakeBridge(20, 20, 3, facts=facts))[0]
            self.base["services"]["electricity"].update({
                "production": 500_000, "consumption": 200_000, "fulfilledConsumption": 200_000, "import": 0, "export": 0})
            self.assertEqual(self.record(self.snapshot())["row"]["metrics"]["power_reserve_pct"], 150.0)
            city_facts.confirm(self.snapshot(), ["electricity", "climate"], **CHECKED)
            self.assertEqual(self.forecast(self.snapshot())["status"], "NO_DATA")
            # 同一轮在登记后可以重算；旧口径的行归档，不与新行连成趋势。
            again = self.record(self.snapshot())
            self.assertEqual(again["row"]["metrics"]["power_reserve_pct"], 66.7)
            self.assertEqual(again["samples"], 1)
            self.assertTrue(self.forecast(self.snapshot())["health_ok"])

    def test_partial_repeated_or_unreadable_input_changes_nothing(self):
        self.record(self.snapshot())
        before = self.file.read_bytes()
        partial = self.snapshot(run="run-2")
        partial["coverage"]["complete"] = False
        for bad in (partial, self.snapshot()):
            with self.assertRaises(ValueError):
                self.record(bad)
        self.assertEqual(self.file.read_bytes(), before)
        self.file.write_text("{broken\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.record(self.snapshot(run="run-3"))
        self.assertEqual(self.file.read_text(encoding="utf-8"), "{broken\n")


if __name__ == "__main__":
    unittest.main()
