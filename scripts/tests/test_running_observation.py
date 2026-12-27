import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_guard
import running_observation as monitor


TARGET = {"index": 420, "version": 3}


def state(frame, *, generation=3, edits=8, paused=False):
    return {"cityLoaded": True, "isLoading": False, "cityName": "Test Harbour",
            "session": {"sessionGuid": "548fbac1-024d-4fd9-987c-66cb2f946bda", "loadGeneration": generation,
                        "loadedFrameIndex": 20, "editsSinceCheckpoint": edits},
            "simulation": {"frameIndex": frame, "paused": paused, "selectedSpeed": 4,
                           "effectiveSpeed": 0 if paused else 4, "forcedPause": "popup" if paused else None}}


def facts(frame, *, driving=25):
    return {"schemaVersion": 1, "gameVersion": "1.7.0f1", "bridgeVersion": "0.9.0-searoc.13",
            "cityName": "Test Harbour", "frameIndex": frame, "stalenessWarning": None, "framesSinceLoad": 2400,
            "sections": {
                "traffic": {"ok": True, "data": {"drivingVehicles": driving, "stoppedVehicles": 0, "roadsWithQueue": 0,
                                                 "longestQueueMeters": 0, "flowPercentByPeriod": {
                                                     "h0": 80, "h6": 73.2, "h12": 67, "h18": 71}}},
                "climate": {"ok": True, "data": {"temperature": -9.2, "precipitation": 0, "cloudiness": 0.9,
                                                 "season": "Winter", "windGrid": ["large payload"],
                                                 "prevailingWind": {"x": 1, "z": 0, "speed": 1, "towardDegrees": 90},
                                                 "averageSurfaceWind": {"x": 0, "z": 0, "speed": 0, "towardDegrees": None}}},
                "population": {"ok": True, "data": {"population": 1000, "movedIn": 3, "movedAway": 0}},
                "electricity": {"ok": True, "data": {"production": 1230000, "consumption": 1000000,
                                                      "fulfilledConsumption": 1000000, "unitsPerMegawatt": 10000,
                                                      "buildingsWithoutPower": 0}},
                "water": {"ok": True, "data": {"freshCapacity": 42000, "freshConsumption": 12000,
                                                "freshFulfilledConsumption": 12000, "sewageCapacity": 27000,
                                                "sewageConsumption": 11000, "sewageFulfilledConsumption": 11000,
                                                "buildingsWithoutWater": 0, "buildingsWithSewageBackup": 0}},
            }}


def tools_packet():
    return {"activeTool": "DefaultToolSystem",
            "tools": [{"tool": name, "stage": "Idle", "active": False} for name in monitor.TOOLS],
            "residue": {"temp": 0, "errorMarkers": 0, "definitions": 287},
            "hubPreviewCleanupPending": False, "hubPreviewCleanupNeedsReload": False}


