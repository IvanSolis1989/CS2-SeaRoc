"""Regression checks for source budget rates and the legacy weekly fallback."""

import json
from pathlib import Path
import sys
import unittest


SCRIPTS = Path(__file__).resolve().parents[1]
FIXTURES = SCRIPTS / "tests" / "fixtures"
NO_CITY_LOG = FIXTURES / "does-not-exist.md"
sys.path.insert(0, str(SCRIPTS))

import audit_city_systems
import city_growth_check
import source_contract


def source_snapshot(cash):
    fixture = FIXTURES / "source_aligned_sample.json"
    snapshot = json.loads(fixture.read_text(encoding="utf-8"))
    snapshot["city_overview"]["money"] = cash
    return snapshot


class FinancePeriodTests(unittest.TestCase):
    def test_source_reports_monthly_budget_and_weekly_balance(self):
        snapshot = source_snapshot(cash=3000)
        growth = city_growth_check.check(snapshot, mode="finite")
        systems = audit_city_systems.audit(snapshot, mode="finite", city_log=NO_CITY_LOG)

        self.assertEqual(growth["summary"]["weekly_balance"], -1380.9)
        self.assertEqual(growth["summary"]["weeks_to_bankruptcy"], 2.2)
        self.assertEqual(systems["summary"]["finance"]["weeks_to_bankruptcy"], 2.2)
        self.assertEqual(systems["summary"]["finance"]["expenses"], 52000.0)
        self.assertEqual(systems["summary"]["finance"]["opex_ratio_pct"], 113.0)

        growth_alerts = {item["code"]: item["message"] for item in growth["priorities"]}
        systems_alerts = {item["code"]: item["detail"] for item in systems["issues"]}
        self.assertIn("周平衡 -1,381", growth_alerts["BANKRUPTCY_RISK"])
        self.assertIn("支出/收入", growth_alerts["OPEX_EXCEEDS_INCOME"])
        self.assertIn("支出/收入", systems_alerts["FINITE_OPEX_RATIO_HIGH"])
        self.assertNotIn("周支出", growth_alerts["OPEX_EXCEEDS_INCOME"])
        self.assertNotIn("周支出", systems_alerts["FINITE_OPEX_RATIO_HIGH"])

    def test_source_and_legacy_fallback_use_their_respective_periods(self):
        source = source_contract.normalize_snapshot(source_snapshot(cash=12000))
        source["finance"].pop("weeks_to_bankruptcy")
        legacy = {"city": {"money": 12000}, "finance": {"income": 46000, "expenses": 52000}}
        legacy_reported = {
            "city": {"money": 12000},
            "finance": {"income": 46000, "expenses": 52000, "weeks_to_bankruptcy": 8},
        }
        legacy_reported_below_threshold = {
            "city": {"money": 12000},
            "finance": {"income": 46000, "expenses": 52000, "weeks_to_bankruptcy": 7.96},
        }

        for snapshot, weeks, severity in (
            (source, 8.7, None), (legacy, 2.0, "critical"), (legacy_reported, 8.0, None),
            (legacy_reported_below_threshold, 8.0, "high"),
        ):
            with self.subTest(weeks=weeks, severity=severity):
                self.assert_cash_runway(snapshot, weeks, severity)

        source_without_rounded_runway = source_contract.normalize_snapshot(source_snapshot(cash=10981))
        source_without_rounded_runway["finance"].pop("weeks_to_bankruptcy")
        self.assert_cash_runway(source_without_rounded_runway, 8.0, "high")

    def assert_cash_runway(self, snapshot, displayed_weeks, severity):
        growth = city_growth_check.check(snapshot, mode="finite")
        systems = audit_city_systems.audit(snapshot, mode="finite", city_log=NO_CITY_LOG)
        self.assertEqual(growth["summary"]["weeks_to_bankruptcy"], displayed_weeks)
        self.assertEqual(systems["summary"]["finance"]["weeks_to_bankruptcy"], displayed_weeks)
        growth_cash = [(item["code"], item["severity"]) for item in growth["priorities"]
                       if item["code"] in ("BANKRUPTCY_RISK", "CASH_RUNWAY_LOW")]
        system_cash = [item["severity"] for item in systems["issues"]
                       if item["code"] == "FINITE_BANKRUPTCY_COUNTDOWN"]
        growth_code = {"critical": "BANKRUPTCY_RISK", "high": "CASH_RUNWAY_LOW"}
        self.assertEqual(growth_cash, [] if severity is None else [(growth_code[severity], severity)])
        self.assertEqual(system_cash, [] if severity is None else [severity])

    def test_source_runway_checks_use_unrounded_values_and_strict_thresholds(self):
        # The fixture's monthly loss is 6000. Both values round up to the threshold.
        self.assert_cash_runway(source_snapshot(cash=5470), 4.0, "critical")
        self.assert_cash_runway(source_snapshot(cash=10981), 8.0, "high")

        # At a monthly loss of 4345 × 15, cash of 1000 × 15 is exactly one week.
        for cash, weeks, severity in ((60000, 4.0, "high"), (120000, 8.0, None)):
            with self.subTest(cash=cash):
                snapshot = source_snapshot(cash=cash)
                snapshot["budget"].update(totalExpenses=111175, balance=-65175)
                self.assert_cash_runway(snapshot, weeks, severity)

    def test_opex_alerts_use_the_unrounded_ratio_and_handle_no_income(self):
        cases = (
            (10000, 8500, 85.0, "medium", None),
            (10000, 8501, 85.0, "high", "high"),
            (10000, 10000, 100.0, "high", "high"),
            (10000, 10001, 100.0, "critical", "critical"),
            (0, 10000, None, "critical", "critical"),
            (0, 0, None, None, None),
        )
        for income, expenses, ratio, growth_severity, system_severity in cases:
            with self.subTest(income=income, expenses=expenses):
                snapshot = source_snapshot(cash=100000)
                snapshot["budget"].update(totalIncome=income, totalExpenses=expenses, balance=income - expenses)
                growth = city_growth_check.check(snapshot, mode="finite")
                systems = audit_city_systems.audit(snapshot, mode="finite", city_log=NO_CITY_LOG)
                self.assertEqual(growth["summary"]["opex_ratio_pct"], ratio)
                self.assertEqual(systems["summary"]["finance"]["opex_ratio_pct"], ratio)

                growth_opex = [(entry["code"], entry["severity"]) for entry in growth["priorities"]
                               if entry["code"].startswith("OPEX_")]
                system_opex = [entry["severity"] for entry in systems["issues"]
                               if entry["code"] == "FINITE_OPEX_RATIO_HIGH"]
                growth_code = {"medium": "OPEX_RATIO_WATCH", "high": "OPEX_RATIO_HIGH",
                               "critical": "OPEX_EXCEEDS_INCOME"}
                expected_growth = [] if growth_severity is None else [(growth_code[growth_severity], growth_severity)]
                self.assertEqual(growth_opex, expected_growth)
                self.assertEqual(system_opex, [] if system_severity is None else [system_severity])

    def test_maintenance_alerts_use_the_unrounded_ratio(self):
        for maintenance, expected_alert in ((3500, False), (3501, True)):
            with self.subTest(maintenance=maintenance):
                snapshot = {"finance": {"income": 10000, "expenses": 8000, "maintenance": maintenance}}
                growth = city_growth_check.check(snapshot, mode="finite")
                systems = audit_city_systems.audit(snapshot, mode="finite", city_log=NO_CITY_LOG)
                self.assertEqual(growth["summary"]["maintenance_ratio_pct"], 35.0)
                self.assertEqual(systems["summary"]["finance"]["maintenance_ratio_pct"], 35.0)
                self.assertEqual(
                    any(entry["code"] == "MAINTENANCE_RATIO_HIGH" for entry in growth["priorities"]),
                    expected_alert,
                )
                self.assertEqual(
                    any(entry["code"] == "FINITE_MAINTENANCE_HIGH" for entry in systems["issues"]),
                    expected_alert,
                )
