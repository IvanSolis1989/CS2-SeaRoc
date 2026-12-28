"""Road Builder local JSON, lane/signal design and native fragment contracts."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import next_streets as streets


def config():
    return {
        "Type": "RoadConfig", "Version": 5, "OriginalID": "config-v1", "ID": "config-v2", "Name": "Test road",
        "SpeedLimit": 60, "Category": "Road",
        "Addons": "HasUndergroundWaterPipes, HasUndergroundElectricityCable, RequiresUpgradeForElectricity, TreesLeft",
        "Lanes": [
            {"Version": 5, "SectionPrefabName": "", "GroupPrefabName": streets.GROUP_PREFIX + "CarGroupPrefab",
             "GroupOptions": {"Lane Width": "3m", "Transport Option": "Transport", "Markings": ""}, "Invert": True},
            {"Version": 5, "SectionPrefabName": "", "GroupPrefabName": streets.GROUP_PREFIX + "SidewalkGroupPrefab",
             "GroupOptions": {"Width": "4.5m", "Parking": "B", "Decoration": "T"}, "Invert": False},
            {"Version": 5, "SectionPrefabName": "Unknown layout 99", "GroupPrefabName": "",
             "GroupOptions": {}, "Invert": False},
        ],
    }


def observation(design):
    return {**copy.deepcopy(design["junction"]), "scope_complete": True, "source": "manual",
            "source_ref": "synthetic-offline-evidence", "observed_frame": 1200}


class TestRoadBuilder(unittest.TestCase):
    def test_native_v5_group_fields_and_unresolved_section(self):
        road = streets.road_builder_config(config())
        self.assertEqual(road["original_id"], "config-v1")
        self.assertEqual(road["speed_limit_config"], 60)
        car, walk, unknown = road["slots"]
        self.assertEqual((car["requested_width_m"], car["use"], car["direction"]), (3, "transit", "backward"))
        self.assertEqual((walk["requested_width_m"], walk["parking"], walk["cycling"]), (4.5, False, True))
        self.assertIsNone(unknown["requested_width_m"])
        self.assertEqual(road["utility_configuration"], {
            "underground_water_pipes": True, "underground_electricity_cable": True,
            "electricity_requires_upgrade": True, "sewage_connectivity": None,
        })
        self.assertEqual(road["trees_config"], ["left"])
        self.assertFalse(road["zones_generated"])

    def test_directory_reports_wrong_type_duplicate_and_invalid_without_losing_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for filename, raw in (("a", config()), ("dup", config()), ("good", {**config(), "ID": "good"}),
                                  ("track", {"Type": "TrackConfig"}), ("invalid", {**config(), "Version": 6})):
                (root / f"{filename}.json").write_text(json.dumps(raw), encoding="utf-8")
            entries, errors, excluded = streets.read_catalogue(root)
        self.assertEqual([row["id"] for row in entries], ["good"])
        self.assertEqual(len(errors), 3)
        self.assertEqual(excluded, [{"file": "track.json", "type": "TrackConfig"}])

    def test_six_distinct_profiles_widths_and_native_prefab_evidence(self):
        cards = streets.catalogue(streets.PROFILES, [], {
            "Medium Road": {"name": "Medium Road", "network": {"width": 24}},
            "QuayMedium": {"name": "Other Road", "network": {"width": 24}},
        })
        self.assertEqual(len({row["name"] for row in cards}), 6)
        for row in cards:
            self.assertEqual(sum(slot["width_m"] for slot in row["slots_left_to_right"]), row["width_m"])
        self.assertEqual(cards[2]["native_alternative"]["reported_width_m"], 24)
        self.assertIsNone(cards[-1]["native_alternative"]["reported_width_m"])

    def test_match_uses_verified_width_and_order_without_guessing(self):
        road = streets.road_builder_config(config())
        design = {"width_m": 16, "surface": "asphalt", "slots_left_to_right": [
            {"use": "transit", "width_m": 3, "direction": "backward"},
            {"use": "sidewalk", "width_m": 4.5, "direction": "none"},
        ]}
        road["slots"].pop()
        self.assertEqual(streets.compare_config(design, road, {})["status"], "CONFIG_UNRESOLVED")
        current = {"name": road["id"], "network": {"width": 16}}
        self.assertEqual(streets.compare_config(design, road, current)["status"], "SECTION_COMPARISON_MATCH")
        road["slots"].reverse()
        self.assertEqual(streets.compare_config(design, road, current)["status"], "CONFIG_MISMATCH")


class TestJunctionAndUpgrade(unittest.TestCase):
    def test_demo_shows_protected_left_pedestrian_and_unobserved(self):
        report = streets.design_report(streets.demo_design(), None)
        traffic = report["junction_design"]
        self.assertIn(("NE", "left"), [(row["id"], row["turn"]) for row in traffic["traffic_lane_intent"]])
        self.assertEqual([row["id"] for row in traffic["pedestrian_intent"]], ["walkN"])
        self.assertEqual(traffic["phase_findings"], [])
        self.assertEqual(traffic["unserved_movements"], [])
        self.assertEqual(traffic["readback"]["status"], "UNOBSERVABLE_MANUAL_CHECK")

    def test_native_left_right_keeps_declared_road_orientation(self):
        segment = {"prefab": "Small Road", "from": [80, 8], "to": [40, 8], "y": [17, 18], "native": True}
        data = {"zones_off": [
            {"id": "westwards", "phase": 1, "side": "left", "include_upgrades": ["bikeLane"], "segments": [segment]},
            {"id": "other-road", "phase": 2, "side": "right",
             "segments": [{**segment, "from": [12, -8], "to": [12, 8]}]},
        ]}
        fragment = streets.design_report(data, None)["native_plan_fragment"]
        left, right = fragment["upgrades"]
        self.assertEqual((left["side"], right["side"]), ("left", "right"))
        self.assertEqual(left["segments"], [segment])
        self.assertEqual(left["upgrades"], ["zonesOff", "bikeLane"])
        self.assertTrue(streets.city_plan._is_segments(left["segments"]))
        data["zones_off"][0]["segments"] = [{**segment, "to": segment["from"]}]
        with self.assertRaisesRegex(ValueError, "existing-road"):
            streets.design_report(data, None)

    def test_conflicts_crossing_same_exit_and_unknown_path(self):
        design = streets.demo_design()
        junction = design["junction"]
        junction["phases"][0]["serves"] += ["EW", "WE", "NE"]
        junction["movements"][3].pop("path")
        report = streets.design_report(design, None)["junction_design"]
        self.assertEqual({row["reason"] for row in report["phase_findings"]},
                         {"PATH_CONFLICT", "SAME_EXIT_LANE", "PATH_UNVERIFIED"})
        self.assertEqual(report["paths_unverified"], ["WE"])

    def test_lane_uses_order_and_phase_membership_require_explicit_reference(self):
        design = streets.demo_design()
        design["junction"]["movements"][0]["to"]["lane"] = 2
        with self.assertRaisesRegex(ValueError, "unresolved outgoing"):
            streets.design_report(design, None)
        design = streets.demo_design()
        design["junction"]["phases"][0]["serves"].append("absent")
        with self.assertRaisesRegex(ValueError, "unresolved or repeated"):
            streets.design_report(design, None)

    def test_same_function_native_mod_exclusivity(self):
        design = streets.demo_design()
        junction = design["junction"]
        junction["mods"].append("TTE")
        with self.assertRaisesRegex(ValueError, "both own signals"):
            streets.design_report(design, None)
        junction["mods"].pop()
        junction["at"] = [0, 0]
        junction["native"] = {"id": "n1", "phase": 1, "mode": "lights"}
        with self.assertRaisesRegex(ValueError, "custom signals"):
            streets.design_report(design, None)
        junction["native"] = {"id": "n1", "phase": 1, "approaches": [{"bearing": 0, "ban": ["left"]}]}
        with self.assertRaisesRegex(ValueError, "Traffic both"):
            streets.design_report(design, None)
        junction["native"]["approaches"] = [{"bearing": 0, "crosswalk": "remove"}]
        with self.assertRaisesRegex(ValueError, "crossing in the design"):
            streets.design_report(design, None)
        junction["native"]["approaches"] = [{"bearing": 0, "crosswalk": "add"}]
        fragment = streets.design_report(design, None)["native_plan_fragment"]
        self.assertEqual(fragment["junctions"], [{**junction["native"], "at": [0, 0]}])

    def test_readback_semantic_match_diff_and_stale_road(self):
        design = streets.demo_design()
        actual = observation(design)
        actual["movements"][0]["id"] = "export-NS"
        actual["phases"][0]["serves"][0] = "export-NS"
        self.assertEqual(streets.design_report(design, actual)["junction_design"]["readback"]["status"], "DESIGN_MATCH")
        actual["phases"][0]["green_s"] += 4
        self.assertEqual(streets.design_report(design, actual)["junction_design"]["readback"]["status"], "DESIGN_DIFFERS")
        actual["approaches"][0]["road"] = "2:2"
        self.assertEqual(streets.design_report(design, actual)["junction_design"]["readback"]["status"],
                         "TOPOLOGY_CHANGED_OR_UNBOUND")
        actual = observation(design)
        actual["load_generation"] = True
        self.assertEqual(streets.design_report(design, actual)["junction_design"]["readback"]["status"],
                         "TOPOLOGY_CHANGED_OR_UNBOUND")
        actual = observation(design)
        actual["scope_complete"] = False
        self.assertEqual(streets.design_report(design, actual)["junction_design"]["readback"]["status"],
                         "UNOBSERVABLE_MANUAL_CHECK")

    def test_readback_compares_crosswalks_without_signal_phases(self):
        design = streets.demo_design()
        design["junction"]["phases"] = []
        actual = observation(design)
        actual["movements"][-1]["id"] = "independent-walk-id"
        def compare():
            return streets.design_report(design, actual)["junction_design"]["readback"]

        matched = compare()
        self.assertEqual(matched["status"], "DESIGN_MATCH")
        self.assertEqual(matched["crosswalk_missing"], [])
        self.assertEqual(matched["crosswalk_extra"], [])

        removed = actual["movements"].pop()
        missing = compare()
        self.assertEqual(missing["status"], "DESIGN_DIFFERS")
        self.assertEqual(missing["crosswalk_missing"], ["N"])
        self.assertEqual(missing["crosswalk_extra"], [])
        self.assertEqual(missing["traffic_missing"], [])
        self.assertFalse(missing["tle_phases_differ"])

        actual["movements"].extend([removed, {"id": "walk_s", "kind": "crosswalk", "approach": "S"}])
        extra = compare()
        self.assertEqual(extra["status"], "DESIGN_DIFFERS")
        self.assertEqual(extra["crosswalk_missing"], [])
        self.assertEqual(extra["crosswalk_extra"], ["S"])

        actual["scope_complete"] = False
        incomplete = compare()
        self.assertEqual(incomplete["status"], "UNOBSERVABLE_MANUAL_CHECK")
        self.assertNotIn("crosswalk_missing", incomplete)
        actual["scope_complete"] = True
        del actual["movements"]
        absent = compare()
        self.assertEqual(absent["status"], "UNOBSERVABLE_MANUAL_CHECK")
        self.assertNotIn("crosswalk_extra", absent)

    def test_cli_demo_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            cmd = [sys.executable, str(SCRIPTS / "next_streets.py"), "--demo", "--out", str(path)]
            result = subprocess.run(cmd, cwd=SCRIPTS.parent, capture_output=True, check=True)
            self.assertEqual(result.stdout, b"")
            before = path.read_bytes()
            self.assertEqual(len(json.loads(before)["profiles"]), 6)
            result = subprocess.run(cmd, cwd=SCRIPTS.parent, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
