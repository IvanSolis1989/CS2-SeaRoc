"""Check source projection boundaries for production and transport."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import source_contract as sc


class SourceProjectionScopeTest(unittest.TestCase):
    def test_only_verified_tradable_deficits_form_import_proxy(self):
        resources = [
            {"resource": "Goods", "tradable": True, "consumption": 100, "balance": -60,
             "importExport": -15},
            {"resource": "Software", "tradable": False, "consumption": 100, "balance": -100},
            {"resource": "Unknown", "consumption": 100, "balance": -100},
            {"resource": "Invalid flag", "tradable": 1, "consumption": 100, "balance": -100},
            {"resource": "Invalid consumption", "tradable": True, "consumption": True, "balance": -1},
            {"resource": "Infinite balance", "tradable": True, "consumption": 100, "balance": -float("inf")},
            {"resource": "Infinite consumption", "tradable": True, "consumption": float("inf"), "balance": -1},
            {"resource": "Unknown balance", "tradable": True, "consumption": 100},
            {"resource": "Surplus", "tradable": True, "consumption": 100, "balance": 1},
        ]
        view = sc.normalize_snapshot({"schema_version": 2, "production": {"resources": resources}})

        self.assertEqual(view["production_resources"], resources)
        self.assertEqual(view["supply_chain"]["imports"], [{
            "resource": "Goods", "import_share": 0.6, "local_share": 0.4,
            "basis": "deficit_proxy_from_balance_over_consumption",
        }])
        self.assertEqual(view["micro"]["import_dependence_pct"], 60.0)

    def test_transit_flags_survive_projection_and_cargo_only_stops_are_not_passenger_facilities(self):
        def stop(kind, **flags):
            return {"type": kind, "position": {"x": 1, "z": 2}, **flags}

        view = sc.normalize_snapshot({
            "schema_version": 2,
            "transit_stops": {"stops": [
                stop("tram", passenger=False, cargo=True, active=False),
                stop("metro", passenger=True, cargo=True, active=True),
                stop("metro", cargo=True),
                stop("bus"),
                stop("bus", passenger="false", cargo=1, active="false"),
            ]},
            "transit_lines": {"lines": [
                {"name": "Inactive", "active": False, "isCargo": True},
                {"name": "Active", "active": True, "isCargo": False},
                {"name": "Unknown", "active": "false", "isCargo": 1},
            ]},
        })

        cargo, mixed, _, old, invalid = view["stops"]
        self.assertIs(cargo["passenger"], False)
        self.assertIs(cargo["cargo"], True)
        self.assertIs(cargo["active"], False)
        self.assertIs(mixed["passenger"], True)
        self.assertIs(mixed["cargo"], True)
        self.assertIs(mixed["active"], True)
        for key in ("passenger", "cargo", "active"):
            self.assertNotIn(key, old)
            self.assertNotIn(key, invalid)
        self.assertEqual(
            [(facility["id"], facility["type"]) for facility in view["facilities"]],
            [("stop1", "metro"), ("stop3", "bus_stop"), ("stop4", "bus_stop")],
        )
        inactive, active, unknown = view["lines"]
        self.assertIs(inactive["active"], False)
        self.assertIs(inactive["isCargo"], True)
        self.assertIs(active["active"], True)
        self.assertIs(active["isCargo"], False)
        self.assertIsNone(unknown.get("active"))
        self.assertIsNone(unknown.get("isCargo"))

    def test_legacy_field_values_pass_through(self):
        stops = [{"id": "manual", "type": "bus", "passenger": False}]
        lines = [{"id": "manual", "active": False}]
        imports = [{"resource": "Goods", "import_share": 0.6}]
        view = sc.normalize_snapshot({
            "schema_version": 1, "stops": stops, "lines": lines, "supply_chain": {"imports": imports},
        })

        self.assertEqual(view["stops"], stops)
        self.assertEqual(view["lines"], lines)
        self.assertEqual(view["supply_chain"]["imports"], imports)

    def test_an_empty_map_lists_stocked_resources_but_has_no_economy_blind_spots(self):
        def reasons(*rows, population=0, count=None):
            data = {"city_overview": {"population": population, "populationWithMoveIn": population},
                    "production": {"count": len(rows) if count is None else count, "resources": list(rows)}}
            return sc.not_applicable_metrics(data)

        stock = {"resource": "Wood", "production": 0, "consumption": 0, "balance": 0}
        idle = reasons(stock, {**stock, "resource": "Grain"})
        for metric in ("company_rent_profit_complaints", "freight_flow_paths", "import_dependence_exact_share"):
            self.assertIn(metric, idle)
        for label, kept in (("有产量", reasons(stock, {**stock, "production": 5})),
                            ("有消费", reasons({**stock, "consumption": 5})),
                            ("缺字段", reasons({"resource": "Wood", "production": 0})),
                            ("清单不全", reasons(stock, count=4)),
                            ("有居民", reasons(stock, population=10))):
            with self.subTest(label):
                self.assertNotIn("company_rent_profit_complaints", kept)

    def test_traffic_hint_sends_people_to_the_junction_review_sheet(self):
        metric = sc.observability_for(["traffic_v_c_queue_lanes_speed"])[0]
        self.assertEqual(metric["status"], sc.UNOBSERVABLE)
        self.assertIn("游戏里没有通行能力和 v/c", metric["manual_check_hint"])
        self.assertIn("junction_review.py", metric["manual_check_hint"])


if __name__ == "__main__":
    unittest.main()
