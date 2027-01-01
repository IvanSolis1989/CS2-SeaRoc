"""Full and utility audit coverage of actual electricity underdelivery."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import city_facts
from healthy_fixture import build_healthy_snapshot
import run_audit


class AuditLifelineContractTests(unittest.TestCase):
    def setUp(self):
        self.data = build_healthy_snapshot()
        electricity = self.data["services"]["electricity"]
        # 桥返回游戏原始刻度，游戏界面按 10000 = 1 MW 显示。
        electricity.update(production=1_000_000, consumption=800_000, fulfilledConsumption=400_000)
        electricity["import"] = 400_000
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def audit(self, suite):
        identity = {"save_id": "lifeline", "run_id": "power-shortfall", "synthetic": True, "revision": 1}
        return run_audit.run(data=dict(self.data, **identity), suite=suite, mode_arg="unlimited",
                             state_profile=self.root / "profile.json", timeseries=self.root / "empty.jsonl",
                             out_dir=self.root / "audit", **identity)

    def electricity_alerts(self, result):
        return [step for step, entry in result["steps"].items()
                for finding in entry.get("health_findings", {}).get("critical", [])
                if finding["code"] == "UTILITY_ELECTRICITY_CRITICAL"]

    def test_full_counts_one_shortfall_and_retains_system_measurements(self):
        result = self.audit("full")
        self.assertEqual(self.electricity_alerts(result), ["city_growth"])
        self.assertEqual(result["non_forecast_critical"], 1)
        self.assertFalse(result["city_health_ok"])
        self.assertFalse(result["build_allowed"])
        systems_detail = json.loads(Path(result["steps"]["city_systems"]["output"]).read_text(encoding="utf-8"))
        supply = systems_detail["summary"]["electricity"]["current_supply"]
        self.assertEqual((supply["demand"], supply["fulfilled"], supply["import"]), (80, 40, 40))

    def test_utility_audit_reports_shortfall_without_growth_step(self):
        result = self.audit("utility")
        self.assertEqual(self.electricity_alerts(result), ["city_systems"])
        self.assertFalse(result["steps"]["city_systems"]["health_ok"])
        self.assertFalse(result["city_health_ok"])

    def test_systems_retains_shortfall_when_growth_fails(self):
        with patch.object(run_audit.city_growth_check, "check", side_effect=RuntimeError("growth unavailable")):
            result = self.audit("full")
        self.assertEqual(result["steps"]["city_growth"]["status"], "ERROR")
        self.assertEqual(self.electricity_alerts(result), ["city_systems"])
        self.assertFalse(result["steps"]["city_systems"]["health_ok"])

    def test_flooded_buildings_are_listed_whether_damaged_or_lost(self):
        def icon(kind: str, x: float) -> dict:
            return {"type": kind, "location": {"x": x, "y": 385.2, "z": 1484.2}, "target": {"index": 1, "version": 1, "prefab": "WaterPumpingStation01"}}
        data = {"notifications": {"total": 2, "returned": 2, "notifications": [icon("Water Damage", 478.6), icon("Water Destroyed", 484.6)]}}
        self.assertEqual(run_audit._water_damage(data), [
            {"prefab": "WaterPumpingStation01", "at": (478.6, 1484.2), "state": "受损"},
            {"prefab": "WaterPumpingStation01", "at": (484.6, 1484.2), "state": "已毁"}])

    def test_every_power_bottleneck_is_located_even_when_the_icon_list_is_cut(self):
        # 通知只给 500 条，瓶颈图标一条都没轮到；线段清单另有全量。
        line, road = {"index": 65856, "version": 19}, {"index": 240191, "version": 1}
        edges = {"count": 2, "items": {"totalMatches": 2, "returned": 2, "truncated": False, "items": [
            {"entity": line, "prefab": "High-voltage Line", "position": {"x": 4874.7, "y": 365.8, "z": -262.6}},
            {"entity": road, "prefab": "Medium Road", "position": {"x": -28.4, "y": 504.6, "z": 4769.2}}]}}
        data = {"city_facts": {"schemaVersion": city_facts.SCHEMA_VERSION,
                               "sections": {"electricity": {"ok": True, "data": {"bottleneckEdges": edges}}}}}
        data["notifications"] = {"total": 8116, "returned": 0, "notifications": [],
                                 "countsByType": {"Electricity Bottleneck Notification": 3}}
        start, end = {"x": 4840.0, "z": -262.6}, {"x": 4909.5, "z": -262.6}
        data["roads"] = {"roads": [{"entity": line, "prefab": "High-voltage Line", "start": start, "end": end, "length": 69.5}]}
        self.assertEqual(run_audit._power_bottlenecks(data), {"icons": 3, "count": 2, "segments": [
            {"entity": line, "prefab": "High-voltage Line", "middle": (4874.7, -262.6), "start": start, "end": end, "length": 69.5},
            {"entity": road, "prefab": "Medium Road", "middle": (-28.4, 4769.2), "start": None, "end": None, "length": None}]})
        del data["city_facts"]
        self.assertIsNone(run_audit._power_bottlenecks(data))


if __name__ == "__main__":
    unittest.main()
