import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import detect_game_mode
import forecast_trends
import healthy_fixture
import render_dashboard
import run_audit


SAVE_ID = "forecast-mode-save"
RUN_ID = "forecast-mode-run"
REVISION = "2"


def cash_history(*, power=40):
    rows = []
    for month, cash in enumerate((10, -10), start=1):
        metrics = {"cash": cash}
        if power is not None:
            metrics["power_reserve_pct"] = power
        rows.append({
            "save_id": SAVE_ID, "run_id": RUN_ID, "synthetic": True, "revision": REVISION,
            "t": f"2027-0{month}", "metrics": metrics,
        })
    return rows


class ForecastInterventionAndTrendTests(unittest.TestCase):
    @staticmethod
    def rows(*, metrics=None, trends=({}, {}, {}), kind=None):
        base = {"power_reserve_pct": 40, "land_value_index": 100, **(metrics or {})}
        out = [{"t": f"2027-0{i}", "metrics": dict(base), **({"trend": t} if t else {})}
               for i, t in enumerate(trends, start=1)]
        if kind:
            out[-1]["interventions"] = [{"type": kind, "t": out[-1]["t"]}]
        return out

    def frozen(self, series):
        return {row["metric"] for row in forecast_trends.forecast(series)["forecasts"]
                if row.get("status") == "IN_COOLDOWN"}

    def test_road_and_facility_work_cool_down_their_own_indicators(self):
        flow = ({"traffic_flow_pct": 70},) * 3
        for kind in ("road_grade", "立交", "大桥"):
            with self.subTest(kind=kind):
                self.assertEqual(self.frozen(self.rows(trends=flow, kind=kind)),
                                 {"traffic_flow_pct", "land_value_index"})
        for kind in ("facility", "市政设施"):
            with self.subTest(kind=kind):
                self.assertEqual(self.frozen(self.rows(trends=flow, kind=kind)), {"power_reserve_pct"})
        # 轨交仍是原来的类型，不冻结道路通行率
        self.assertEqual(self.frozen(self.rows(trends=flow, kind="地铁新线")), {"land_value_index"})
        redline = forecast_trends.forecast(self.rows(metrics={"power_reserve_pct": 10}, kind="facility"))
        self.assertEqual(redline["status"], "T1_REDLINE_OVERRIDE")

    def test_steadily_rising_pollution_and_waiting_garbage_warn_without_blocking(self):
        def report(*values, key="groundwater_polluted"):
            return forecast_trends.forecast(self.rows(trends=tuple({key: v} for v in values)))

        for key in ("groundwater_polluted", "groundwater_polluted_at_pumps", "garbage_uncollected_kg"):
            with self.subTest(key=key):
                rising = report(100, 200, 300, key=key)
                self.assertEqual((rising["status"], rising["health_ok"]), ("WARNING", True))
        for values in ((100, 200, 200), (300, 200, 250), (100, 200)):
            with self.subTest(values=values):
                self.assertEqual(report(*values)["status"], "OK")
        # 旧时序行没有 trend，照常读取
        self.assertEqual(forecast_trends.forecast(self.rows())["status"], "OK")


