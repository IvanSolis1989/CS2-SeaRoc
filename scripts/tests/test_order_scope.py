import copy
import math
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import order_scope as scope
import plan_executor as pe
from test_plan_executor import SLOT, ExecutorCase, FakeCity, now


WHO = {"save_id": "acceptance", "run_id": "current", "synthetic": False, "revision": 9}


def full():
    return {**WHO, "pipeline_ok": True, "identity_ok": True, "coverage_complete": True,
            "health_evaluated": True, "city_health_ok": True, "manual_clearance_ok": True,
            "needs_user_confirmation": False, "tia_admission_denied": False, "geometry_manual_review_required": False,
            "mode": "unlimited", "audit_scope": "full", "build_scope": "NORMAL", "health_blockers": [],
            "build_allowed": False, "build_blockers": [scope.BLIND, scope.ABNORMAL],
            "steps": {"city_systems": {"status": "OK", "ok": True}},
            "observability": [{"metric": "water_intake_sewage_flow", "status": scope.BLIND},
                              {"metric": "nonrenewable_remaining_depletion", "status": scope.BLIND},
                              {"metric": scope.TRAFFIC, "status": "MANUAL_ABNORMAL", "confirmed_by": "snapshot_reading"}]}


def entity(index, version=1):
    return {"index": index, "version": version}


def native_growable_overlap(manual=False):
    ref = entity(1942)
    prefab = "EU_ResidentialLow01_L2_2x5"
    position = {"x": 193, "y": 10, "z": 12}
    obj = {**ref, "prefab": prefab, "position": position, "building": True}
    original = {"entity": ref, "state": "EXISTING", "building": True, "owner": None, "ownerComponent": False,
                "prefab": {"entity": entity(300), "status": "OBSERVED", "name": prefab},
                "nativeFlags": {"temporary": False, "deleted": False, "hidden": False, "warning": True,
                                "override": True, "overridden": False, "error": False},
                "protection": {"buildingFlags": "None", "historicalBuilding": False, "signaturePrefab": False,
                               "spawnableBuildingPrefab": True, "placeableZonedBuildingPrefab": False,
                               "placeableZonedInstance": manual, "uniquePrefab": False, "uniqueInstance": False,
                               "nativeComponent": False, "projectProtection": "UNVERIFIED"}}

    def rows(items):
        return {"count": len(items), "detailLimit": 20, "truncated": False, "complete": True, "items": items}

    total = {"count": 1, "directWillDemolishCount": 1, "unknownTargetCount": 0,
             "missingTargetCount": 0, "staleTargetCount": 0, "nonExistingTargetCount": 0}
    impact = {"scope": "SAME_PREVIEW_NATIVE_TEMP_OVERRIDE_WARNING", "diagnosticOnly": True,
              "willHide": rows([original]), "modified": rows([]),
              "willDemolishBuildings": rows([{"original": copy.deepcopy(original), "willHideCount": 1, "modifiedCount": 0,
                                              "directWarningCount": 1, "directWarningTypes": {"OverlapExisting": 1}}]),
              "warnings": {**total, "detailLimit": 20, "truncated": False, "typeCountsComplete": True, "unknownTypeCount": 0,
                           "targetMatch": "EXACT_VERSIONED_NATIVE_WARNING_TARGET", "byType": {"OverlapExisting": total}}}
    preview = {"operation": "place_building", "preview": True, "applied": False, "verdict": "needs_approval",
               "errorCount": 0, "warningCount": 1, "willHide": 1, "coverage": {"gameValidated": True},
               "warnings": [{"type": "OverlapExisting", "entity": obj}], "unchanged": {"status": "PASS", "changed": []},
               "willDemolish": {"count": 1, "buildings": 1, "items": [obj], "truncated": False},
               "result": {"modified": 0, "deletedCount": 0, "deleted": [], "deletedTruncated": False},
               "buildingPreviewImpact": impact}
    return preview, {"entity": ref, "position": position, "prefab": prefab, "kind": "residential"}


def road(index, start, end):
    return {"road": entity(index), "startNode": start, "endNode": end}


def traffic_fixture(summary, alarm_index):
    snapshot = {"road_graph": {"roads": [road(100, 1, 2), road(101, 2, 3), road(102, 3, 4)],
                               "junctions": [{"node": entity(index)} for index in range(1, 5)]},
                "traffic": {"bottlenecks": {"count": 1, "items": [{"owner": entity(alarm_index)}]}},
                "vehicles": {"queueHeads": [], "deadlocks": {"count": 0, "items": []}},
                "state": {"session": {"sessionGuid": "native-id", "loadGeneration": 2, "loadedFrameIndex": 1},
                          "simulation": {"frameIndex": 158}}}
    summary.update(traffic_history={"acceptance|live": [{"frame": 158, "load": ["native-id", 2],
                   "jammed": [{"kind": "road", "entity": entity(alarm_index)}]}]},
                   traffic_readings={"bottlenecks": 1, "low_flow_queues": 0, "deadlocks": 0})
    return snapshot, {"route_nodes": [1, 2]}, {"frame": 158, "identity": {"sessionGuid": "native-id", "loadGeneration": 2}}


