"""Regression checks for how the system audit uses optional evidence."""

import json
from pathlib import Path
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1]
NO_CITY_LOG = SCRIPTS / "tests" / "fixtures" / "does-not-exist.md"
SOURCE_FIXTURE = NO_CITY_LOG.with_name("source_aligned_sample.json")
sys.path.insert(0, str(SCRIPTS))

import audit_city_systems
from source_contract import UNOBSERVABLE


def audit(**inputs):
    return audit_city_systems.audit(inputs, mode="unlimited", city_log=NO_CITY_LOG)


class CitySystemInputIntegrityTests(unittest.TestCase):
    def test_missing_or_invalid_visitors_do_not_produce_a_false_underuse_alert(self):
        for visitors in ({}, {"visitors": None}, {"visitors": "bad"}, {"visitors": True}, {"visitors": -1}):
            with self.subTest(visitors=visitors):
                result = audit(leisure={"venues": [{"capacity": 100, **visitors}]})
                self.assertIsNone(result["summary"]["leisure_underused"])
                self.assertIsNone(result["summary"]["leisure_overcrowded"])
                self.assertEqual(result["summary"]["leisure_status"], UNOBSERVABLE)
                self.assertFalse(any(i["code"].startswith("LEISURE_") for i in result["issues"]))

    def test_real_zero_visitors_and_legacy_visitor_count_are_observed(self):
        result = audit(resources={"leisure": {"parks": [
            {"id": "empty", "capacity": 100, "visitors": 0},
            {"id": "busy", "capacity": "100", "visitor_count": "95"},
        ]}})
        summary = result["summary"]
        self.assertEqual(summary["leisure_status"], "OBSERVED")
        self.assertEqual(summary["leisure_underused"], 1)
        self.assertEqual(summary["leisure_overcrowded"], 1)

    def test_partial_leisure_snapshot_preserves_confirmed_alerts(self):
        result = audit(leisure=[
            {"id": "empty", "capacity": 100, "visitors": 0},
            {"id": "unknown", "capacity": 100},
        ])
        self.assertIsNone(result["summary"]["leisure_underused"])
        self.assertEqual(result["summary"]["leisure_status"], UNOBSERVABLE)
        self.assertEqual([i["entities"]["venue"] for i in result["issues"] if i["code"] == "LEISURE_UNDERUSED"], ["empty"])

    def test_missing_profit_cannot_create_cluster_or_subsidy_advice(self):
        result = audit(companies=[
            {"district": "A", "rent_burden": 0.2, **profit}
            for profit in ({}, {"profit_margin": None}, {"profit_margin_pct": "unknown"})
        ])
        self.assertIsNone(result["summary"]["bad_company_clusters"])
        self.assertEqual(result["summary"]["companies_status"], UNOBSERVABLE)
        self.assertNotIn("HIGH_RENT_LOW_PROFIT_CLUSTER", {i["code"] for i in result["issues"]})
        self.assertNotIn("UNLIMITED_SUBSIDY_TARGET", {i["code"] for i in result["advisories"]})

    def test_real_zero_negative_profit_and_high_rent_are_counted_once_per_company(self):
        result = audit(supply_chain={"companies": [
            {"district": "A", "rent_burden": 0.1, "profit_margin": 0},
            {"district": "A", "rent_burden_pct": "45", "profit_margin_pct": "-3"},
            {"district": "A", "rent_burden": 0.45},
        ]})
        issue, = [i for i in result["issues"] if i["code"] == "HIGH_RENT_LOW_PROFIT_CLUSTER"]
        self.assertEqual(issue["entities"], {"district": "A", "count": 3, "high_rent": 2, "low_profit": 2})
        self.assertEqual(issue["severity"], "high")
        self.assertIsNone(result["summary"]["bad_company_clusters"])

    def test_cold_transit_requires_daily_riders_and_actual_capacity_inputs(self):
        base = {"type": "bus", "active": True, "vehicles": 2, "capacity_per_vehicle": 30, "utilization": 0.1}
        result = audit(transit_lines=[
            {**base, "id": "passengers", "passengers": 0, "trips_per_day": 6},
            {**base, "id": "riders", "riders": 0, "trips_per_day": 6},
            {**base, "id": "missing-trips", "daily_riders": 0},
            {**base, "id": "already-single", "daily_riders": 0, "trips_per_day": 6, "vehicles": 1},
            {**base, "id": "inactive", "daily_riders": 0, "trips_per_day": 6, "active": False},
            {**base, "id": "freight", "daily_riders": 0, "trips_per_day": 6, "isCargo": True},
            {**base, "id": "valid-trips", "daily_riders": 0, "trips_per_day": 6},
            {**base, "id": "fleet-only", "daily_riders": 30, "daily_capacity": 90},
        ])
        candidates = result["summary"]["cold_transit_candidates"]
        self.assertEqual([(c["line_id"], c["one_vehicle_capacity"]) for c in candidates], [
            ("valid-trips", 180.0),
        ])

    def test_aging_alert_uses_complete_game_groups(self):
        for age_cohorts in ({"15-64": 50, "65+": 50}, {"adults": 50, "seniors": 50}):
            with self.subTest(age_cohorts=age_cohorts):
                result = audit(demographics={"age_cohorts": age_cohorts})
                self.assertIsNone(result["summary"]["demographics"]["senior_share_pct"])
                self.assertNotIn("AGING_PRESSURE", {i["code"] for i in result["issues"]})
        source = json.loads(SOURCE_FIXTURE.read_text(encoding="utf-8"))
        source["labor"]["ageStructure"] = {"children": 10, "teens": 10, "adults": 58, "seniors": 22, "totalCitizens": 100}
        result = audit_city_systems.audit(source, mode="unlimited", city_log=NO_CITY_LOG)
        issue, = [i for i in result["issues"] if i["code"] == "AGING_PRESSURE"]
        self.assertEqual(result["summary"]["demographics"]["senior_share_pct"], 22.0)
        self.assertIn("游戏老年组", issue["detail"])

    def test_finance_alert_names_crossed_threshold_separately_from_rounded_display(self):
        result = audit_city_systems.audit({"finance": {"income": 100, "expenses": 85.01, "weeks_to_bankruptcy": 3.999}},
                                         mode="finite", city_log=NO_CITY_LOG)
        details = {i["code"]: i["detail"] for i in result["issues"]}
        self.assertIn("不足 4 周（约 4.0 周）", details["FINITE_BANKRUPTCY_COUNTDOWN"])
        self.assertIn("超过 85%（约 85.0%）", details["FINITE_OPEX_RATIO_HIGH"])

    def test_native_shortage_is_independent_of_generation_and_trade(self):
        source = json.loads(SOURCE_FIXTURE.read_text(encoding="utf-8"))
        electricity = source["services"]["electricity"]
        for generation, fulfilled, net_import, shortage in ((100, 40, 60, True), (0, 80, 80, False), (0, 0, 0, True)):
            with self.subTest(generation=generation, fulfilled=fulfilled, net_import=net_import):
                # 桥返回游戏原始刻度，游戏界面按 10000 = 1 MW 显示。
                electricity.update({"production": generation * 10_000, "consumption": 800_000,
                                    "fulfilledConsumption": fulfilled * 10_000, "import": net_import * 10_000,
                                    "export": 0})
                result = audit_city_systems.audit(source, mode="unlimited", city_log=NO_CITY_LOG)
                issues = {i["code"]: i for i in result["issues"]}
                self.assertEqual("UTILITY_ELECTRICITY_CRITICAL" in issues, shortage)
                if shortage:
                    self.assertEqual(issues["UTILITY_ELECTRICITY_CRITICAL"]["severity"], "critical")
                    self.assertFalse(result["health_ok"])
                supply = result["summary"]["electricity"]["current_supply"]
                self.assertEqual((supply["demand"], supply["fulfilled"], supply["import"]), (80, fulfilled, net_import))
                self.assertNotIn("LOW_VOLTAGE_40MW_BOTTLENECK_RISK", issues)
                self.assertIn("LOW_VOLTAGE_40MW_TOPOLOGY_UNOBSERVABLE", {i["code"] for i in result["advisories"]})

    def test_systems_preserves_current_readings_when_growth_already_reported_shortage(self):
        source = json.loads(SOURCE_FIXTURE.read_text(encoding="utf-8"))
        source["services"]["electricity"].update(
            {"production": 1_000_000, "consumption": 800_000, "fulfilledConsumption": 400_000})
        result = audit_city_systems.audit(source, mode="unlimited", city_log=NO_CITY_LOG, report_current_electricity=False)
        self.assertNotIn("UTILITY_ELECTRICITY_CRITICAL", {i["code"] for i in result["issues"]})
        self.assertEqual(result["summary"]["electricity"]["current_supply"]["fulfilled"], 40)

    def test_source_production_deficit_does_not_claim_observed_import_share(self):
        source = json.loads(SOURCE_FIXTURE.read_text(encoding="utf-8"))
        source["production"]["resources"] = [{
            "resource": "Oil", "tradable": True, "consumption": 100,
            "production": 20, "balance": -80,
        }]
        result = audit_city_systems.audit(source, mode="finite", city_log=NO_CITY_LOG)
        summary = result["summary"]
        self.assertEqual(summary["imports_status"], UNOBSERVABLE)
        self.assertIsNone(summary["imports_high"])
        self.assertIsNone(summary["local_closure_pct"])
        self.assertEqual(summary["estimated_imports_high"], 1)
        self.assertEqual(summary["estimated_local_closure_pct"], 20.0)
        self.assertNotIn("IMPORT_DEPENDENCE_HIGH", {i["code"] for i in result["issues"]})
        self.assertIn("PRODUCTION_DEFICIT_PROXY", {i["code"] for i in result["advisories"]})

    def test_legacy_measured_import_share_retains_existing_threshold(self):
        result = audit(supply_chain={"imports": [{"resource": "Oil", "import_share": 0.8}]})
        self.assertEqual(result["summary"]["imports_status"], "OBSERVED")
        self.assertEqual(result["summary"]["imports_high"], 1)
        self.assertIn("IMPORT_DEPENDENCE_HIGH", {i["code"] for i in result["issues"]})

    def test_crime_penalty_alone_cannot_supply_independent_wellbeing_evidence(self):
        crime_only = audit(crime_rate=41, wellbeing={"Crime": -5})
        combined = audit(crime_rate=41, wellbeing={"Crime": -5, "Mail": -1})
        self.assertNotIn("LOW_WELLBEING_CRIME_LINK", {i["code"] for i in crime_only["issues"]})
        issue, = [i for i in combined["issues"] if i["code"] == "LOW_WELLBEING_CRIME_LINK"]
        self.assertEqual(issue["entities"], {"crime_rate": 41.0, "non_crime_wellbeing_score": 1.0})
        self.assertIn("同时观测", issue["detail"])

    def test_depletion_uses_valid_measures_and_preserves_real_zero(self):
        result = audit(resources={
            "ore": {"remaining_pct": "unknown"},
            "oil": {"remaining_units": 0, "total_units": 50},
            "coal": {"remaining_pct": 20, "depletion_rate_pct_per_period": "1e-310"},
        })
        summary = result["summary"]["resources"]
        self.assertNotIn("ore", summary)
        self.assertEqual(summary["oil"]["remaining_pct"], 0.0)
        self.assertIsNone(summary["oil"]["depletion_rate_pct_per_period"])
        self.assertIsNone(summary["coal"]["periods_left"])
        depletion_issues = [i for i in result["issues"] if i["code"] == "NONRENEWABLE_DEPLETION_WARNING"]
        self.assertEqual([i["severity"] for i in depletion_issues], ["critical", "medium"])

    def test_unbound_residential_log_cannot_trigger_source_snapshot_population_alert(self):
        source = json.loads(SOURCE_FIXTURE.read_text(encoding="utf-8"))
        source["save_id"] = "current-save"
        source["revision"] = 5
        with tempfile.TemporaryDirectory() as temp:
            city_log = Path(temp) / "city-log.md"
            city_log.write_text("- save_id=other-save revision=2 新增住宅：500000 套\n", encoding="utf-8")
            aligned = audit_city_systems.audit(source, mode="unlimited", city_log=city_log)
            legacy = audit_city_systems.audit({"city": {"population": 1000}}, mode="unlimited", city_log=city_log)
        summary = aligned["summary"]["demographics"]
        self.assertEqual(summary["moving_wave_status"], UNOBSERVABLE)
        self.assertIsNone(summary["last_residential_added"])
        self.assertIsNone(summary["max_residential_added"])
        self.assertNotIn("MOVING_WAVE_RISK", {i["code"] for i in aligned["issues"]})
        self.assertIn("MOVING_WAVE_RISK", {i["code"] for i in legacy["issues"]})


if __name__ == "__main__":
    unittest.main()