class ForecastEconomyModeTests(unittest.TestCase):
    def test_full_audit_uses_mode_without_weakening_lifelines(self):
        snapshot = healthy_fixture.build_healthy_snapshot()
        snapshot["revision"] = int(REVISION)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cases = (
                ("unlimited", 40, "OK", True),
                ("finite", 40, "T1_REDLINE_OVERRIDE", False),
                ("unlimited", 10, "T1_REDLINE_OVERRIDE", False),
                ("unlimited", None, "NO_DATA", False),
            )
            timeseries = root / "series.jsonl"
            for mode, power, status, health in cases:
                with self.subTest(mode=mode, power=power):
                    timeseries.write_text("\n".join(map(json.dumps, cash_history(power=power))), encoding="utf-8")
                    audit = run_audit.run(
                        data=snapshot, mode_arg=mode, state_profile=root / "profile.json",
                        timeseries=timeseries, out_dir=root / f"{mode}-{power}",
                        save_id=SAVE_ID, run_id=RUN_ID, synthetic=True, revision=REVISION,
                    )
                    self.assertTrue(audit["pipeline_ok"], audit["build_blockers"])
                    self.assertEqual(audit["city_health_ok"], health, audit["health_blockers"])
                    report = json.loads(Path(audit["steps"]["forecast"]["output"]).read_text(encoding="utf-8"))
                    self.assertEqual(report["status"], status)
                    self.assertEqual(report["health_ok"], health)
                    self.assertEqual(report["samples"], 2)
                    cash = next(row for row in report["forecasts"] if row["metric"] == "cash")
                    self.assertEqual((cash["current"], cash["slope_per_step"]), (-10, -20))
                    if mode == "unlimited":
                        self.assertIsNone(cash["limit"])
                        self.assertIsNone(cash["time_to_breach_steps"])
                        self.assertEqual(cash["status"], "PERFORMANCE_ONLY")
                        self.assertFalse(cash.get("t1_redline", False))
                        self.assertEqual(report["summary"]["t1_redline_override"], int(power == 10))

    def test_legacy_and_unknown_mode_still_evaluate_cash(self):
        legacy = forecast_trends.forecast(cash_history())
        self.assertEqual(legacy["status"], "T1_REDLINE_OVERRIDE")
        self.assertEqual(forecast_trends.forecast(cash_history(), mode="unknown"), legacy)

    def test_unlimited_cash_and_invalid_lifeline_samples_do_not_prove_health(self):
        for invalid in (True, float("nan"), float("inf")):
            with self.subTest(invalid=invalid):
                report = forecast_trends.forecast(cash_history(power=invalid), mode="unlimited")
                self.assertEqual(report["status"], "NO_DATA")
                self.assertFalse(report["health_ok"])

    def test_standalone_cli_uses_supplied_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            timeseries = root / "series.jsonl"
            timeseries.write_text("\n".join(map(json.dumps, cash_history())), encoding="utf-8")
            output = root / "forecast.json"
            args = ["--timeseries", str(timeseries), "--out", str(output), "--save-id", SAVE_ID,
                    "--synthetic", "true", "--revision", REVISION]
            self.assertEqual(forecast_trends.main(args), 1)
            self.assertEqual(forecast_trends.main([*args, "--mode", "unlimited"]), 0)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["status"], "OK")

    def test_dashboard_uses_confirmed_profile_and_current_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            profile = root / "profile.json"
            detect_game_mode.detect(
                None, confirm="unlimited", save=True, profile_path=profile,
                save_id=SAVE_ID, run_id="profile-confirmation", synthetic=True, revision="1",
            )
            timeseries = root / "series.jsonl"
            timeseries.write_text("\n".join(map(json.dumps, cash_history())), encoding="utf-8")
            summary = root / "summary.json"
            options = dict(
                profile_path=profile, summary_path=summary, timeseries_path=timeseries,
                maps_dir=root / "maps", decisions_path=root / "decisions.json",
                save_id=SAVE_ID, run_id=RUN_ID, synthetic=True, revision=REVISION,
            )
            profile_only = render_dashboard.collect(**options)
            self.assertTrue(profile_only["identity_ok"], profile_only["identity_issues"])
            self.assertEqual(profile_only["forecasts"]["status"], "OK")

            summary.write_text(json.dumps({
                "save_id": SAVE_ID, "run_id": RUN_ID, "synthetic": True,
                "revision": REVISION, "mode": "finite", "needs_user_confirmation": False,
            }), encoding="utf-8")
            current = render_dashboard.collect(**options)
            self.assertTrue(current["identity_ok"], current["identity_issues"])
            self.assertEqual(current["forecasts"]["status"], "T1_REDLINE_OVERRIDE")

            foreign = render_dashboard.collect(**(options | {"synthetic": False}))
            self.assertFalse(foreign["identity_ok"])
            self.assertEqual(foreign["forecasts"]["status"], "IDENTITY_BLOCKED")

    def test_dashboard_only_labels_explicit_unlock_state_yes_or_no(self):
        for value, label in ((True, "是"), (False, "否"), (None, "未确认")):
            with self.subTest(value=value):
                html = render_dashboard.render_html({"profile": {"unlock_all": value}})
                self.assertRegex(html, fr'全解锁</span><b><span class="badge \w+">{label}</span>')