class ScopedAuditTests(unittest.TestCase):
    def test_15_pause_handoff_requires_fresh_unchanged_definition_samples(self):
        import definition_evidence

        state = {"cityName": "Fixture", "cityLoaded": True, "isLoading": False,
                 "simulation": {"paused": True, "frameIndex": 30, "selectedSpeed": 0, "effectiveSpeed": 0,
                                "forcedPause": None, "forcedPauseKnown": True, "autoPauseTargetFrame": 0},
                 "session": {"sessionGuid": "01234567-89ab-cdef-0123-456789abcdef", "loadGeneration": 2,
                             "editsSinceCheckpoint": 0}}
        baseline = {**state["session"], "frameIndex": 30, "count": 0, "sha256": "a" * 64, "definitionsSha256": "d" * 64}
        first = {"samplePhase": "cleanup", "updateSequence": 10, "activeTool": "DefaultToolSystem",
                 "tools": [{"tool": name, "stage": "Idle", "active": False} for name in definition_evidence.WATCHED_TOOLS],
                 "hubPreviewCleanupPending": False, "hubPreviewCleanupNeedsReload": False,
                 "residue": {"temp": 0, "errorMarkers": 0, "definitions": 0},
                 "definitionBaseline": {"schemaVersion": 1, "status": "OBSERVED", "scene": baseline,
                                        "activeUpdated": 0, "ownedRemaining": 0}}
        fresh = {**first, "updateSequence": 11}
        changed = {**fresh, "definitionBaseline": {**fresh["definitionBaseline"],
                                                     "scene": {**baseline, "definitionsSha256": "e" * 64}}}
        bridge = Mock()
        ping = {"ok": True, "version": definition_evidence.BRIDGE_VERSION, "capabilities": [definition_evidence.CAPABILITY]}

        def four_lines(_read, _scene, report):
            report["bridge_version"] = definition_evidence.BRIDGE_VERSION
            return True

        with patch.object(pe.local_traffic_observe, "_read_stop_lines", side_effect=four_lines):
            for last in (fresh, first, changed):
                with self.subTest(sequence=last["updateSequence"], baseline=last["definitionBaseline"]["scene"]["definitionsSha256"]):
                    bridge.reset_mock()
                    bridge.read.side_effect = [state, ping, first, last, state]
                    call = lambda: pe._require_safe_paused_scene(bridge, {"city_name": "Fixture"}, pe._paused_scene(state),
                                                               bridge_version=definition_evidence.BRIDGE_VERSION)
                    if last is fresh:
                        self.assertEqual(call(), (state, definition_evidence.BRIDGE_VERSION))
                    else:
                        with self.assertRaises(pe.Halt) as exc:
                            call()
                        self.assertEqual(exc.exception.code, "PAUSE_DEFINITIONS_UNVERIFIED")
                    self.assertEqual([args.kwargs for args in bridge.read.call_args_list if args.args[0] == "/build/tools/status"],
                                     [{"sample": "cleanup"}, {"sample": "cleanup"}])
            bridge.read.side_effect = [state, ping, first, fresh, state]
            self.assertEqual(pe._require_safe_paused_scene(bridge, {"city_name": "Fixture"}, pe._paused_scene(state)),
                             (state, definition_evidence.BRIDGE_VERSION))
            nonzero = {**first, "residue": {**first["residue"], "definitions": 3},
                       "definitionBaseline": {**first["definitionBaseline"], "status": "NONZERO_DEFAULT_RESTORE_UNVERIFIED",
                                              "scene": {**baseline, "count": 3}}}
            bridge.read.side_effect = [state, ping, nonzero]
            with self.assertRaises(pe.Halt) as unsafe:
                pe._require_safe_paused_scene(bridge, {"city_name": "Fixture"}, pe._paused_scene(state),
                                              bridge_version=definition_evidence.BRIDGE_VERSION)
            self.assertEqual(unsafe.exception.code, "TOOLS_BUSY")
            for changes, code in (({"forcedPause": "popup"}, "PAUSE_SCENE_CHANGED"),
                                  ({"forcedPauseKnown": False}, "PAUSE_OWNERSHIP_UNVERIFIED"),
                                  ({"autoPauseTargetFrame": 31}, "PAUSE_OWNERSHIP_UNVERIFIED")):
                with self.subTest(changes=changes):
                    interrupted = {**state, "simulation": {**state["simulation"], **changes}}
                    bridge.read.side_effect = [state, ping, first, fresh, interrupted]
                    with self.assertRaises(pe.Halt) as refusal:
                        pe._require_safe_paused_scene(bridge, {"city_name": "Fixture"}, pe._paused_scene(state),
                                                      bridge_version=definition_evidence.BRIDGE_VERSION)
                    self.assertEqual(refusal.exception.code, code)
                    self.assertEqual(bridge.read.call_args.args[0], "/state")

    def test_preserves_full_verdict_and_fails_closed_for_other_reasons(self):
        summary = full()
        before = copy.deepcopy(summary)
        report = scope._assessment(summary, WHO)
        self.assertEqual(report["retained_system_audits"], {"water_intake_sewage_flow": "city_systems"})
        self.assertEqual(report["independent_metrics"], ["nonrenewable_remaining_depletion"])
        self.assertEqual(summary, before)
        self.assertTrue(scope.zone_candidate(summary, WHO))
        self.assertFalse(scope.zone_candidate(summary, {**WHO, "run_id": "wrong"}))
        for change in ({"city_health_ok": False}, {"coverage_complete": False}, {"tia_admission_denied": True},
                       {"steps": {}}, {"build_blockers": [scope.BLIND, "OTHER"]}):
            with self.subTest(change=change):
                self.assertFalse(scope.zone_candidate({**summary, **change}, WHO))
        summary["observability"][0]["metric"] = "unrecognized_new_blind_spot"
        self.assertFalse(scope.zone_candidate(summary, WHO))

    def test_facility_preserves_citywide_red_and_missing_audit_without_requiring_detail(self):
        summary = full()
        health = ["NON_FORECAST_HEALTH_FAIL", "NON_FORECAST_CRITICAL", "FORECAST_BREACHED"]
        summary.update(city_health_ok=False, health_blockers=health, coverage_complete=False, manual_clearance_ok=False,
                       geometry_manual_review_required=True, forecast_health={"breached": 1})
        summary["build_blockers"].extend(["CITY_HEALTH_NOT_OK", *health, "MANUAL_ABNORMAL:company_rent_profit_complaints"])
        summary["steps"]["city_systems"] = {"ok": False, "health_findings": {"critical": [
            {"code": "EDUCATION_CAPACITY_OVERFLOW", "detail": "60059 / 45000"}]}}
        order = {**WHO, "snapshot_sha256": "a" * 64}
        with patch.object(scope, "load_json", side_effect=AssertionError("facility admission cannot read unrelated detail")):
            parking = scope._assessment(summary, order, scope="parking")
            self.assertEqual(parking["full_health_blockers"], health)
            self.assertEqual(parking["full_blockers"], summary["build_blockers"])
            self.assertEqual(parking["full_audit_steps"], summary["steps"])
            self.assertEqual(parking["outside_work_order_manual"], summary["observability"])
            self.assertEqual(scope._assessment(summary, order, scope="park")["full_health_blockers"], health)
            self.assertFalse(scope.zone_candidate(summary, order))
            self.assertEqual(scope._assessment({}, order, scope="parking")["full_audit_steps"], {})
            changed = scope.confirm_assessment_source({}, order, parking, parking=True)
            self.assertEqual(changed["audit_source_snapshot_sha256"], order["snapshot_sha256"])
            with self.assertRaises(scope.ScopeRejected):
                scope.confirm_assessment_source(summary, {**order, "snapshot_sha256": "b" * 64}, parking, parking=True)

    def test_compiled_facility_geometry_can_be_read_without_a_full_report(self):
        frozen = {**WHO, "state": {"simulation": {"frameIndex": 158}}}
        order = {**WHO, "snapshot_sha256": scope.city_plan._snapshot_sha256(frozen)}
        with patch.object(scope, "load_json", return_value=frozen) as read:
            self.assertIs(scope.facility_snapshot({}, order), frozen)
            self.assertEqual(Path(read.call_args.args[0]).name, "raw_current.json")
        with patch.object(scope, "load_json", return_value={**frozen, "run_id": "other"}):
            with self.assertRaises(scope.ScopeRejected):
                scope.facility_snapshot({}, order)

    def test_four_check_facility_uses_only_frontage_without_traffic_scoring(self):
        snapshot = {"road_graph": {"roads": [{**road(100, 1, 2), "partOfBuilding": False}],
                                   "junctions": [{"node": entity(1)}, {"node": entity(2)}]}}
        sheet = {"build_blockers": [scope.ABNORMAL, "FORECAST_BREACHED"]}
        reader = Mock()
        with patch.object(scope.pilot, "_live_graph", return_value={}) as graph, \
                patch.object(scope.pilot, "revalidate_live", side_effect=AssertionError("no traffic scoring")), \
                patch.object(scope, "_separate_traffic", side_effect=AssertionError("no full-city traffic roster")):
            proof, outside, keep = scope._facility_traffic(sheet, snapshot, {}, None, (100, 1), reader, {}, four_checks=True)
            self.assertEqual(proof["route_nodes"], [1, 2])
            self.assertEqual(outside, [])
            graph.assert_called_once_with(reader, snapshot, [1, 2], facility_topology=True)
            scope._confirm_park_traffic({**keep, "report": proof}, reader, {})
            self.assertEqual(graph.call_count, 2)

    def test_parallel_traffic_is_separated_by_real_connected_arms_and_version(self):
        summary = full()
        args = traffic_fixture(summary, 102)
        self.assertEqual(scope._separate_traffic(summary, *args), ["102:1"])
        args = traffic_fixture(summary, 101)
        with self.assertRaisesRegex(scope.ScopeRejected, "下游"):
            scope._separate_traffic(summary, *args)
        args = traffic_fixture(summary, 102)
        summary["traffic_history"]["acceptance|live"][0]["jammed"][0]["entity"]["version"] = 2
        with self.assertRaisesRegex(scope.ScopeRejected, "版本化"):
            scope._separate_traffic(summary, *args)
        args = traffic_fixture(summary, 102)
        args[0]["traffic"]["bottlenecks"]["count"] = 2
        with self.assertRaisesRegex(scope.ScopeRejected, "不完整"):
            scope._separate_traffic(summary, *args)

    def test_parking_samples_six_native_junctions_on_old_and_new_bridge(self):
        locations = {1: (-84, 0), 2: (84, 0), 3: (-176, 0), 4: (176, 0), 5: (-84, 88), 6: (84, 88),
                     7: (-264, 0), 8: (-176, 88), 9: (264, 0), 10: (176, 88), 11: (-84, 176), 12: (84, 176),
                     13: (-176, 88), 14: (176, 88)}
        links = [(1, 2), (1, 3), (2, 4), (1, 5), (2, 6), (3, 7), (3, 8), (4, 9), (4, 10), (5, 11), (6, 12), (5, 13), (6, 14)]
        positions = {i: {"x": x, "y": 0, "z": z} for i, (x, z) in locations.items()}
        roads = [{**road(100 + n, a, b), "start": positions[a], "end": positions[b],
                  "length": math.dist(locations[a], locations[b]), "volume": 8} for n, (a, b) in enumerate(links)]
        junctions = []
        for i, (x, z) in locations.items():
            arms = []
            for n, (a, b) in enumerate(links):
                if i not in (a, b):
                    continue
                dx, dz = locations[b if i == a else a]
                arms.append({"road": entity(100 + n), "end": "start" if i == a else "end",
                             "bearing": math.degrees(math.atan2(dx - x, dz - z)) % 360,
                             "lanesIn": 1, "lanesOut": 1, "turns": ["straight", "left", "right"], "ban": []})
            junctions.append({"node": entity(i), "position": positions[i], "partOfBuilding": False,
                              "roadsConnected": len(arms), "outsideConnection": False, "approaches": arms})
        graph = {"area": None, "roadsMatched": len(roads), "roads": roads, "junctions": junctions}
        site = SimpleNamespace(cells=[(-8, 8), (8, 24)], front=(0, 8))
        proof = scope._parking_traffic_scope(graph, site, (100, 1))
        self.assertEqual(proof["route_nodes"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(set(proof["intersections"].values()), {1, 2, 3, 4, 5, 6})
        extra, degree_two = scope._access_next_nodes(graph, (100, 1))
        self.assertEqual(extra, set(proof["intersections"]))
        self.assertEqual(degree_two, set())
        nodes, edges = scope.jr._index_graph(graph)

        def review(routed):
            return {"junctions": [{"node": nodes[i]["node"], "intersection_id": scope.jr.junction_id(positions[i]),
                                   "readings": [{"approaches": [{"road": arm["road"], "inbound_lanes": arm["lanesIn"]}
                                                                for arm in nodes[i]["approaches"]]}]} for i in routed]}

        with self.assertRaises(scope.pilot.PilotEvidenceError):
            scope.pilot._access(review([1, 2]), nodes, edges, {(100, 1)})
        scope.pilot._access(review(proof["route_nodes"]), nodes, edges, {(100, 1)})
        for index in (3, 4, 5, 6):
            for arm in nodes[index]["approaches"]:
                arm["ban"] = ["straight", "left", "right"]
        with self.assertRaises(scope.pilot.PilotEvidenceError):
            scope.pilot._access(review(proof["route_nodes"]), nodes, edges, {(100, 1)})

    def test_existing_remote_bottleneck_cannot_hide_a_missing_or_local_low_flow_queue(self):
        summary = full()
        args = traffic_fixture(summary, 102)
        snapshot = args[0]
        summary["traffic_readings"]["low_flow_queues"] = 1
        with self.assertRaisesRegex(scope.ScopeRejected, "复算"):
            scope._separate_traffic(summary, *args)
        local_road = snapshot["road_graph"]["roads"][1]
        local_road["flowPercent"] = 12
        snapshot["vehicles"]["queueHeads"] = [{"location": {"kind": "road", "entity": entity(101)}, "vehiclesQueued": 20}]
        with self.assertRaisesRegex(scope.ScopeRejected, "版本化"):
            scope._separate_traffic(summary, *args)
        summary["traffic_history"]["acceptance|live"][0]["jammed"].append({"kind": "road", "entity": entity(101)})
        with self.assertRaisesRegex(scope.ScopeRejected, "下游"):
            scope._separate_traffic(summary, *args)

    def test_any_native_positive_stops_before_other_reads(self):
        read = Mock(return_value={"area": None, "deadlocks": {"count": 1, "items": [{"native": True}]}})
        with self.assertRaises(scope.ScopeRejected) as err:
            scope._read_checked(read, {})
        self.assertEqual(err.exception.code, "STOP_LINE")
        read.assert_called_once_with("/city/vehicles", limit=1)

    def test_ordinary_allow_still_checks_tia_after_local_audit(self):
        job = pe._Run.__new__(pe._Run)
        job.ask_mayor = Mock()
        job._local_audit_candidate = Mock(return_value=True)
        job.summary = full()
        job.order, job.plan = {"phase": 113}, {"phases": [{"no": 113}]}
        job.receipt = None
        job.tia_waiting = {}
        step = {"source": "P", "expect": {"kind": "building"}, "tia": "hub"}
        with patch.object(pe.city_plan, "high_density_blocks"), patch.object(pe.city_plan, "tia_zones"), \
                patch.object(pe, "_tia_block", return_value=("TIA_DENIED", "missing approval")):
            with self.assertRaises(pe.Halt) as err:
                job.allow(step)
        self.assertEqual(err.exception.code, "TIA_DENIED")

    def test_park_rejects_unproven_native_effects_before_send(self):
        preview = {"preview": True, "applied": False, "verdict": "pass", "errorCount": 0, "willHide": 0,
                   "coverage": {"gameValidated": True}, "unchanged": {"status": "PASS", "changed": []},
                   "willDemolish": {"count": 0, "items": [], "truncated": False},
                   "result": {"modified": 0, "deletedCount": 0, "deleted": [], "deletedTruncated": False}}
        with patch.object(scope, "confirm_park_scene") as check:
            self.assertFalse(scope.finish_park({}, 200, preview, Mock(), []))
            check.assert_called_once()
        for unsuitable in ({**preview, "verdict": "needs_approval"}, {**preview, "willDemolish": {}},
                           {**preview, "willHide": 1}, {**preview, "result": {**preview["result"], "modified": 1}},
                           {**preview, "result": {**preview["result"], "deletedTruncated": True}}):
            with self.subTest(unsuitable=unsuitable), self.assertRaises(scope.ScopeRejected):
                scope.finish_park({}, 200, unsuitable, Mock(), [])
        with patch.object(scope, "confirm_park_scene"):
            overlapping = {**preview, "willDemolish": {"count": 1, "items": [entity(10)], "truncated": False},
                           "verdict": "needs_approval"}
            record = {"kind": "growable", "entity": entity(10)}
            self.assertTrue(scope.finish_park({}, 200, overlapping, Mock(), [record]))
            for invalid in ({**record, "kind": "facility"}, {**record, "entity": entity(10, 2)}):
                with self.subTest(invalid=invalid), self.assertRaises(scope.ScopeRejected):
                    scope.finish_park({}, 200, overlapping, Mock(), [invalid])

    def test_diagnostic_preserves_raw_unknown_fields_and_flags_oversized_omissions(self):
        small = {"result": {"modified": 7}, "willHide": 1, "buildingPreviewImpact": {"items": [entity(10)]}}
        self.assertEqual(scope._bounded_diagnostic(small)["body"], small)
        huge = {"result": {"modified": 7, "deletedCount": 999, "deletedTruncated": True,
                           "deleted": ["x" * scope._DIAGNOSTIC_MAX_BYTES]},
                "willHide": 1, "unchanged": {"status": "RESIDUE"}}
        retained = scope._bounded_diagnostic(huge)
        self.assertIs(retained["complete"], False)
        self.assertIn("result.*", retained["omitted"])
        self.assertEqual(retained["body"]["result"], {"modified": 7, "deletedCount": 999, "deletedTruncated": True})
        self.assertEqual(retained["body"]["unchanged"], {"status": "RESIDUE"})

    def test_scoped_classification_cannot_borrow_a_nearby_or_recycled_building(self):
        job = pe._Run.__new__(pe._Run)
        prefab = "EU_ResidentialLow01_L2_2x5"
        same_name = {"entity": entity(8, 2), "kind": "residential", "prefab": prefab}
        job.site = Mock()
        job.site.buildings_at.return_value = [same_name]
        expected = {"entity": entity(8), "prefab": prefab, "at": [0, 0]}
        with self.assertRaises(pe.Halt) as exc:
            job.identify_building(expected, entity(8), exact_entity=True)
        self.assertEqual(exc.exception.code, "DEMOLISH_UNREADABLE")
        job.site.capable.assert_not_called()
        job.site.buildings_at.return_value = [{**same_name, "entity": entity(8)}]
        job.site.buildings = [{"op_id": "known-hand-placement", "state": "ok",
                               "expect": {"prefab": prefab, "at": [0, 0]}, "result": {"placed_at": [0, 0]}}]
        with self.assertRaises(pe.Halt) as manual:
            job.identify_building(expected, entity(8), exact_entity=True)
        self.assertEqual(manual.exception.code, "DEMOLISH_PROTECTED")
        self.assertEqual(manual.exception.reason["placed_by"], "known-hand-placement")

    def test_native_13_counts_only_reconciled_with_complete_exact_growable_impact(self):
        ref, prefab = entity(10), "EU_ResidentialLow01_L2_2x5"
        original = {"entity": ref, "state": "EXISTING", "building": True, "owner": None, "ownerComponent": False,
                    "prefab": {"entity": entity(300), "status": "OBSERVED", "name": prefab},
                    "nativeFlags": {"temporary": False, "deleted": False, "hidden": False, "warning": True,
                                    "override": True, "overridden": False, "error": False},
                    "protection": {"buildingFlags": "None", "historicalBuilding": False, "signaturePrefab": False,
                                   "spawnableBuildingPrefab": True, "placeableZonedBuildingPrefab": False, "placeableZonedInstance": False,
                                   "uniquePrefab": False, "uniqueInstance": False, "nativeComponent": False,
                                   "projectProtection": "UNVERIFIED"}}
        temporary = {"entity": entity(21), "state": "TEMPORARY", "nativeFlags": {"temporary": True, "deleted": False, "error": False}}

        def rows(item):
            return {"count": 1, "detailLimit": 20, "truncated": False, "complete": True, "items": [item]}

        impact = {"scope": "SAME_PREVIEW_NATIVE_TEMP_OVERRIDE_WARNING", "diagnosticOnly": True,
                  "willHide": rows(original), "modified": rows({"original": copy.deepcopy(original), "temporary": temporary,
                                                                "tempFlags": "Modify", "tempFlagsMask": 1}),
                  "willDemolishBuildings": rows({"original": copy.deepcopy(original), "willHideCount": 1, "modifiedCount": 1,
                                                 "directWarningCount": 21, "directWarningTypes": {"OverlapExisting": 21}}),
                  "warnings": {"count": 21, "detailLimit": 20, "truncated": True, "typeCountsComplete": True, "unknownTypeCount": 0,
                               "unknownTargetCount": 0, "directWillDemolishCount": 21, "targetMatch": "EXACT_VERSIONED_NATIVE_WARNING_TARGET",
                               "byType": {"OverlapExisting": {"count": 21, "directWillDemolishCount": 21, "unknownTargetCount": 0,
                                                              "missingTargetCount": 0, "staleTargetCount": 0, "nonExistingTargetCount": 0}}}}
        preview = {"operation": "place_building", "preview": True, "applied": False, "verdict": "needs_approval",
                   "errorCount": 0, "warningCount": 21, "willHide": 1, "coverage": {"gameValidated": True},
                   "unchanged": {"status": "PASS", "changed": []}, "buildingPreviewImpact": impact,
                   "warnings": [{"type": "OverlapExisting", "entity": ref}] * 20,
                   "willDemolish": {"count": 1, "buildings": 1, "items": [ref], "truncated": False},
                   "result": {"modified": 1, "deletedCount": 0, "deleted": [], "deletedTruncated": False}}
        evidence = {"report": {"bridge_version": "0.9.0-searoc.13"}, "scene": {}}
        records = [{"kind": "growable", "entity": ref, "prefab": prefab}]
        with patch.object(scope, "confirm_park_scene") as scene:
            diagnostic = {}
            self.assertTrue(scope.finish_park(evidence, 200, preview, Mock(), records, diagnostic))
            self.assertTrue(diagnostic["native_impact_reconciled"])
            scene.assert_called_once()
        step = {"op_id": "PKG-02"}
        job = pe._Run.__new__(pe._Run)
        with self.assertRaises(pe.Halt) as ordinary:
            job.check_warnings(preview, [step], "/build/preview/place")
        self.assertEqual(ordinary.exception.code, "PREVIEW_WARNING")
        job.check_warnings(preview, [step], "/build/preview/place", reconciled=diagnostic["native_impact_reconciled"])
        with self.assertRaises(pe.Halt) as water:
            job.check_warnings({"warningCount": 1, "warnings": [{"type": "NoWater"}]}, [step], "/build/preview/place", reconciled=True)
        self.assertEqual(water.exception.code, "PREVIEW_WARNING")
        mutations = (
            ("wrong version", lambda body: body["buildingPreviewImpact"]["willHide"]["items"][0].update(entity=entity(10, 2))),
            ("unlisted", lambda body: body["buildingPreviewImpact"]["modified"]["items"][0]["original"].update(entity=entity(11))),
            ("protected", lambda body: body["buildingPreviewImpact"]["willHide"]["items"][0]["protection"].update(historicalBuilding=True)),
            ("manual prefab", lambda body: body["buildingPreviewImpact"]["willHide"]["items"][0]["protection"].update(placeableZonedBuildingPrefab=True)),
            ("manual entity", lambda body: body["buildingPreviewImpact"]["willHide"]["items"][0]["protection"].update(placeableZonedInstance=True)),
            ("manual marker unread", lambda body: body["buildingPreviewImpact"]["willHide"]["items"][0]["protection"].pop("placeableZonedInstance")),
            ("unique prefab", lambda body: body["buildingPreviewImpact"]["willHide"]["items"][0]["protection"].update(uniquePrefab=True)),
            ("unique entity unread", lambda body: body["buildingPreviewImpact"]["willHide"]["items"][0]["protection"].update(uniqueInstance=None)),
            ("truncated", lambda body: body["buildingPreviewImpact"]["modified"].update(truncated=True)),
            ("unknown warning", lambda body: body["buildingPreviewImpact"]["warnings"].update(unknownTargetCount=1)),
            ("extra temp", lambda body: body["result"].update(modified=2)),
        )
        for name, mutate in mutations:
            with self.subTest(name=name), self.assertRaises(scope.ScopeRejected):
                bad = copy.deepcopy(preview)
                mutate(bad)
                scope.finish_park(evidence, 200, bad, Mock(), records)
        with self.assertRaises(scope.ScopeRejected):
            scope.finish_park({"report": {"bridge_version": "0.9.0-searoc.12"}}, 200, preview, Mock(), records)
        with patch.object(scope, "confirm_park_scene"):
            scope.finish_park(evidence, 200, preview, Mock(), records)
        with self.assertRaisesRegex(scope.ScopeRejected, "其它临时修改或删除"):
            scope.park_apply_params(evidence, [{**records[0], "removed": True}])
        unmodified = copy.deepcopy(preview)
        unmodified["result"]["modified"] = 0
        effect = unmodified["buildingPreviewImpact"]
        effect["modified"].update(count=0, items=[])
        effect["willDemolishBuildings"]["items"][0]["modifiedCount"] = 0
        evidence["scene"] = {"frame": 345, "identity": {"sessionGuid": "01234567-89ab-cdef-0123-456789abcdef",
                                                               "loadGeneration": 2, "editsSinceCheckpoint": 0}}
        with patch.object(scope, "confirm_park_scene"):
            scope.finish_park(evidence, 200, unmodified, Mock(), records)
        pending = [{**records[0], "removed": True}]
        self.assertEqual(scope.park_apply_params(evidence, pending), {
            "approvedDemolition": "10:1", "approvedWillHide": "10:1", "approvedOverlapCounts": "10:1:21",
            "approvedBuildingScene": "01234567-89ab-cdef-0123-456789abcdef,2,345,0"})
        for changed in ([], [*pending, *pending], [{**pending[0], "entity": entity(10, 2)}]):
            with self.subTest(changed=changed), self.assertRaises(scope.ScopeRejected):
                scope.park_apply_params(evidence, changed)

    def test_park_apply_negotiates_native_guard_and_does_not_retry_a_refusal(self):
        job = pe._Run.__new__(pe._Run)
        job.parking_step = None
        job.order = {"revision": 9, "removed": [{"op": "P", "kind": "growable", "prefab": "G", "entity": entity(10),
                                                "at": [0, 0], "inherited": True}]}
        prior = copy.deepcopy(job.order)
        job.summary, job.clock, job.sent, job.demolished = full(), 345, 0, []
        job.pending = [{**prior["removed"][0], "removed": True}]
        job.pending[0].pop("inherited")
        job.park_scope = {"report": {"step": "P", "bridge_version": "0.9.0-searoc.13", "growable_removals": 1}, "binding": {},
                          "scene": {"frame": job.clock, "identity": {"sessionGuid": "01234567-89ab-cdef-0123-456789abcdef",
                                                                   "loadGeneration": 2, "editsSinceCheckpoint": 0}},
                          "apply_impact": {"demolition": ((10, 1),), "will_hide": (), "overlaps": ((10, 1, 0),),
                                           "reported_modified": 0, "temp_deleted": 0}}
        job.bridge, job.site, job.save, job.settle, job.note_before = (Mock() for _ in range(5))
        job.placement_bridge = {"ok": True, "version": "0.9.0-searoc.13", "capabilities": []}
        step = {"op_id": "P", "source": "P", "state": "pending", "attempts": 0, "expect": {"kind": "building"},
                "params": {"prefab": "CityPark03"}, "route": "/build/place", "result": {"others": []}}
        params = {**step["params"], "allowDemolish": True}
        with patch.object(pe, "_check_lock"), patch.object(pe, "_check_order", return_value=({}, {})), \
                patch.object(pe, "_audit_summary", return_value=job.summary), patch.object(scope, "_park_binding", return_value={}), \
                patch.object(scope, "confirm_park_scene"):
            for version in (None, "0.9.0-searoc.12"):
                with self.subTest(version=version), self.assertRaises(pe.Halt) as unsupported:
                    job.park_scope["report"]["bridge_version"] = version
                    job.send(step, params)
                self.assertEqual(unsupported.exception.code, "ORDER_SCOPE_APPLY_UNAVAILABLE")
            job.bridge.call.assert_not_called()
            job.site.capable.assert_not_called()
            job.park_scope["report"]["bridge_version"] = "0.9.0-searoc.13"
            job.site.capable.return_value = False
            with self.assertRaises(pe.Halt) as blocked:
                job.send(step, params)
            self.assertEqual(blocked.exception.code, "ORDER_SCOPE_APPLY_UNAVAILABLE")
            job.bridge.call.assert_not_called()
            job.site.capable.assert_called_with("scopedBuildingDemolition")
            job.site.capable.return_value = True
            denied = {"error": "scoped_building_impact_refused", "applied": False, "reason": "unlisted_building"}
            job.bridge.call.return_value = (409, denied)
            job.bridge.read.side_effect = pe.Halt("BRIDGE_READ_FAILED", "fixture readback unavailable")
            with self.assertRaises(pe.Halt) as native:
                job.send(step, params)
            self.assertEqual(native.exception.code, "ORDER_SCOPE_APPLY_REFUSED")
            self.assertEqual(native.exception.reason["body"], denied)
            self.assertFalse(native.exception.reason["cleanup_verified"])
        job.bridge.call.assert_called_once_with("POST", "/build/place", {**params, "approvedDemolition": "10:1", "approvedWillHide": "",
                                          "approvedOverlapCounts": "10:1:0", "approvedBuildingScene":
                                          "01234567-89ab-cdef-0123-456789abcdef,2,345,0"})
        job.settle.assert_not_called()
        self.assertEqual(job.order, prior)
        self.assertEqual((step["state"], step["attempts"]), ("pending", 0))
        self.assertEqual(step["result"]["response"]["body"], denied)
        self.assertEqual([call.args[0] for call in job.bridge.read.call_args_list], ["/state", "/build/tools/status"])
        self.assertFalse(step["result"]["scope_apply_readback"]["cleanup_verified"])

    def test_explicit_native_refusal_requires_idle_zero_residue_and_same_paused_scene(self):
        city = {"cityName": "Fixture", "cityLoaded": True, "isLoading": False,
                "simulation": {"paused": True, "frameIndex": 345, "selectedSpeed": 0, "effectiveSpeed": 0},
                "session": {"sessionGuid": "01234567-89ab-cdef-0123-456789abcdef", "loadGeneration": 2,
                            "instigatorGuid": "ab012345-89ab-cdef-0123-456789abcdef", "loadedFrameIndex": 100,
                            "editsSinceCheckpoint": 0}}
        refused = copy.deepcopy(city)
        refused["session"]["editsSinceCheckpoint"] = 1
        idle = {"tools": [{"stage": "Idle"}], "residue": {"temp": 0, "errorMarkers": 0, "definitions": 0},
                "hubPreviewCleanupPending": False, "hubPreviewCleanupNeedsReload": False}
        job = pe._Run.__new__(pe._Run)
        job.park_scope = {"scene": scope.local._scene(city)}
        job.bridge = Mock()
        stops = {"stop_lines": dict.fromkeys(scope.zp.STOP_KEYS, 0)}
        with patch.object(scope, "_read_checked", return_value=stops):
            job.bridge.read.side_effect = [refused, idle, refused]
            diag = job.park_apply_refusal_readback()
            self.assertTrue(diag["cleanup_verified"])
            self.assertTrue(diag["tools_idle"])
            self.assertEqual(diag["scene_before"]["identity"]["editsSinceCheckpoint"], 1)
            self.assertEqual(diag["stop_lines"], stops["stop_lines"])
            for status in ({"tools": [{"stage": "Idle"}]}, {**idle, "residue": {**idle["residue"], "errorMarkers": 1}},
                           {**idle, "hubPreviewCleanupPending": True}):
                with self.subTest(status=status):
                    job.bridge.read.side_effect = [refused, status, refused]
                    diag = job.park_apply_refusal_readback()
                    self.assertTrue(diag["tools_idle"])
                    self.assertFalse(diag["cleanup_verified"])
            moved = {**refused, "simulation": {**refused["simulation"], "frameIndex": 346}}
            job.bridge.read.side_effect = [refused, idle, moved]
            self.assertFalse(job.park_apply_refusal_readback()["cleanup_verified"])
        job.bridge.call.assert_not_called()

    def test_unknown_scoped_apply_is_not_reopened_by_an_absent_building(self):
        job = pe._Run.__new__(pe._Run)
        job.parking_step = None
        job.tools_idle, job.site, job.save = Mock(return_value=True), Mock(), Mock()
        job.site.find.return_value = "missing"
        step = {"state": "sent", "result": {"order_scope": {"native_apply": {"approvedDemolition": "10:1"}}}}
        for _ in range(2):
            with self.assertRaises(pe.Halt) as err:
                job.settle(step, confirmed=False)
            self.assertEqual(err.exception.code, "STEP_UNKNOWN")
            self.assertEqual(step["state"], "unknown")

    def test_bridge_query_preserves_the_empty_hide_list(self):
        bridge = pe._Bridge("builder-ops", "mock-token", None)
        with patch.object(pe.bridge_guard, "guarded_request", return_value={"status": 200, "body": "{}"}) as request:
            bridge.call("POST", "/build/place", {"allowDemolish": True, "approvedWillHide": "", "approvedDemolition": "10:1"})
        self.assertEqual(request.call_args.args[1], "/build/place?allowDemolish=true&approvedWillHide=&approvedDemolition=10%3A1")

    def test_diagnostic_preserves_initial_rejection_when_independent_reads_fail(self):
        job = pe._Run.__new__(pe._Run)
        job.parking_step = None
        job.park_scope = {"binding": {"wo_id": "P"}, "report": {"step": "P"}, "scene": {"frame": 30}}
        job.save = Mock()
        reply = {"result": {"modified": 1}, "willHide": 2, "unchanged": {"status": "RESIDUE"}}
        job.dry_call = Mock(return_value=(500, reply))
        job.judge = Mock(side_effect=pe.Halt("ORDER_SCOPE_PREVIEW", {"fields": ["unchanged.status"]}))
        job.bridge = Mock()
        job.bridge.read.side_effect = pe.Halt("BRIDGE_READ_FAILED", "diagnostic read failed")
        step = {"op_id": "P", "result": {}}
        with self.assertRaises(pe.Halt) as err:
            job.preview_scoped_park(step, "/build/preview/place", {})
        self.assertEqual(err.exception.code, "ORDER_SCOPE_PREVIEW")
        report = step["result"][scope.PARK_PREVIEW_DIAGNOSTIC]
        self.assertEqual(report["response"]["body"], reply)
        self.assertEqual(report["failure"]["body"]["reason"], {"fields": ["unchanged.status"]})
        self.assertEqual(len(report["failure_readback"]["errors"]), 2)
        self.assertEqual(job.dry_call.call_count, 1)

    def test_parking_preview_keeps_the_original_native_failure_and_registered_recovery(self):
        job = pe._Run.__new__(pe._Run)
        job.parking_step = "PK-W1"
        clock = {"frameIndex": 27279571, "sessionGuid": "01234567-89ab-cdef-0123-456789abcdef",
                 "loadGeneration": 2, "editsSinceCheckpoint": 0}
        scene = {"frame": clock["frameIndex"], "identity": {k: v for k, v in clock.items() if k != "frameIndex"}}
        job.park_scope = {"binding": {"wo_id": "accept02-a-p104"}, "report": {"step": "PK-W1"}, "scene": scene}
        window = {"schemaVersion": 1, "phase": "handback", "status": "BLOCKED", "field": "residue.nativeApplyMarkers",
                  "reason": "NATIVE_APPLY_MARKERS_PRESENT", "component": None}
        reply = {"error": "scoped_creation_definitions_refused", "reason": "NATIVE_APPLY_MARKERS_PRESENT",
                 "applied": False, "nativeToolHandoffVerified": False, "windowProof": window}
        status = {"activeTool": "BridgeToolSystem", "residue": {"temp": 842, "errorMarkers": 6, "definitions": 15},
                  "nativeApplyMarkerCount": 6, "hubPreviewCleanupPending": True, "hubPreviewCleanupNeedsReload": False,
                  "nativeUiClearHandoff": {"pending": True, "passiveHandbackPossible": False},
                  "definitionCleanupRecovery": {"status": "WAITING_FOR_NATIVE_EMPTY_SCENE", "reason": "UNAPPROVED_TEMP_IMPACT",
                                                 "bridgeHoldingTool": True, "scene": clock}}
        job.save, job.bridge, job.judge = Mock(), Mock(), Mock()
        job.dry_call = Mock(return_value=(409, reply))
        job.bridge.read.return_value = status
        step = {"op_id": "PK-W1", "state": "pending", "attempts": 0, "was_sent": False, "result": {}}
        with patch.object(scope, "confirm_park_scene"), self.assertRaises(pe.Halt) as stopped:
            job.preview_scoped_park(step, "/build/preview/place", {})
        failure = stopped.exception.reason["native_failure"]
        self.assertEqual(failure["cause"]["reason"], "UNAPPROVED_TEMP_IMPACT")
        self.assertEqual(failure["window_proof"], window)
        self.assertEqual(failure["recovery"]["action"], "REGISTERED_BASELINE_REVIEW")
        self.assertEqual(failure["recovery"]["residue"], status["residue"])
        self.assertEqual((step["state"], step["attempts"], step["was_sent"]), ("pending", 0, False))
        diagnostic = step["result"][scope.PARK_PREVIEW_DIAGNOSTIC]
        self.assertEqual(diagnostic["native_failure"], failure)
        self.assertEqual(diagnostic["response"]["body"], reply)
        job.judge.assert_not_called()
        job.bridge.call.assert_not_called()
        self.assertEqual(job.dry_call.call_count, 1)

        stale = copy.deepcopy(status)
        stale["definitionCleanupRecovery"]["scene"]["frameIndex"] -= 1
        without_current_source = scope.native_building_failure(reply, stale, scene)
        self.assertEqual(without_current_source["cause"]["reason"], "NATIVE_APPLY_MARKERS_PRESENT")
        first = {"phase": "preview-material", "field": "temporary.owner", "reason": "UNAPPROVED_TEMP_OWNER"}
        from_new_receipt = scope.native_building_failure({**reply, "nativeCause": first}, status, scene)
        self.assertEqual(from_new_receipt["cause"]["detail"]["body"], first)
        self.assertEqual(from_new_receipt["window_proof"]["reason"], "NATIVE_APPLY_MARKERS_PRESENT")

    def test_building_material_accepts_native_route_names_and_counts_distinct_existing_references(self):
        root, original = entity(700), entity(701)
        samples = [{"role": "lane", "entity": entity(i), "original": original if i < 802 else None} for i in range(800, 820)]
        material = {"schemaVersion": 1, "status": "OWNED_PREVIEW_MATERIAL", "safeCleanup": True,
                    "formalCreationEligible": False, "formalRefusal": "UNAPPROVED_TEMP_IMPACT", "root": root,
                    "total": 842, "originalCount": 1, "counts": {"building": 1, "lane": 841},
                    "samples": samples, "truncated": True}
        for route, operation in scope._SCOPED_BUILDING_OPERATIONS.items():
            with self.subTest(route=route):
                self.assertEqual(scope._building_preview_material({"operation": operation, "buildingPreviewScope": material},
                                                                  operation), material)
                fresh = {**material, "formalCreationEligible": True, "formalRefusal": None, "total": 1, "originalCount": 0,
                         "counts": {"building": 1}, "truncated": False, "samples": [{"role": "building", "entity": root, "original": None}]}
                self.assertEqual(scope._building_preview_material({"operation": operation, "buildingPreviewScope": fresh}, operation), fresh)
        for invalid in ({"originalCount": 2}, {"formalCreationEligible": True, "formalRefusal": None},
                        {"counts": {"building": 1}}, {"samples": [samples[0]] * 20},
                        {"samples": [{"role": "lane", "entity": entity(800)}, *samples[1:]]}):
            with self.subTest(invalid=invalid), self.assertRaises(scope.ScopeRejected):
                scope._building_preview_material({"operation": "place_building", "buildingPreviewScope": {**material, **invalid}},
                                                 "place_building")

    def test_park_water_refuses_non_analyst_before_bridge(self):
        for kwargs in ({"role": "builder-ops"}, {"role": "snapshot-analyst", "lock_token": "unneeded"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(pe.Halt) as exc:
                pe.verify_park_water({}, "P", **kwargs)
            self.assertEqual(exc.exception.code, "ORDER_SCOPE_ROLE")

    def test_park_accepts_recompiled_peer_candidates_but_requires_actual_readback(self):
        target = {"op_id": "PKG-02", "work": "park", "state": "pending", "attempts": 0, "was_sent": False,
                  "route": "/build/place", "expect": {"kind": "building", "prefab": "CityPark03"},
                  "params": {"prefab": "CityPark03", "x": 0, "z": 0, "rotation": 180}}
        peer = {**target, "op_id": "PKG-01", "was_sent": True,
                "expect": {**target["expect"], "prefab": "CityPark01"},
                "params": {**target["params"], "prefab": "CityPark01"}}
        checkpoint = {"op_id": "checkpoint", "state": "pending", "expect": {"kind": "checkpoint"}}
        order = {**WHO, "steps": [checkpoint, peer, target]}
        self.assertTrue(scope.park_candidate(full(), order, target, set()))
        actual = {"PKG-01": "built", "PKG-02": "missing"}
        self.assertEqual(scope._park_peer_readback(order, target, set(), lambda step: actual[step["op_id"]]), ["PKG-01"])
        actual["PKG-01"] = "missing"
        with self.assertRaises(scope.ScopeRejected):
            scope._park_peer_readback(order, target, set(), lambda step: actual[step["op_id"]])
        peer["was_sent"] = False
        self.assertFalse(scope.park_candidate(full(), order, target, set()))

    def test_only_completed_current_baseline_can_reset_park_edit_count(self):
        slot, native = "pre_wo_slot_2", "same-native-id"
        order = {**WHO, "wo_id": "park-order"}
        snapshot = {"state": {}}
        stamp = {"frame": 158, "session_id": native, "edit_count": 3}
        live = {**stamp, "edit_count": 0}
        last = {"name": slot, "status": "completed", "frameIndex": 158}
        file = {"name": slot, "valid": True, "local": True, "lastModified": "time"}
        ledger = {"slots": {slot: {**order, "session_guid": native, "frame": 158, "saved_at": "time"}}}
        read = {"/state": {"session": {"lastSave": last}}, "/game/saves": {"saves": [file]}}.__getitem__
        with patch.object(scope.zp, "native_snapshot", return_value=stamp), patch.object(scope.zp, "paused_stamp", return_value=live), \
                patch.object(scope.work_order_lock, "read_ledger", return_value=ledger), patch.object(scope, "_scene") as scene:
            scope._park_scene(snapshot, full(), order, read)
            self.assertEqual(scene.call_args.args[-1], 0)
            for bad in ({"status": "pending"}, {"frameIndex": 157}):
                good = last.copy()
                last.update(bad)
                with self.assertRaisesRegex(scope.ScopeRejected, "基准档"):
                    scope._park_scene(snapshot, full(), order, read)
                last.update(good)


class ParkRunTests(ExecutorCase):
    def test_normal_analyst_verify_then_builder_run_sends_only_the_missing_park(self):
        self.exercise_approved_park()

    def test_15_park_preserves_2088_foreign_definitions_across_verify_and_apply(self):
        self.exercise_approved_park(stable_count=2088)

    def exercise_approved_park(self, *, stable_count=0):
        from contextlib import nullcontext
        import definition_evidence

        class ParkCity(FakeCity):
            def get(self, path, query):
                if path == "/build/tools/status":
                    return {"tools": [{"stage": "Idle"}], "residue": {"temp": 0, "errorMarkers": 0, "definitions": 0},
                            "hubPreviewCleanupPending": False, "hubPreviewCleanupNeedsReload": False}
                if path == "/city/road-utility-evidence":
                    return {"native_water_fixture": True, "road": query}
                return super().get(path, query)

        self.city = ParkCity()
        plan = self.small_plan()
        plan["phases"][1]["growth_window_hours"] = 0
        assets = ["CityPark01", "CityPark03", "CityPark06"]
        plan["prefabs"].update({name: {"building": {"lotMeters": {"width": 8, "depth": 8}}} for name in assets})
        plan["facilities"] = [{"id": f"PKG-{i + 1:02}", "phase": 2, "prefab": assets[i % 3], "place": "roadside",
                               "link": "L2", "side": "left", "t": (i + 1) / 15, "service": "park"} for i in range(13)]
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.compile(2)
        order = self.order(2)
        order["synthetic"] = False
        parked_geometry = {"road_graph": {}}
        order["snapshot_sha256"] = scope.city_plan._snapshot_sha256(parked_geometry)
        for step in order["steps"]:
            if step["expect"]["kind"] == "building" and step["op_id"] != "PKG-02":
                step["was_sent"] = True
                self.city.build(step["route"], step["params"])
        path = self.dir / "work-orders" / "plan-a-p2.json"
        pe._save(path, order)
        self.assertEqual(sum(s["state"] == "pending" and s["expect"]["kind"] == "building" for s in order["steps"]), 13)
        raw = self.dir / "accepted-full-fixture.json"
        pe.dump_json(parked_geometry, str(raw))
        summary = {**full(), **{k: order[k] for k in WHO}, "input": str(raw), "build_blockers": [scope.BLIND],
                   "observability": [{"metric": "nonrenewable_remaining_depletion", "status": scope.BLIND}]}
        self.audit(**summary)
        native = {"frame": order["snapshot_frame"]}
        site = SimpleNamespace(cells=[(0, 0), (24, 24)], front=(12, 0))
        self.city.preview = {"preview": True, "applied": False, "verdict": "pass", "errorCount": 0, "willHide": 0,
                             "coverage": {"gameValidated": True}, "unchanged": {"status": "PASS", "changed": []},
                             "willDemolish": {"count": 0, "items": [], "truncated": False},
                             "result": {"modified": 0, "deletedCount": 0, "deleted": [], "deletedTruncated": False}}
        bridge_version = "test"
        native_get, native_post = nullcontext(), nullcontext()
        if stable_count:
            self.proof = {"report": {"step": "PKG-02"}}
            native_get, native_post = ParkingRunTests.configure_definition_placement(self, stable_count=stable_count)
            native = self.proof["scene"]
            bridge_version = definition_evidence.BRIDGE_VERSION
        self.city.posts.clear()
        # Use the production command flow, lock and actual building transport.
        # The fake graph does not model game-side lane geometry or ECS water edges.
        with native_get, native_post, patch.object(scope, "_park_scene", return_value=native), \
                patch.object(scope, "_park_site", return_value=(site, (42, 1))), \
                patch.object(scope, "_read_checked", return_value={"bridge_version": bridge_version}), \
                patch.object(scope, "_finish"), patch.object(scope, "_park_water") as water, \
                patch.object(scope, "_separate_traffic", return_value=[]), patch.object(scope.jr, "affected_junctions", return_value=({}, [], [])), \
                patch.object(scope.pilot, "revalidate_live"):
            evidence = pe.verify_park_water(order, "PKG-02", "snapshot-analyst", transport=self.city)
            self.assertTrue(evidence["native"]["native_water_fixture"])
            self.assertFalse(self.city.posts)
            if stable_count:
                result = self.run_order(2, park_water=evidence, settle=False)
                self.assertEqual(result["code"], "PHASE_DONE", result)
                self.assertEqual([p for p, _ in self.city.posts], ["/build/preview/place", "/build/place"])
                self.assertEqual(self.city.posts[-1][1]["approvedDefinitionBaseline"], "a" * 64)
                placed = next(step for step in self.order(2)["steps"] if step["op_id"] == "PKG-02")
                definitions = placed["result"]["placement_definition_readback"]["tools_baseline"]
                self.assertEqual((definitions["count"], definitions["definitionsSha256"]), (stable_count, "d" * 64))
                self.assertEqual(len(placed["result"]["order_scope"]["verified_peers"]), 12)
                return
            good = copy.deepcopy(self.city.preview)
            doomed = {"index": 1942, "version": 1, "building": True, "prefab": "EU_ResidentialLow01_L2_2x5",
                      "position": {"x": 45, "y": 10, "z": 100}}
            self.city.buildings.append({"entity": entity(1942), "prefab": doomed["prefab"], "position": doomed["position"],
                                        "kind": "residential"})
            self.city.preview.update(verdict="needs_approval", willHide=1,
                                     willDemolish={"count": 1, "truncated": False, "items": [doomed]})
            self.city.preview["result"]["modified"] = 7
            rejected = self.run_order(2, park_water=evidence, park_preview_only=True, settle=False)
            self.assertEqual(rejected["code"], "ORDER_SCOPE_PREVIEW", rejected)
            self.assertEqual([p for p, _ in self.city.posts], ["/build/preview/place"])
            current = next(s for s in self.order(2)["steps"] if s["op_id"] == "PKG-02")
            diag = current["result"][scope.PARK_PREVIEW_DIAGNOSTIC]
            self.assertEqual((current["state"], current["attempts"], rejected["sent"]), ("pending", 0, 0))
            self.assertFalse(diag["usable_for_admission"])
            self.assertEqual(diag["response"]["body"], self.city.preview)
            self.assertEqual({issue["field"] for issue in diag["checks_failed"]["body"]}, {"result.modified", "willHide"})
            self.assertEqual(diag["classified_objects"]["body"][0]["kind"], "growable")
            self.assertIn("/build/tools/status", diag["failure_readback"]["reads"])
            self.assertEqual(diag["failure_readback"]["scene_and_stop_lines"], "VERIFIED")
            self.city.posts.clear()
            # A valid overlapping preview must still stop before the existing
            # allowDemolish path in diagnostic-only mode.
            self.city.preview["willHide"] = 0
            self.city.preview["result"]["modified"] = 0
            checked = self.run_order(2, park_water=evidence, park_preview_only=True, settle=False)
            self.assertEqual((checked["code"], checked["sent"]), ("PARK_PREVIEW_ONLY", 0), checked)
            self.assertEqual([p for p, _ in self.city.posts], ["/build/preview/place"])
            current = next(s for s in self.order(2)["steps"] if s["op_id"] == "PKG-02")
            self.assertEqual(current["result"][f"{scope.PARK_PREVIEW_DIAGNOSTIC}_first_failure"], diag)
            self.assertEqual((current["state"], current["attempts"]), ("pending", 0))
            self.assertEqual(len(self.city.buildings), 13)
            self.city.buildings.pop()
            self.city.posts.clear()
            self.city.preview = good
            result = self.run_order(2, park_water=evidence, settle=False)
            self.assertEqual(result["code"], "PHASE_DONE", result)
            self.assertEqual(water.call_count, 4)
        self.assertEqual([p for p, _ in self.city.posts], ["/build/preview/place", "/build/place"])
        self.assertEqual(len(self.city.buildings), 13)
        actual = self.order(2)
        built = next(s for s in actual["steps"] if s["op_id"] == "PKG-02")
        self.assertEqual(len(built["result"]["order_scope"]["verified_peers"]), 12)
        self.assertEqual(built["attempts"], 1)
        self.assertFalse(self.lock_path.exists())


class ParkingRunTests(ExecutorCase):
    parking_target = "parking-a"

    def fixture_parking_plan(self):
        plan = self.small_plan()
        plan["phases"][1]["growth_window_hours"] = 0
        asset = {"building": {"lotMeters": {"width": 8, "depth": 8}}}
        plan["prefabs"].update(ParkingHall02=asset, ParkingHall04=asset)
        plan["facilities"] = [{"id": name, "phase": 2, "prefab": prefab, "place": "free", "x": x, "z": 12,
                               "rotation": 180, "service": "parking"} for name, prefab, x in
                              ((self.parking_target, "ParkingHall02", 192), ("parking-b", "ParkingHall04", 208))]
        return plan

    def setUp(self):
        super().setUp()
        plan = self.fixture_parking_plan()
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.compile(2)
        order = self.order(2)
        order["synthetic"] = False
        path = self.dir / "accepted-parking-snapshot.json"
        raw = {"road_graph": {}}
        order["snapshot_sha256"] = pe.city_plan._snapshot_sha256(raw)
        pe.dump_json(raw, str(path))
        self.wo = self.dir / "work-orders" / "plan-a-p2.json"
        pe._save(self.wo, order)
        self.audit(**{**full(), **{k: order[k] for k in WHO}, "input": str(path), "build_blockers": [scope.BLIND],
                      "observability": [{"metric": "nonrenewable_remaining_depletion", "status": scope.BLIND}]})
        self.city.preview = {"preview": True, "applied": False, "verdict": "pass", "errorCount": 0, "willHide": 0,
                             "warnings": [], "warningCount": 0, "coverage": {"gameValidated": True},
                             "unchanged": {"status": "PASS", "changed": []},
                             "willDemolish": {"count": 0, "items": [], "truncated": False},
                             "result": {"modified": 0, "deletedCount": 0, "deleted": [], "deletedTruncated": False}}
        self.city.posts.clear()
        self.proof = {"report": {"step": self.parking_target}, "scene": {"frame": order["snapshot_frame"]},
                      "binding": scope._park_binding(order, scope.parking_pending(order, self.parking_target))}

    def run_parking(self):
        return self.run_order(2, parking_step="parking-a", parking_utilities={"placeholder": "fake native evidence"},
                              gap_fill_approval=None, settle=False)

    def test_dispatches_only_named_step_and_leaves_unrelated_steps_identical(self):
        before = self.order(2)
        with patch.object(scope, "parking_evidence", return_value=self.proof), patch.object(scope, "confirm_park_scene"), \
                patch.object(scope, "parking_idle"), patch.object(scope, "retest_parking", return_value={"building": entity(42)}):
            result = self.run_parking()
            self.assertEqual(result["code"], "PARKING_STEP_DONE", result)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(result["parking_readback"]["building"], entity(42))
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place", "/build/place"])
        self.assertEqual([s for s in self.order(2)["steps"] if s["op_id"] != "parking-a"],
                         [s for s in before["steps"] if s["op_id"] != "parking-a"])
        result = self.run_parking()
        self.assertEqual(result["code"], "ORDER_SCOPE_WORK")
        self.assertEqual(len(self.city.posts), 2)

    def test_failed_post_readback_remains_unknown_and_cannot_be_resent(self):
        with patch.object(scope, "parking_evidence", return_value=self.proof), patch.object(scope, "confirm_park_scene"), \
                patch.object(scope, "parking_idle"), patch.object(scope, "retest_parking",
                    side_effect=scope.ScopeRejected("STOP_LINE", "new native outage")):
            result = self.run_parking()
        self.assertEqual(result["code"], "STOP_LINE", result)
        actual = next(s for s in self.order(2)["steps"] if s["op_id"] == "parking-a")
        self.assertEqual(actual["state"], "unknown")
        self.assertTrue(actual["result"]["parking_dispatched"])
        self.assertEqual(self.run_parking()["code"], "ORDER_SCOPE_WORK")
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place", "/build/place"])

    def test_incomplete_native_impact_retains_failure_without_writing(self):
        self.city.preview["result"].update(modified=2, deletedTruncated=True)
        with patch.object(scope, "parking_evidence", return_value=self.proof):
            result = self.run_parking()
        self.assertEqual(result["code"], "DEMOLISH_TRUNCATED", result)
        self.assertEqual(result["reason"]["result"]["modified"], 2)
        self.assertTrue(result["reason"]["result"]["deletedTruncated"])
        self.assertEqual(result["sent"], 0)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place"])

    def test_recompile_retains_preview_failure_as_diagnostic_without_recording_dispatch(self):
        old = self.order(2)
        old["synthetic"] = True
        step = next(s for s in old["steps"] if s["op_id"] == self.parking_target)
        diagnostic = {"kind": scope.PARK_PREVIEW_DIAGNOSTIC, "state": "REJECTED", "usable_for_admission": False,
                      "binding": {"revision": old["revision"], "step": step["op_id"]},
                      "native_failure": {"cause": {"reason": "UNAPPROVED_TEMP_IMPACT"}}}
        step["result"][scope.PARK_PREVIEW_DIAGNOSTIC] = diagnostic
        pe._save(self.wo, old)
        self.next_revision(2)
        compiled = self.order(2)
        kept = scope.parking_pending(compiled, self.parking_target)
        self.assertGreater(compiled["revision"], old["revision"])
        self.assertEqual(kept["result"][scope.PARK_PREVIEW_DIAGNOSTIC], diagnostic)
        self.assertEqual((kept["state"], kept["attempts"], kept["was_sent"]), ("pending", 0, False))
        self.assertEqual(self.city.posts, [])

    @contextmanager
    def configure_growable_placement(self, manual=False, version="0.9.0-searoc.14", *, removal_proof=True):
        self.city.preview, instance = native_growable_overlap(manual)
        self.city.buildings.append(instance)
        self.proof["report"]["bridge_version"] = version
        self.proof["scene"]["identity"] = {"sessionGuid": "01234567-89ab-cdef-0123-456789abcdef",
                                           "loadGeneration": 2, "editsSinceCheckpoint": 0}
        before, before_post = self.city.get, self.city.post

        def get(path, query):
            if path == "/ping":
                return {"version": version, "capabilities": [scope.PARK_APPLY_CAPABILITY, scope.GROWABLE_PROTECTION_CAPABILITY,
                                                             scope.sim_hold.CLEANUP_WINDOW_CAPABILITY]}
            if path == "/build/tools/status" and query.get("sample") == "cleanup":
                stamp = {**self.proof["scene"]["identity"], "frameIndex": self.city.frame}
                return {"tools": [{"stage": "Idle"}], "residue": {"temp": 0, "errorMarkers": 0, "definitions": 0},
                        "hubPreviewCleanupPending": False, "hubPreviewCleanupNeedsReload": False,
                        "samplePhase": "cleanup", "updateSequence": 1, "definitionObservation": {
                            "status": "OBSERVED_NATIVE_DEFINITION_COMPONENTS", "paused": True, "sameFrame": True,
                            "before": stamp, "after": stamp, "evidence": {"total": 0, "complete": True}}}
            return before(path, query)

        def post(path, query):
            result = before_post(path, query)
            if path != "/build/place" or "approvedDemolition" not in query:
                return result
            if not removal_proof:
                return {**result, "applied": True}
            self.city.buildings.remove(instance)
            return {**result, "applied": True, "scopedDemolitionReadback": {
                "complete": True, "count": 1, "items": [{"entity": instance["entity"], "state": "ABSENT"}]}}

        with patch.object(self.city, "get", side_effect=get), patch.object(self.city, "post", side_effect=post):
            yield

    def test_scoped_parking_places_only_the_approved_step_using_exact_native_growables(self):
        with self.configure_growable_placement(), patch.object(scope, "parking_evidence", return_value=self.proof), \
                patch.object(scope, "confirm_park_scene"), patch.object(scope, "parking_idle"), \
                patch.object(scope, "retest_parking", return_value={"building": entity(42), "service_status": "RETEST_PENDING"}):
            result = self.run_parking()
        self.assertEqual(result["code"], "PARKING_STEP_DONE", result)
        self.assertEqual(result["parking_readback"]["service_status"], "RETEST_PENDING")
        preview, apply = self.city.posts
        self.assertEqual(preview[0], "/build/preview/place")
        self.assertEqual(apply[0], "/build/place")
        self.assertEqual(apply[1]["approvedDemolition"], "1942:1")
        self.assertEqual(apply[1]["approvedWillHide"], "1942:1")
        self.assertEqual(apply[1]["approvedOverlapCounts"], "1942:1:1")

    def test_scoped_placement_with_unproven_actual_removal_does_not_count_or_repeat(self):
        with self.configure_growable_placement(removal_proof=False), patch.object(scope, "parking_evidence", return_value=self.proof), \
                patch.object(scope, "confirm_park_scene"), patch.object(scope, "parking_idle"):
            result = self.run_parking()
            self.assertEqual(self.run_parking()["code"], "ORDER_SCOPE_WORK")
        self.assertEqual(result["code"], "STEP_UNKNOWN", result)
        self.assertEqual(result["demolished"], [])
        self.assertTrue(any(b["entity"] == entity(1942) for b in self.city.buildings))
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place", "/build/place"])

    def test_scoped_parking_cannot_replace_a_manually_placeable_versioned_entity(self):
        with self.configure_growable_placement(manual=True), patch.object(scope, "parking_evidence", return_value=self.proof):
            result = self.run_parking()
        self.assertEqual(result["code"], "ORDER_SCOPE_PREVIEW", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place"])

    def test_ordinary_approved_facility_consumes_one_native_preview_through_same_apply(self):
        summary = pe.load_json(str(self.summary_path))
        self.audit(**{**summary, "build_allowed": True, "build_blockers": []})
        with self.configure_growable_placement(), patch.object(scope, "ordinary_placement_scope", return_value=self.proof), \
                patch.object(scope, "confirm_park_scene"):
            result = self.run_order(2, max_ops=1, settle=False)
        self.assertEqual(result["code"], "LIMIT_REACHED", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place", "/build/place"])
        self.assertEqual(self.city.posts[-1][1]["approvedDemolition"], "1942:1")

    def test_green_legacy_bridge_without_native_impact_does_not_send_ordinary_auto_demolition(self):
        self.audit(**{**pe.load_json(str(self.summary_path)), "build_allowed": True, "build_blockers": []})
        with self.configure_growable_placement(version="0.9.0-searoc.12"), patch.object(scope, "ordinary_placement_scope") as prepare:
            self.city.preview.pop("buildingPreviewImpact")
            native = self.city.get.side_effect
            self.city.get.side_effect = lambda path, query: {"version": "0.9.0-searoc.12"} if path == "/ping" else native(path, query)
            result = self.run_order(2, max_ops=1, settle=False)
            prepare.assert_not_called()
        self.assertEqual(result["code"], "ORDER_SCOPE_NATIVE_IMPACT", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place"])

    def test_separately_approved_ordinary_demolition_keeps_its_legacy_scope(self):
        self.audit(**{**pe.load_json(str(self.summary_path)), "build_allowed": True, "build_blockers": []})
        with self.configure_growable_placement(), patch.object(scope, "ordinary_placement_scope") as prepare:
            self.city.preview["zoning"] = {"occupiedCells": 0}
            order = self.order(2)
            step = next(row for row in order["steps"] if row["op_id"] == "parking-a")
            step["demolish_approval"] = {"approved_by": "approver", "evidence": "exact previously approved impact",
                                          "items": self.city.preview["willDemolish"]["items"]}
            pe._save(self.wo, order)
            result = self.run_order(2, max_ops=1, settle=False)
            prepare.assert_not_called()
        self.assertEqual(result["code"], "LIMIT_REACHED", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place", "/build/place"])
        self.assertNotIn("approvedDemolition", self.city.posts[-1][1])

    def configure_definition_placement(self, *, mode="preserved", stable_count=0):
        import definition_evidence

        native = {"sessionGuid": "01234567-89ab-cdef-0123-456789abcdef", "loadGeneration": 2,
                  "instigatorGuid": "0f123456-89ab-cdef-0123-456789abcdef", "loadedFrameIndex": 0,
                  "editsSinceCheckpoint": 0}
        saved = {"name": SLOT, "cityName": "新港", "local": True, "lastModified": now(days=1)}
        self.city.saves = [saved]
        order = self.order(2)
        slot = {**{k: order[k] for k in ("save_id", "synthetic", "wo_id", "revision")},
                "session_guid": native["sessionGuid"], "saved_at": saved["lastModified"]}
        ledger = pe.work_order_lock.ledger_path(self.lock_path)
        ledger.parent.mkdir(exist_ok=True)
        pe.dump_json({"cities": {}, "slots": {SLOT: slot}, "pending": None, "history": []}, str(ledger))
        scene = {"city_name": "新港", "city_loaded": True, "loading": False, "paused": True,
                 "frame": self.city.frame, "identity": native.copy()}
        self.proof["scene"] = scene
        self.proof["report"]["bridge_version"] = definition_evidence.BRIDGE_VERSION
        definition_count = stable_count or (3 if mode == "nonzero_unverified" else 0)
        baseline = {**{key: native[key] for key in ("sessionGuid", "loadGeneration", "editsSinceCheckpoint")},
                    "frameIndex": self.city.frame, "count": definition_count, "sha256": "a" * 64, "definitionsSha256": "d" * 64}
        ownership = {"schemaVersion": 1, "status": "PRESERVED", "before": baseline, "after": baseline,
                     "activeUpdatedBefore": 0, "activeUpdatedAfter": 0, "ownedRemaining": 0, "baselineUnchanged": True}
        isolation = {"isolation": definition_evidence.STABLE_ISOLATION} if stable_count else {}
        ownership.update(isolation)
        self.city.preview["definitionScope"] = ownership
        self.city.preview["unchanged"]["residue"] = {"temp": 0, "errorMarkers": 0, "definitions": definition_count}
        original_get, original_post = self.city.get, self.city.post
        edits = 0

        def get(path, query):
            if path == "/ping":
                capabilities = [definition_evidence.CAPABILITY] + ([definition_evidence.STABLE_CAPABILITY] if stable_count else [])
                return {"ok": True, "version": definition_evidence.BRIDGE_VERSION, "capabilities": capabilities}
            if path == "/state":
                state = original_get(path, query)
                return {**state, "session": {**native, "editsSinceCheckpoint": edits},
                        "simulation": {**state["simulation"], "effectiveSpeed": 0}}
            if path == "/build/tools/status" and query.get("sample") == "cleanup":
                current = {**baseline, "editsSinceCheckpoint": edits, "sha256": "c" * 64 if edits else baseline["sha256"]}
                if mode == "changed_before_send" and self.city.posts:
                    current["sha256"] = "b" * 64
                    current["definitionsSha256"] = "e" * 64
                if mode == "changed_after_apply" and edits:
                    current["definitionsSha256"] = "e" * 64
                return {"activeTool": "DefaultToolSystem", "samplePhase": "cleanup", "updateSequence": len(self.city.posts),
                        "tools": [{"tool": name, "stage": "Idle", "active": False} for name in definition_evidence.WATCHED_TOOLS],
                        "hubPreviewCleanupPending": False, "hubPreviewCleanupNeedsReload": False,
                        "residue": {"temp": 0, "errorMarkers": 0, "definitions": definition_count},
                        "definitionBaseline": {"schemaVersion": 1,
                                               "status": "NONZERO_DEFAULT_RESTORE_UNVERIFIED" if definition_count and not stable_count else "OBSERVED",
                                               "scene": current,
                                               "activeUpdated": 0, "ownedRemaining": 0, **isolation}}
            return original_get(path, query)

        def post(path, query):
            nonlocal edits
            response = original_post(path, query)
            if path == "/build/place":
                edits += 1
                return {**response, "applied": None if mode == "unknown_apply" else True, "definitionScope": ownership}
            return response

        return patch.object(self.city, "get", side_effect=get), patch.object(self.city, "post", side_effect=post)

    def test_15_parking_binds_native_zero_definition_baseline_and_reads_back_next_edit(self):
        get, post = self.configure_definition_placement()
        with get, post, patch.object(scope, "parking_evidence", return_value=self.proof), \
                patch.object(scope, "confirm_park_scene"), patch.object(scope, "retest_parking", return_value={"building": entity(42)}), \
                patch.object(scope, "_finish"):
            result = self.run_parking()
        self.assertEqual(result["code"], "PARKING_STEP_DONE", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place", "/build/place"])
        self.assertEqual(self.city.posts[-1][1]["approvedDefinitionBaseline"], "a" * 64)
        step = next(s for s in self.order(2)["steps"] if s["op_id"] == "parking-a")
        confirmed = step["result"]["placement_definition_readback"]["tools_baseline"]
        self.assertEqual(confirmed["count"], 0)
        self.assertEqual(confirmed["editsSinceCheckpoint"], 1)
        self.assertEqual(confirmed["sha256"], "c" * 64)
        self.assertEqual(confirmed["definitionsSha256"], "d" * 64)

    def test_15_parking_rejects_nonzero_definitions_without_native_restore_proof(self):
        get, post = self.configure_definition_placement(mode="nonzero_unverified")
        with get, post, patch.object(scope, "parking_evidence", return_value=self.proof):
            result = self.run_parking()
        self.assertEqual(result["code"], "ORDER_SCOPE_DEFINITIONS", result)
        self.assertIn("NONZERO_DEFAULT_RESTORE_UNVERIFIED", repr(result["reason"]))
        self.assertEqual(self.city.posts, [])

    def test_15_parking_preserves_manually_placed_instance_before_apply(self):
        self.city.preview, instance = native_growable_overlap(manual=True)
        self.city.buildings.append(instance)
        get, post = self.configure_definition_placement()
        with get, post, patch.object(scope, "parking_evidence", return_value=self.proof), patch.object(scope, "_finish"):
            result = self.run_parking()
        self.assertEqual(result["code"], "ORDER_SCOPE_PREVIEW", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place"])

    def test_15_ordinary_placement_does_not_send_on_changed_native_definition_baseline(self):
        self.audit(**{**pe.load_json(str(self.summary_path)), "build_allowed": True, "build_blockers": []})
        get, post = self.configure_definition_placement(mode="changed_before_send")
        with get, post:
            result = self.run_order(2, max_ops=1, settle=False)
        self.assertEqual(result["code"], "ORDER_SCOPE_DEFINITIONS", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place"])

    def test_15_ordinary_placement_requires_definition_proof_even_without_demolition(self):
        self.audit(**{**pe.load_json(str(self.summary_path)), "build_allowed": True, "build_blockers": []})
        get, post = self.configure_definition_placement()
        with get, post, patch.object(scope, "_finish"):
            result = self.run_order(2, max_ops=1, settle=False)
        self.assertEqual(result["code"], "LIMIT_REACHED", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place", "/build/place"])
        self.assertEqual(self.city.posts[-1][1]["approvedDefinitionBaseline"], "a" * 64)
        self.assertNotIn("approvedDemolition", self.city.posts[-1][1])

    def test_15_ordinary_placement_does_not_repeat_an_unconfirmed_apply(self):
        self.audit(**{**pe.load_json(str(self.summary_path)), "build_allowed": True, "build_blockers": []})
        get, post = self.configure_definition_placement(mode="unknown_apply")
        with get, post:
            for _ in range(2):
                result = self.run_order(2, max_ops=1, settle=False)
                self.assertEqual(result["code"], "STEP_UNKNOWN", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place", "/build/place"])

    def test_15_changed_definition_contents_after_confirmed_apply_is_not_complete(self):
        self.audit(**{**pe.load_json(str(self.summary_path)), "build_allowed": True, "build_blockers": []})
        get, post = self.configure_definition_placement(mode="changed_after_apply")
        with get, post:
            for _ in range(2):
                result = self.run_order(2, max_ops=1, settle=False)
                self.assertEqual(result["code"], "STEP_UNKNOWN", result)
        self.assertEqual([path for path, _ in self.city.posts], ["/build/preview/place", "/build/place"])

    def test_native_frontage_receipt_is_building_and_frame_bound(self):
        order = self.order(2)
        native = {"frame": order["snapshot_frame"]}
        site = SimpleNamespace(cells=[(0, 0), (24, 24)], front=(12, 0))
        fallback = self.city.get
        with patch.object(scope, "_park_scene", return_value=native), patch.object(scope, "parking_idle"), \
                patch.object(scope, "_parking_site", return_value=(site, (42, 1))), patch.object(scope, "_read_checked"), \
                patch.object(scope, "_finish"), patch.object(scope, "_park_water") as check, \
                patch.object(self.city, "get", side_effect=lambda path, query: {"native": query}
                             if path == "/city/road-utility-evidence" else fallback(path, query)), \
                patch.object(scope.jr, "affected_junctions", return_value=({}, [], [])), \
                patch.object(scope, "_separate_traffic", return_value=[]), patch.object(scope.pilot, "revalidate_live"):
            receipt = pe.verify_park_water(order, "parking-a", "snapshot-analyst", transport=self.city, parking=True)
            self.assertEqual(receipt["native"]["native"], {"index": "42", "version": "1"})
            self.assertEqual(check.call_args.args[-1], ("electricity", "water", "sewage"))
            self.assertEqual(self.city.posts, [])
            for change in ({"kind": "order_scope_park_water"}, {"scene": {"frame": native["frame"] + 1}},
                           {"binding": {**receipt["binding"], "step": "parking-b"}}):
                with self.subTest(change=change):
                    result = self.run_order(2, parking_step="parking-a", parking_utilities={**receipt, **change},
                                            gap_fill_approval=None, settle=False)
                    self.assertEqual(result["code"], "ORDER_SCOPE_WATER", result)
            self.assertEqual(self.city.posts, [])


if __name__ == "__main__":
    unittest.main()
