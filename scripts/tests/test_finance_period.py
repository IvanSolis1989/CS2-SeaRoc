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
        boundary = source_contract.normalize_snapshot(source_snapshot(cash=10981))
        boundary["finance"].pop("weeks_to_bankruptcy")
        legacy = {"city": {"money": 12000}, "finance": {"income": 46000, "expenses": 52000}}

        cases = ((source, 8.7, False), (boundary, 8.0, False), (legacy, 2.0, True))
        for snapshot, expected_weeks, expected_alert in cases:
            with self.subTest(expected_weeks=expected_weeks):
                growth = city_growth_check.check(snapshot, mode="finite")
                systems = audit_city_systems.audit(snapshot, mode="finite", city_log=NO_CITY_LOG)
                self.assertEqual(growth["summary"]["weeks_to_bankruptcy"], expected_weeks)
                self.assertEqual(systems["summary"]["finance"]["weeks_to_bankruptcy"], expected_weeks)
                self.assertEqual(
                    any(item["code"] in ("BANKRUPTCY_RISK", "CASH_RUNWAY_LOW") for item in growth["priorities"]),
                    expected_alert,
                )
                self.assertEqual(
                    any(item["code"] == "FINITE_BANKRUPTCY_COUNTDOWN" for item in systems["issues"]),
                    expected_alert,
                )
