"""Keep observed city incidents separate from the approved facility frontage."""

import unittest

import test_road_utility_evidence as utility_fixture

import order_scope as scope


def entity(index, version=1):
    return {"index": index, "version": version}


class FacilityIncidentScopeTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "cityName": "Fixture", "cityLoaded": True, "isLoading": False,
            "simulation": {"paused": True, "frameIndex": 26343111, "selectedSpeed": 0, "effectiveSpeed": 0,
                           "forcedPause": None, "forcedPauseKnown": True, "autoPauseTargetFrame": 0},
            "session": {"sessionGuid": "save-test", "loadGeneration": 2, "instigatorGuid": "bridge-test",
                        "loadedFrameIndex": 26340804, "editsSinceCheckpoint": 0},
        }
        self.scene = scope.local._scene(self.state)
        self.vehicles = {"area": None, "deadlocks": {"count": 1, "items": [
            {"vehiclesInLoop": 2, "vehiclesQueued": 2,
             "locations": [{"kind": "road", "entity": entity(126972), "prefab": "Large Road",
                            "position": {"x": 980, "z": 240}}]},
        ]}}
        self.facts = {
            "schemaVersion": scope.city_facts.SCHEMA_VERSION, "gameVersion": "test-game",
            "bridgeVersion": scope.definition_evidence.BRIDGE_VERSION, "frameIndex": self.scene["frame"],
            "cityName": self.scene["city_name"], "simulationPaused": True, "stalenessWarning": None,
            "sections": {"water": {"ok": True, "data": {"buildingsWithoutWater": 0, "buildingsWithSewageBackup": 0}},
                         "electricity": {"ok": True, "data": {"buildingsWithoutPower": 0}}},
        }
        self.refs = {(42, 1), (10, 1), (11, 1)}
        self.read_paths = []

    def read_stops(self):
        def read(path, **params):
            self.read_paths.append(path)
            return {"/state": self.state, "/city/vehicles": self.vehicles, "/city/facts": self.facts}[path]

        return scope.read_facility_stop_lines(read, self.scene, self.refs)

    def test_distant_ring_and_city_outages_keep_the_native_counts(self):
        sections = self.facts["sections"]
        sections["water"]["data"].update(buildingsWithoutWater=2, buildingsWithSewageBackup=3)
        sections["electricity"]["data"]["buildingsWithoutPower"] = 4
        report = self.read_stops()
        self.assertEqual(report["citywide_stop_lines"],
                         {"deadlocks": 1, "no_water": 2, "no_power": 4, "sewage_backup": 3})
        self.assertEqual(report["stop_lines"], dict.fromkeys(scope.zp.STOP_KEYS))
        self.assertLessEqual(set(self.read_paths), {"/state", "/city/vehicles", "/city/facts"})

    def test_incomplete_city_roster_does_not_locate_the_other_rings_at_this_site(self):
        self.vehicles["deadlocks"]["count"] = 3
        report = self.read_stops()
        self.assertEqual(report["citywide_stop_lines"]["deadlocks"], 3)
        self.assertIsNone(report["stop_lines"]["deadlocks"])

    def test_ring_on_the_actual_frontage_stops_even_with_an_incomplete_city_roster(self):
        block = self.vehicles["deadlocks"]
        block["count"] = 3
        place = block["items"][0]["locations"][0]
        place.update(entity=entity(42), prefab="Small Road", position={"x": 0, "z": 0})
        with self.assertRaises(scope.ScopeRejected) as caught:
            self.read_stops()
        self.assertEqual(caught.exception.code, "STOP_LINE")
        self.assertEqual(caught.exception.reason["stop_lines"]["deadlocks"], 1)
        self.assertEqual(caught.exception.reason["citywide_stop_lines"]["deadlocks"], 3)
        self.assertEqual(caught.exception.reason["local_deadlock"], [place])

    def test_road_number_without_the_current_version_does_not_confirm_local_impact(self):
        place = self.vehicles["deadlocks"]["items"][0]["locations"][0]
        place.update(entity=entity(42, version=2), prefab="Small Road", position={"x": 0, "z": 0})
        report = self.read_stops()
        self.assertEqual(report["citywide_stop_lines"]["deadlocks"], 1)
        self.assertIsNone(report["stop_lines"]["deadlocks"])

    def test_missing_native_counts_remain_unknown(self):
        self.vehicles["deadlocks"] = {"items": []}
        del self.facts["sections"]["water"]["data"]["buildingsWithoutWater"]
        result = self.read_stops()
        self.assertIsNone(result["stop_lines"]["deadlocks"])
        self.assertIsNone(result["stop_lines"]["no_water"])
        self.assertNotEqual(result["local_deadlock_status"], "NO_REPORTED_LOOP")

    def test_scoped_native_read_finds_frontage_ring_omitted_from_citywide_sample(self):
        area = {"x": 5, "z": 5, "radius": 100}
        self.vehicles["deadlocks"]["count"] = 9
        local_place = {"entity": entity(42), "kind": "road"}

        def read(path, **params):
            if path == "/city/vehicles":
                if "radius" in params:
                    return {"area": area, "deadlocks": {"count": 1, "items": [{"locations": [local_place]}]}}
                return self.vehicles
            raise OSError("citywide outage report unavailable")

        with self.assertRaises(scope.ScopeRejected) as caught:
            scope.read_facility_stop_lines(read, self.scene, self.refs, area=area)
        self.assertEqual(caught.exception.code, "STOP_LINE")
        self.assertEqual(caught.exception.reason["local_deadlock"], [local_place])
        self.assertEqual(caught.exception.reason["citywide_stop_lines"]["deadlocks"], 9)
        self.assertIsNone(caught.exception.reason["citywide_stop_lines"]["no_water"])

    def test_an_adverse_native_frontage_half_still_blocks_each_service(self):
        for channel, flag in (("electricity", 16), ("water", 4), ("sewage", 8)):
            with self.subTest(channel=channel):
                network = utility_fixture._connected_network(channel)
                scope.local_admission.validate_connected_utility(network, channel)
                edge = network["startHalf"]["edge"]
                edge.update(adverse=True, flags=edge["flags"] | flag)
                with self.assertRaises(scope.local_admission.Denied) as caught:
                    scope.local_admission.validate_connected_utility(network, channel)
                self.assertEqual(caught.exception.code, "LOCAL_CONTINUITY_UNVERIFIED")


if __name__ == "__main__":
    unittest.main()
