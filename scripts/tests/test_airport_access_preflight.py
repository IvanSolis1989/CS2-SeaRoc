import json
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import airport_access_preflight as airport
from test_definition_evidence import STAMP, preserved, stable_handshake


FACILITY, ROAD = "AIR", "APPROACH#1"


def _row(op, state="过", **details):
    return {"op": op, "state": state, "notes": [], "why": [], **details}


def _variant(number, *rows, params=None, **fields):
    return {"no": number, "finished": True, "steps": [row["op"] for row in rows],
            "rows": {row["op"]: row for row in rows}, "params": params or {}, **fields}


class AirportPreflightTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def receipt(self, name, variants, **fields):
        path = Path(self.directory.name, name)
        data = {"kind": "plan_preview", "save_id": "city", "run_id": "run", "revision": 4,
                "synthetic": False, "variants": variants, **fields}
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def check(self, *paths, facility_no=0):
        return airport.check(list(paths), FACILITY, facility_no, ROAD, 0)

    def test_separate_pass_and_road_snap_cannot_pass_joint(self):
        joined = [{"at": [3, 7], "joined": True, "kind": "junction", "index": 18, "version": 2},
                  {"at": [10, 12], "joined": False, "note": "旁边没有路，是断头"}]
        facility = self.receipt("facility.json", [_variant(0, _row(FACILITY, warnings=[]))])
        road = self.receipt("road.json", [_variant(0, _row(ROAD, joins=joined))])
        result = self.check(facility, road)
        checks = result["checks"]
        self.assertFalse(result["admission_evidence"])
        self.assertEqual(checks["facility_vehicle_access"]["status"], "UNVERIFIED")
        self.assertEqual(checks["road_network_snap"]["evidence"][0]["endpoints"], joined)
        self.assertFalse(checks["native_joint_scene"]["same_report_and_variant"])
        self.assertEqual(checks["save_load_frame_edit"]["reported_identity"], "MATCH_REPORTED_IDENTITY_ONLY")
        self.assertEqual(checks["protected_objects_and_cleanup"]["status"], "UNVERIFIED")

    def test_same_variant_conditional_and_existing_rows_not_joint(self):
        file = self.receipt("variants.json", [
            _variant(0, _row(FACILITY, notes=["现场已建成"]), _row(ROAD, notes=["靠近端点但待核"])),
        ])
        result = self.check(file)
        self.assertEqual(result["facility_selection"]["rows"][0]["reported_result"], "EXISTING_OBJECT_NOT_PREVIEWED")
        self.assertEqual(result["road_selection"]["rows"][0]["reported_result"], "CONDITIONAL_OR_HEURISTIC")
        self.assertTrue(result["checks"]["native_joint_scene"]["same_report_and_variant"])
        self.assertFalse(result["admission_evidence"])

    def test_old_variant_conflict_is_not_attributed_to_shifted_facility(self):
        clash = {"type": "OverlapExisting", "previewPrefab": "Double Train Track",
                 "entity": {"index": 1, "version": 2}, "position": {"x": 4, "z": 5}}
        old_pose = {"prefab": "Airport", "x": 20, "z": 1, "rotation": 270}
        moved_pose = {**old_pose, "x": 36}
        file = self.receipt("variants.json", [
            _variant(0, _row(FACILITY, "不过", errors=[clash]), params={FACILITY: old_pose}),
            _variant(1, _row(FACILITY, warnings=[]), params={FACILITY: moved_pose}),
        ])
        result = self.check(file, facility_no=1)
        self.assertEqual(result["facility_selection"]["rows"][0]["requested_params"], moved_pose)
        overlaps = result["checks"]["built_in_track_conflicts"]
        self.assertEqual(overlaps["status"], "UNVERIFIED")
        self.assertEqual(overlaps["other_variant_overlaps"][0]["error"], clash)
        self.assertEqual(self.check(file)["checks"]["built_in_track_conflicts"]["status"], "REPORTED_TRACK_OVERLAP")

    def test_native_facts_stay_per_call_and_missing_residue_is_unknown(self):
        position = {"x": 12.5, "y": 45, "z": -30}
        reply = {"operation": "place_building", "preview": True, "applied": False,
                 "coverage": {"gameValidated": True},
                 "result": {"created": [{"prefab": "Airport", "position": position}],
                            "createdCount": 1, "createdTruncated": False},
                 "input": {"rotationDegrees": 270},
                 "unchanged": {"status": "PASS", "changed": [],
                               "residue": {"temp": 0, "errorMarkers": 0, "definitions": 0}}}
        call = {"route": "/build/preview/place", "http_status": 200, "op_ids": [FACILITY],
                "diagnostic_only": True, "reply": reply, "observed_pause": {"frameIndex": 44}}
        incomplete = {**call, "reply": {**reply, "result": {"createdTruncated": True},
                                       "unchanged": {"status": "PASS", "residue": {}}}}
        projected = {**call, "projection_incomplete": True}
        facility = self.receipt("facility.json", [
            _variant(0, _row(FACILITY), params={FACILITY: {"prefab": "Airport"}},
                     access_evidence=[call, incomplete, projected])
        ])
        road = self.receipt("road.json", [_variant(0, _row(ROAD))], revision=5)
        result = self.check(facility, road)
        checks = result["checks"]
        self.assertEqual(checks["facility_actual_pose"]["status"], "TEMP_POSITION_ONLY")
        self.assertEqual([record["position"] for record in checks["facility_actual_pose"]["native_temp_positions"]],
                         [position])
        self.assertEqual(checks["save_load_frame_edit"]["reported_identity"], "MISMATCH")
        cleanup = checks["protected_objects_and_cleanup"]["native_cleanup"]
        self.assertEqual([item["status"] for item in cleanup],
                         ["PER_CALL_BRIDGE_CLEAN", "PER_CALL_UNVERIFIED", "PER_CALL_UNVERIFIED"])
        self.assertFalse(result["admission_evidence"])

    def test_isolated_cleanup_rejects_old_mixed_stale_and_truncated_single_calls(self):
        definitions = airport.definition_evidence
        scene = {**STAMP, "count": 2088, "sha256": "a" * 64, "definitionsSha256": "b" * 64,
                 "isolation": definitions.STABLE_ISOLATION}
        raw_scene = {key: value for key, value in scene.items() if key != "isolation"}
        call = {"route": "/build/preview/place", "scope": "single_native_request", "http_status": 200,
                "op_ids": [FACILITY], "diagnostic_only": True, "projection_incomplete": False,
                "observed_pause": {**STAMP, "source": "state_before_previews", "paused": True,
                                   "selectedSpeed": 0, "effectiveSpeed": 0}, "bridge_handshake": stable_handshake(),
                "reply": {"operation": "place_building", "preview": True, "applied": False, "definitionScope": preserved(scene),
                          "definitionRecovery": {"source": "NATIVE_CLEANUP_PASSIVE_ONLY", "retiredCount": 3, "after": raw_scene,
                                                 "before": {**STAMP, "count": 2091, "sha256": "c" * 64, "definitionsSha256": "d" * 64}},
                          "unchanged": {"status": "PASS", "changed": [], "residue": {"temp": 0, "errorMarkers": 0, "definitions": 2088}}}}
        wrong_set, wrong_recovery, missing_scope, active, fallback_at_zero = [deepcopy(call) for _ in range(5)]
        wrong_set["reply"]["definitionScope"]["after"]["definitionsSha256"] = "e" * 64
        wrong_recovery["reply"]["definitionRecovery"]["retiredCount"] = 2091
        del missing_scope["reply"]["definitionScope"]
        active["reply"]["unchanged"]["residue"]["temp"] = 1
        del fallback_at_zero["reply"]["definitionScope"], fallback_at_zero["reply"]["definitionRecovery"]
        fallback_at_zero["reply"]["unchanged"]["residue"]["definitions"] = 0
        cases = [call, {**call, "bridge_handshake": None}, {**call, "projection_incomplete": True},
                 {**call, "bridge_handshake": {**stable_handshake(), "version": "0.9.0-searoc.14"}},
                 {**call, "bridge_handshake": {**stable_handshake(), "capabilities": [definitions.CAPABILITY]}},
                 {**call, "observed_pause": {**call["observed_pause"], "frameIndex": STAMP["frameIndex"] + 1}},
                 wrong_set, wrong_recovery, missing_scope, active, fallback_at_zero]
        result = self.check(self.receipt("isolated.json", [_variant(0, _row(FACILITY), access_evidence=cases)]))
        checks = result["checks"]
        cleanup = checks["protected_objects_and_cleanup"]["native_cleanup"]
        self.assertEqual([row["status"] for row in cleanup], ["PER_CALL_BRIDGE_ISOLATED", *["PER_CALL_UNVERIFIED"] * (len(cases) - 1)])
        self.assertEqual(cleanup[0]["native_definition_baseline"], scene)
        self.assertTrue(all("native_definition_baseline" not in row for row in cleanup[1:]))
        self.assertEqual(result["status"], "JOINT_NATIVE_EVIDENCE_MISSING")
        self.assertFalse(result["admission_evidence"])

    def test_does_not_use_a_different_variant_to_supply_missing_results(self):
        facility = self.receipt("facility.json", [_variant(0, _row(FACILITY))])
        result = self.check(facility, facility_no=1)
        self.assertEqual(result["facility_selection"]["rows"], [])
        self.assertEqual(result["checks"]["save_load_frame_edit"]["reported_identity"], "MISSING_OPERATION_EVIDENCE")

    def test_network_capture_reports_selected_segment_and_explicit_residue(self):
        own_segment = {"id": ROAD, "generated": True, "end": {"joined": False, "position": {"x": 1, "z": 2}}}
        call = {"route": "/build/preview/network", "op_ids": [ROAD, "other"], "diagnostic_only": True,
                "reply": {"operation": "build_network", "preview": True, "applied": False,
                          "segments": [own_segment, {"id": "other", "generated": True, "end": {"joined": True}}],
                          "unchanged": {"status": "RESIDUE", "residue": {"temp": 2}}}}
        file = self.receipt("residue.json", [_variant(0, _row(FACILITY), _row(ROAD), access_evidence=[call])])
        result = self.check(file)
        checks = result["checks"]
        self.assertEqual([item["segment"] for item in checks["road_network_snap"]["native_segments"]], [own_segment])
        self.assertEqual(checks["protected_objects_and_cleanup"]["native_cleanup"][0]["status"],
                         "PER_CALL_BRIDGE_CHANGED_OR_RESIDUE")
        self.assertFalse(result["admission_evidence"])

    def test_non_preview_receipt_is_rejected(self):
        file = self.receipt("approval.json", [_variant(0)], kind="plan_approval")
        with self.assertRaises(ValueError):
            self.check(file)


if __name__ == "__main__":
    unittest.main()
