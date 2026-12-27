"""Replay the witnessed r121 frontage and rejection; candidate material is an offline fixture."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard
import definition_evidence as definitions
import order_scope as scope
from test_definition_evidence import handoff_handshake, preserved, ui_tool_status, native_window
from test_road_utility_evidence import INSTIGATOR_GUID, SESSION_GUID, native_readback


def entity(index, version=1):
    return {"index": index, "version": version}


ROAD, WEST, EAST = 996407, 1080565, 1856647
ROOT, TEMPORARY = entity(990000, 2), entity(888962, 9)
FRONTAGE = {"edge": entity(ROAD), "start": entity(WEST), "end": entity(EAST)}
CLOCK = {"sessionGuid": SESSION_GUID, "loadGeneration": 2, "frameIndex": 27288525, "editsSinceCheckpoint": 0}
BEFORE = {"city_name": "特拉普", "city_loaded": True, "loading": False, "paused": True, "frame": CLOCK["frameIndex"],
          "identity": {**{key: value for key, value in CLOCK.items() if key != "frameIndex"},
                       "instigatorGuid": INSTIGATOR_GUID, "loadedFrameIndex": 27270822}}
AFTER = {**BEFORE, "identity": {**BEFORE["identity"], "editsSinceCheckpoint": 1}}


def preview():
    original = {"entity": entity(WEST), "role": "node", "reportedModified": True}
    regen = {"schemaVersion": 1, "status": "VERIFIED_NO_SUBSTANTIVE_CHANGE", "complete": True, "sceneSha256": "9" * 64,
             "originals": [original], "frontage": FRONTAGE, "reportedModified": 1}
    samples = [{"entity": TEMPORARY, "original": entity(WEST), "owner": None, "flags": "Regenerate", "flagsMask": 128, "role": "node"},
               *[{"entity": entity(i), "original": None, "role": "lane"} for i in range(400, 419)]]
    material = {"schemaVersion": 1, "status": "OWNED_PREVIEW_MATERIAL", "safeCleanup": True,
                "formalCreationEligible": True, "formalRefusal": None, "root": ROOT, "total": 841, "originalCount": 1,
                "counts": {"building": 1, "node": 1, "lane": 839}, "samples": samples, "truncated": True, "regeneration": regen}
    return {"operation": "place_building", "preview": True, "applied": False, "verdict": "pass", "coverage": {"gameValidated": True},
            "errorCount": 0, "willHide": 0, "unchanged": {"status": "PASS", "changed": [], "residue": {"temp": 0, "errorMarkers": 0, "definitions": 8}},
            "willDemolish": {"count": 0, "items": [], "truncated": False},
            "result": {"modified": 1, "deleted": [], "deletedCount": 0, "deletedTruncated": False},
            "buildingPreviewScope": material, "buildingPreviewImpact": {"modified": {"count": 1, "detailLimit": 20,
                "complete": True, "truncated": False, "items": [{"original": {"entity": entity(WEST)}, "temporary": {"entity": TEMPORARY}}]}}}


def formal_readback(proof=None):
    material = preview()["buildingPreviewScope"]["regeneration"]
    return {"schemaVersion": 1, "status": "PRESERVED", "sceneSha256": material["sceneSha256"], "root": ROOT,
            "frontage": FRONTAGE, "originals": material["originals"], "ownedNewRoadsComplete": True, "ownedNewRoads": [],
            "frontageUtilities": {"schemaVersion": 1, "status": "OBSERVED", "utilitiesSamplePhase": "POST_NATIVE_APPLY_BEFORE_COMPLETION",
                                  "scene": dict(CLOCK), "road": entity(ROAD), "start": entity(WEST), "end": entity(EAST),
                                  "networks": deepcopy(proof["frontage_before"]["networks"]) if proof else {}}}


def local_proof():
    # Verified r121 frontage coordinates and entities; surrounding branches below are synthetic controls.
    points = {WEST: (-5632, 1200), EAST: (-5464, 1200), 11: (-5732, 1180), 12: (-5632, 1100),
              13: (-5364, 1220), 14: (-5464, 1300)}
    links = ((ROAD, WEST, EAST), (21, WEST, 11), (22, 12, WEST), (23, EAST, 13), (24, 14, EAST))
    roads = [{"road": entity(ref), "startNode": a, "endNode": b, "prefab": "Small Road", "partOfBuilding": False,
              "start": {"x": points[a][0], "z": points[a][1], "y": 410.631256},
              "end": {"x": points[b][0], "z": points[b][1], "y": 410.631256},
              "length": 168 if ref == ROAD else 100, "controls": [points[a][0], 410.631256, points[a][1], points[b][0], 410.631256, points[b][1]]}
             for ref, a, b in links]
    nodes = [{"node": entity(i), "position": {"x": x, "z": z, "y": 410.631256}, "trafficLights": False,
              "roundabout": False, "outsideConnection": False, "partOfBuilding": False,
              "roadsConnected": 3 if i in (WEST, EAST) else 1, "segmentsConnected": 3 if i in (WEST, EAST) else 1}
             for i, (x, z) in points.items()]
    version = definitions.BUILDING_REGENERATION_BRIDGE_VERSION
    native = native_readback({"scene_before": BEFORE, "bridge_version": version, "game_version": "native-fixture",
                              "observed_road": {**roads[0], "start_node": entity(WEST), "end_node": entity(EAST)}}, connected=True)
    native["road"]["nativeCurveLengthM"] = 168.0
    return {"scene": BEFORE, "report": {"frontage_roads": [f"{ROAD}:1"], "route_nodes": [WEST, EAST],
                                          "frontage_utilities": scope.PARKING_NETWORKS, "game_version": "native-fixture", "bridge_version": version},
            "frontage_before": native, "traffic_snapshot": {"road_graph": {"roads": roads, "junctions": nodes}}}


class RegenerationEvidenceTests(unittest.TestCase):
    def test_witnessed_node_shape_requires_exhaustive_new_native_proof(self):
        body = preview()
        material = body["buildingPreviewScope"]
        self.assertEqual(scope._building_preview_material(body, "place_building", allow_regeneration=True), material)
        self.assertFalse(scope._park_preview_failures({}, 200, body, [], material["regeneration"])[0])
        cases = (
            ({"buildingPreviewImpact": None}, {}),
            ({"result": {**body["result"], "modified": 2}}, {}),
            ({}, {"regeneration": {**material["regeneration"], "complete": False}}),
            ({}, {"regeneration": {**material["regeneration"], "originals": [{"entity": entity(WEST, 2), "role": "node", "reportedModified": True}]}}),
        )
        for top, partial in cases:
            with self.subTest(top=top, partial=partial), self.assertRaises(scope.ScopeRejected):
                scope._building_preview_material({**body, **top, "buildingPreviewScope": {**material, **partial}},
                                                 "place_building", allow_regeneration=True)
        with self.assertRaises(scope.ScopeRejected):
            scope._building_preview_material(body, "place_building")
        self.assertTrue(scope._park_preview_failures({}, 200, {**body, "willHide": 1}, [], material["regeneration"])[0])

    def test_apply_parameter_and_readback_refuse_old_bridge_or_changed_originals(self):
        body = preview()
        ping = handoff_handshake(building_regeneration=True)
        before = definitions.tool_baseline(ui_tool_status(CLOCK, count=8, window=True), state=CLOCK, handshake=ping)
        body.update(definitionScope=preserved(before), isolationVariant=definitions.UI_HANDOFF_VARIANT,
                    nativeToolHandoffVerified=True, nativeDefaultContinuity=False, windowProof=native_window("handback"))
        stage = {"route": "/build/place", "handshake": ping, "scene": BEFORE, "baseline": before}
        scope.confirm_definition_preview(body, stage)
        with patch.object(scope, "placement_definition_baseline", return_value=before) as live:
            denied = Mock(return_value=handoff_handshake(building_preview=True))
            with self.assertRaises(scope.ScopeRejected):
                scope.definition_apply_param(stage, denied)
            live.assert_not_called()
            params = scope.definition_apply_param(stage, Mock(return_value=ping))
            self.assertEqual(params["approvedBuildingRegeneration"], "9" * 64)
        expected = stage["building_regeneration"]
        readback = formal_readback()
        self.assertEqual(scope._regeneration_readback({"buildingRegenerationReadback": readback}, expected), readback)
        for changes in ({"sceneSha256": "8" * 64}, {"ownedNewRoadsComplete": False},
                        {"frontage": {**FRONTAGE, "start": entity(WEST, 2)}}, {"originals": []}):
            with self.subTest(changes=changes), self.assertRaises(scope.ScopeRejected):
                scope._regeneration_readback({"buildingRegenerationReadback": {**readback, **changes}}, expected)

    def test_approved_frontage_has_same_three_net_structure_without_builder_utility_get(self):
        proof = local_proof()
        material = preview()["buildingPreviewScope"]["regeneration"]
        ack = formal_readback(proof)
        for network in ack["frontageUtilities"]["networks"].values():
            network["startHalf"]["edge"]["flow"] = 11
            network["start"]["incidentEdges"].append({"entity": entity(900), "startFlowNode": network["start"]["flowNode"],
                                                       "endFlowNode": entity(901)})
            network["start"]["incidentCount"] += 1
        read = Mock(side_effect=AssertionError("builder must not call the snapshot utility route"))
        facts = {key: proof["report"][key] for key in ("game_version", "bridge_version")}
        with patch.object(scope, "_confirm_park_traffic"), patch.object(scope, "_read_checked", return_value=facts), patch.object(scope, "_finish"):
            observed = scope.retest_regeneration_access(proof, material, ack, AFTER, read)
            self.assertEqual(set(observed["utilities"]), {"electricity", "water", "sewage"})
            changed = deepcopy(ack)
            changed["frontageUtilities"]["networks"]["sewage"]["status"] = "DISCONNECTED"
            for invalid in (changed, {**ack, "frontageUtilities": {**ack["frontageUtilities"], "start": entity(WEST, 2)}},
                            {**ack, "frontageUtilities": {**ack["frontageUtilities"], "scene": {**CLOCK, "frameIndex": CLOCK["frameIndex"] - 1}}}):
                with self.subTest(invalid=invalid.keys()), self.assertRaises(scope.ScopeRejected):
                    scope.retest_regeneration_access(proof, material, invalid, AFTER, read)
        read.assert_not_called()
        with self.assertRaises(bridge_guard.BridgeAuthError):
            bridge_guard.authorize_request("GET", f"/city/road-utility-evidence?index={ROAD}&version=1", role="builder-ops", lock_token="fixture")

    def test_after_graph_accepts_only_proven_closed_new_internal_road(self):
        proof = local_proof()
        graph = proof["traffic_snapshot"]["road_graph"]
        internal = {(900, 1): (((901, 1), (902, 1)), (1, 1))}
        road = {**graph["roads"][0], "road": entity(900), "startNode": 901, "endNode": 902, "partOfBuilding": True}
        nodes = [{**graph["junctions"][0], "node": entity(i), "partOfBuilding": True, "roadsConnected": 1, "segmentsConnected": 1}
                 for i in (901, 902)]

        def read(path, **params):
            self.assertEqual(path, "/city/road-graph")
            roads = [*graph["roads"], road]
            return {"area": {k: params[k] for k in ("x", "z", "radius")}, "roadsMatched": len(roads), "roads": roads,
                    "junctions": [*graph["junctions"], *nodes], "curves": [row["controls"] for row in roads]}

        def compare(reader, report, snapshot, *, unrelated_new_road=None, check_graph=None, **_):
            observed = scope.pilot._live_graph(reader, snapshot, report["route_nodes"], unrelated_new_road=unrelated_new_road)
            if check_graph:
                check_graph(observed)

        with patch.object(scope.pilot, "revalidate_live", side_effect=compare):
            scope._confirm_park_traffic(proof, read, AFTER, after_placement=True, internal_roads=internal)
            nodes[1]["segmentsConnected"] = 2  # The default native graph reports roads only, not the asset's footpath.
            scope._confirm_park_traffic(proof, read, AFTER, after_placement=True, internal_roads=internal)
            with self.assertRaises(scope.pilot.PilotEvidenceError):
                scope._confirm_park_traffic(proof, read, AFTER, after_placement=True)
            with self.assertRaises(scope.ScopeRejected):
                scope._confirm_park_traffic(proof, read, AFTER, after_placement=True, internal_roads={(900, 1): (((WEST, 1), (902, 1)), (1, 1))})
            nodes[1]["roadsConnected"] = nodes[1]["segmentsConnected"] = 2  # Another segment's midpoint is outside the returned area.
            with self.assertRaises(scope.ScopeRejected):
                scope._confirm_park_traffic(proof, read, AFTER, after_placement=True, internal_roads=internal)
            nodes[1]["roadsConnected"] = nodes[1]["segmentsConnected"] = 1
            nodes[1]["node"] = entity(902, 2)
            with self.assertRaises(scope.ScopeRejected):
                scope._confirm_park_traffic(proof, read, AFTER, after_placement=True, internal_roads=internal)

    def test_oversized_native_report_keeps_first_cause_and_all_reason_groups(self):
        first = {"field": "temp.owner", "reason": "SCOPED_BUILDING_TEMP_OWNERSHIP_UNVERIFIED", "entity": TEMPORARY}
        groups = [{"Key": {"Field": "temp.owner", "Reason": reason, "role": "node"}, "count": 5, "first": first}
                  for reason in ("SCOPED_BUILDING_TEMP_OWNERSHIP_UNVERIFIED", "SCOPED_BUILDING_MARKER_OWNERSHIP_UNVERIFIED")]
        report = {"schemaVersion": 1, "total": 841, "nativeApplyMarkerCount": 6, "unknownCount": 600, "groupsUnknown": groups,
                  "groups": [{"Key": {"role": "node", "flags": 128, "existing": True}, "count": 841}],
                  "unknownReferences": [{"Field": "temp.owner", "detail": "x" * 4000, "item": first} for _ in range(600)],
                  "unknownReferencesComplete": True}
        raw = {"nativeCause": first, "nativeMaterialReport": report, "error": "scoped_creation_definitions_refused"}
        diagnostic = scope._bounded_diagnostic(raw)
        for retained in (diagnostic["body"], scope.retain_building_response(raw)):
            self.assertEqual(retained["nativeCause"], first)
            self.assertEqual(retained["nativeMaterialReport"]["groupsUnknown"], groups)
            self.assertEqual(retained["nativeMaterialReport"]["groups"], report["groups"])
            self.assertGreater(retained["nativeMaterialReport"]["localProjection"]["omittedRows"]["unknownReferences"], 0)
            self.assertLess(len(json.dumps(retained)), scope._DIAGNOSTIC_MAX_BYTES)


if __name__ == "__main__":
    unittest.main()