class Replay:
    def __init__(self, first=100, last=110):
        self.states = [state(first), state(last)]
        self.packets = {"/city/facts": facts((first + last) // 2),
                        "/city/vehicles": {"area": None, "deadlocks": {"count": 1, "items": ["full trail"]}},
                        "/build/tools/status": tools_packet(),
                        "/city/traffic-routes": {"target": TARGET, "kind": "road", "matched": 3, "travelersScanned": 60,
                                                 "onItNow": 1, "totals": {"passing": {"count": 3, "byKind": {
                                                     "pedestrian": 2, "personalCar": 1}}}}}
        self.calls = []

    def fetch(self, path, params):
        self.calls.append((path, params))
        if path == "/state":
            return copy.deepcopy(self.states.pop(0))
        packet = self.packets[path]
        if isinstance(packet, Exception):
            raise packet
        return copy.deepcopy(packet)


class RunningObservationTests(unittest.TestCase):
    def test_running_native_and_bounded_legacy_evidence_are_kept_distinct(self):
        bridge = Replay()
        report = monitor.observe(target=TARGET, fetch=bridge.fetch)
        self.assertEqual(report["status"], "OBSERVED")
        self.assertFalse(report["admission_evidence"])
        self.assertEqual(report["window"]["start"]["effective_speed"], 4)
        self.assertEqual(report["window"]["end"]["frame"], 110)
        self.assertEqual(bridge.calls, [
            ("/state", {}), ("/city/facts", {"sections": "climate,traffic,population,electricity,water", "lists": "false"}),
            ("/city/vehicles", {"limit": 1}), ("/build/tools/status", {}), ("/city/traffic-routes", {**TARGET, "limit": 1}),
            ("/state", {}),
        ])
        data = report["observations"]
        self.assertEqual(data["water"]["source"]["frame"], 105)
        self.assertEqual(data["water"]["metrics"]["buildingsWithoutWater"], 0)
        self.assertEqual(data["deadlocks"]["source"]["frame_interval"], [100, 110])
        self.assertIsNone(data["deadlocks"]["source"]["frame"])
        self.assertEqual(data["deadlocks"]["metrics"]["count"], 1)
        self.assertEqual(data["people"]["metrics"]["movedIn"], 3)
        self.assertEqual(data["trips"]["metrics"]["passing_pedestrian"], 2)
        self.assertEqual(data["tools"]["metrics"]["definitions"], 287)
        self.assertEqual(data["weather"]["metrics"]["temperature"], -9.2)
        self.assertNotIn("windGrid", json.dumps(report))
        self.assertNotIn("full trail", json.dumps(report))

    def test_explicit_read_only_guard_integration_and_no_lock_or_write(self):
        bridge = Replay()
        def transport(method, path, **kwargs):
            from urllib.parse import parse_qsl, urlsplit
            self.assertEqual(method, "GET")
            self.assertEqual(kwargs["role"], "snapshot-analyst")
            self.assertNotIn("lock_token", kwargs)
            self.assertEqual(bridge_guard.authorize_request(method, path, role=kwargs["role"])["authorization"],
                             "read_only_get")
            url = urlsplit(path)
            return {"body": json.dumps(bridge.fetch(url.path, dict(parse_qsl(url.query))))}

        with patch.object(bridge_guard, "guarded_request", side_effect=transport) as guard:
            report = monitor.observe(target=TARGET)
        self.assertEqual(report["status"], "OBSERVED")
        self.assertEqual(guard.call_count, 6)

    def test_loaded_scene_changes_reject_aggregated_values(self):
        for final, issue in (
            (state(110, generation=4), "CITY_OR_SESSION_CHANGED"),
            (state(110, edits=9), "BRIDGE_EDITS_CHANGED"),
            (state(99), "FRAME_REGRESSED"),
            ({**state(110), "isLoading": True}, "END_STATE_UNVERIFIED"),
            ({**state(110), "session": {}}, "END_STATE_UNVERIFIED"),
        ):
            with self.subTest(issue=issue):
                bridge = Replay()
                bridge.states[1] = final
                report = monitor.observe(fetch=bridge.fetch)
                self.assertEqual(report["issue"], issue)
                self.assertEqual(report["observations"], {})
                self.assertEqual(bridge.calls[-1], ("/state", {}))

    def test_unknown_start_does_not_read_other_sources(self):
        bridge = Replay()
        bridge.states[0]["session"]["editsSinceCheckpoint"] = False
        report = monitor.observe(fetch=bridge.fetch)
        self.assertEqual(report["issue"], "START_STATE_UNVERIFIED")
        self.assertEqual(bridge.calls, [("/state", {})])

    def test_independent_packet_and_section_failures_preserve_known_values(self):
        bridge = Replay()
        bridge.packets["/city/vehicles"] = bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "fake")
        bridge.packets["/city/facts"]["sections"]["climate"] = {"ok": False, "error": "Native data absent"}
        bridge.packets["/city/facts"]["sections"]["electricity"] = {"ok": True, "data": None}
        bridge.packets["/city/facts"]["sections"]["water"]["data"]["buildingsWithSewageBackup"] = False
        report = monitor.observe(fetch=bridge.fetch)
        self.assertEqual(report["status"], "PARTIAL")
        data = report["observations"]
        self.assertEqual(data["deadlocks"]["issue"], "BRIDGE_TIMEOUT")
        self.assertIsNone(data["deadlocks"]["metrics"]["count"])
        self.assertEqual(data["weather"]["native_error"], "Native data absent")
        self.assertIsNone(data["electricity"]["metrics"]["buildingsWithoutPower"])
        self.assertIsNone(data["water"]["metrics"]["buildingsWithSewageBackup"])
        self.assertEqual(data["water"]["metrics"]["buildingsWithoutWater"], 0)
        self.assertEqual(data["tools"]["metrics"]["definitions"], 287)

    def test_stale_or_mistimed_facts_never_promote_zero(self):
        for field, value, issue in (
            ("stalenessWarning", "Only 100 frames", "FACTS_STALE_OR_FRESHNESS_UNKNOWN"),
            ("frameIndex", 111, "SOURCE_FRAME_OUTSIDE_WINDOW"),
            ("cityName", "Another city", "SOURCE_CITY_MISMATCH"),
        ):
            with self.subTest(field=field):
                bridge = Replay()
                bridge.packets["/city/facts"][field] = value
                data = monitor.observe(fetch=bridge.fetch)["observations"]
                self.assertEqual(data["water"]["issue"], issue)
                self.assertIsNone(data["water"]["metrics"]["buildingsWithoutWater"])
                self.assertEqual(data["deadlocks"]["metrics"]["count"], 1)

    def test_trip_breakdown_requires_bound_entity_and_conserved_counts(self):
        for invalid in ({"target": {**TARGET, "version": 2}}, {"matched": 4}, {"onItNow": 4},
                        {"matched": 0, "onItNow": 0, "totals": {"other": {"count": 9}}}):
            with self.subTest(invalid=invalid):
                bridge = Replay()
                bridge.packets["/city/traffic-routes"].update(invalid)
                data = monitor.observe(target=TARGET, fetch=bridge.fetch)["observations"]
                self.assertEqual(data["trips"]["status"], "UNAVAILABLE")
                self.assertIsNone(data["trips"]["metrics"]["matched"])
        bridge = Replay()
        bridge.packets["/city/traffic-routes"].update(kind="building", onItNow=None, matched=0, totals={})
        trips = monitor.observe(target=TARGET, fetch=bridge.fetch)["observations"]["trips"]
        self.assertEqual(trips["status"], "OBSERVED")
        self.assertEqual(trips["metrics"]["inbound_pedestrian"], 0)
        self.assertEqual(trips["metrics"]["outbound_pedestrian"], 0)

    def test_selected_section_statically_limits_requests_and_observes_popup_without_control(self):
        bridge = Replay(last=100)
        bridge.states[:] = [state(100, paused=True), state(100, paused=True)]
        report = monitor.observe(sections=("tools",), fetch=bridge.fetch)
        self.assertEqual(bridge.calls, [("/state", {}), ("/build/tools/status", {}), ("/state", {})])
        self.assertEqual(report["window"]["end"]["forced_pause"], "popup")
        self.assertEqual(report["observations"]["tools"]["status"], "OBSERVED")

    def test_incomplete_tool_roster_keeps_known_stages_and_residue_but_reports_partial(self):
        full = tools_packet()["tools"]
        for rows in (full[:1], [full[0], *full[:3]],
                     [{key: value for key, value in full[0].items() if key != "active"}, *full[1:]]):
            with self.subTest(rows=rows):
                bridge = Replay()
                bridge.packets["/build/tools/status"]["tools"] = rows
                report = monitor.observe(sections=("tools",), fetch=bridge.fetch)
                tools = report["observations"]["tools"]
                self.assertEqual(report["status"], "PARTIAL")
                self.assertEqual(tools["status"], "PARTIAL")
                self.assertEqual(tools["issue"], "TOOL_LIST_INCOMPLETE")
                self.assertIn("tools", tools["unknown_fields"])
                self.assertEqual(tools["metrics"]["tools"][0]["stage"], "Idle")
                self.assertIs(tools["metrics"]["tools"][0]["active"], rows[0].get("active"))
                self.assertEqual(tools["metrics"]["definitions"], 287)

    def test_multiple_prior_windows_compare_only_same_edit_and_nonoverlapping_frames(self):
        first = Replay(first=100, last=110)
        second = Replay(first=120, last=130)
        last = Replay(first=140, last=150)
        last.packets["/city/facts"]["sections"]["traffic"]["data"]["drivingVehicles"] = 30
        one = monitor.observe(fetch=first.fetch)
        two = monitor.observe(fetch=second.fetch)
        competing = copy.deepcopy(two)
        competing["window"]["start"]["identity"]["editsSinceCheckpoint"] = 7
        competing["window"]["end"]["identity"]["editsSinceCheckpoint"] = 7
        same_frame = copy.deepcopy(two)
        same_frame["window"]["end"]["frame"] = 140
        invalid = {"kind": monitor.KIND, "status": "OBSERVED", "window": {"start": {"frame": 1}, "end": {"frame": 2}}}
        report = monitor.observe(previous=(one, two, competing, same_frame, invalid), fetch=last.fetch)
        self.assertEqual([c["status"] for c in report["comparisons"]],
                         ["COMPARED", "COMPARED", "SEPARATE_OBSERVATION_WINDOW", "SEPARATE_OBSERVATION_WINDOW",
                          "PRIOR_OBSERVATION_UNVERIFIED"])
        traffic = report["comparisons"][0]["deltas"]["traffic"]
        self.assertEqual(traffic["metrics"]["drivingVehicles"], 5)
        self.assertEqual((traffic["previous_frame"], traffic["current_frame"]), (105, 145))
        self.assertIsNone(report["comparisons"][1]["deltas"]["tools"]["previous_frame"])

    def test_prior_source_clock_must_match_its_report_window(self):
        prior = monitor.observe(fetch=Replay().fetch)
        invalid_clocks = ({"frame": 555}, {"frame": None}, {"frame_interval": [100, 120]},
                          {"frame_interval": [100, 109]}, {"frame_interval": [100.0, 110]})
        for invalid in invalid_clocks:
            with self.subTest(invalid=invalid):
                edited = copy.deepcopy(prior)
                edited["observations"]["traffic"]["source"].update(invalid)
                report = monitor.observe(previous=(edited,), fetch=Replay(first=120, last=130).fetch)
                comparison = report["comparisons"][0]
                self.assertEqual(comparison["status"], "PARTIAL")
                self.assertEqual(comparison["unverified_sources"], ["traffic"])
                self.assertNotIn("traffic", comparison["deltas"])
                self.assertIn("water", comparison["deltas"])

        bad_legacy = monitor.observe(fetch=Replay().fetch)
        bad_legacy["observations"]["tools"]["source"]["frame_interval"] = [110, 100]
        report = monitor.observe(previous=(bad_legacy,), fetch=Replay(first=120, last=130).fetch)
        self.assertEqual(report["comparisons"][0]["status"], "PARTIAL")
        self.assertEqual(report["comparisons"][0]["unverified_sources"], ["tools"])

    def test_unversioned_reports_keep_observations_but_never_compare(self):
        prior = monitor.observe(sections=("tools",), fetch=Replay().fetch)
        report = monitor.observe(sections=("tools",), previous=(prior,), fetch=Replay(first=120, last=130).fetch)
        self.assertEqual(prior["source_versions"], [None, None])
        self.assertEqual(report["source_versions"], [None, None])
        self.assertEqual(report["observations"]["tools"]["metrics"]["definitions"], 287)
        self.assertEqual(report["comparisons"][0]["status"], "SOURCE_VERSIONS_UNVERIFIED")

        native = monitor.observe(fetch=Replay().fetch)
        bad_prior = {**native, "source_versions": [native["source_versions"][0], None]}
        report = monitor.observe(previous=(native, prior, bad_prior), fetch=Replay(first=120, last=130).fetch)
        self.assertEqual([comparison["status"] for comparison in report["comparisons"]],
                         ["COMPARED", "SOURCE_VERSIONS_UNVERIFIED", "SOURCE_VERSIONS_UNVERIFIED"])
        self.assertEqual(report["comparisons"][0]["deltas"]["tools"]["metrics"]["definitions"], 0)

    def test_interval_only_endpoints_never_accept_a_precise_frame(self):
        bridge = Replay()
        for path in ("/city/vehicles", "/build/tools/status", "/city/traffic-routes"):
            bridge.packets[path]["frameIndex"] = 105
        prior = monitor.observe(target=TARGET, fetch=bridge.fetch)
        self.assertEqual(prior["observations"]["traffic"]["source"]["frame"], 105)
        names = ("deadlocks", "tools", "trips")
        for name in names:
            source = prior["observations"][name]["source"]
            self.assertIsNone(source["frame"])
            self.assertEqual(source["frame_interval"], [100, 110])
            source["frame"] = 105

        report = monitor.observe(target=TARGET, previous=(prior,), fetch=Replay(first=120, last=130).fetch)
        comparison = report["comparisons"][0]
        self.assertEqual(comparison["status"], "PARTIAL")
        self.assertEqual(comparison["unverified_sources"], list(names))
        self.assertFalse(comparison["deltas"].keys() & set(names))
        self.assertEqual(comparison["deltas"]["traffic"]["previous_frame"], 105)


if __name__ == "__main__":
    unittest.main()
