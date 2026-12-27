"""The scoped receipt controls construction; legacy temporary diagnostics do not."""
from copy import deepcopy
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import city_plan
import definition_evidence as definitions
import order_scope as scope
import plan_executor as pe
import plan_preview as pp
from test_definition_evidence import STAMP, handoff_handshake, native_window, preserved, ui_tool_status


def entity(index, version=1):
    return {"index": index, "version": version}


ROOT = entity(7000)
ENTRANCE = {"edge": entity(1712567), "start": entity(31), "end": entity(32)}
UNRELATED = entity(1953309)


def construction_preview():
    ping = handoff_handshake(construction=True)
    tools = ui_tool_status(count=16, window=True)
    before = definitions.tool_baseline(tools, state=STAMP, handshake=ping)
    proof = {"schemaVersion": 1, "status": "CLEARED", "phase": "preview", "sceneSha256": "d" * 64,
             "ownedCleanupVerified": True, "formalStatus": "ELIGIBLE", "formalBlockers": [], "root": ROOT, "frontage": ENTRANCE,
             "actualImpact": {"complete": True, "originals": [{"entity": entity(31), "role": "node", "effect": "UNCHANGED", "reportedModified": True}],
                              "existingMarkers": [], "growableDemolitionCandidates": [], "temporaryMarkerCount": 7, "nativeValidationPassed": True}}
    body = {"operation": "place_building", "preview": True, "applied": False, "verdict": "pass",
            "coverage": {"gameValidated": True}, "errorCount": 0, "willHide": 0,
            "result": {"modified": 381, "deleted": [], "deletedCount": 0, "deletedTruncated": False},
            "willDemolish": {"items": [], "count": 0, "truncated": False}, "constructionScope": proof,
            "buildingPreviewScope": {"formalCreationEligible": False, "total": 843},
            "definitionScope": preserved(before), "isolationVariant": definitions.UI_HANDOFF_VARIANT,
            "nativeToolHandoffVerified": True, "nativeDefaultContinuity": False, "windowProof": native_window("handback"),
            "unchanged": {"status": "PASS", "changed": [], "residue": tools["residue"]}}
    return ping, before, body


class ConstructionScopeTests(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.registry_path = Path(home.name) / "spatial-registry.json"
        self.cover_order = {"plan": str(Path(home.name) / "plans" / "accept02-a.json"),
                            "save_id": "save", "synthetic": False, "revision": 122}
        self.registry = {"schema_version": 2, "save_id": "save", "synthetic": False, "revision": 112,
                         "anchors": {}, "districts": [], "reserved_corridors": []}
        self.registry_path.write_text(json.dumps(self.registry), encoding="utf-8")

    def test_original_cover_boundary_and_older_registered_protection(self):
        context = {"rect": (-5572, 1208, -5524, 1288),
                   "outline": [(-5572, 1208), (-5524, 1208), (-5524, 1288), (-5572, 1288)],
                   "plan": {"reserves": []}, "order": self.cover_order}
        self.assertEqual(scope._cover_rectangle(context, context["rect"]), context["rect"])
        with self.assertRaises(scope.ScopeRejected):
            scope._cover_rectangle(context, [-5572, 1208, -5523, 1288])
        boundary = {"name": "retained-green", "z_layer": "0m", "rect": [-5568, 1220, -5525, 1230]}
        registry = {**self.registry, "reserved_corridors": [boundary]}
        self.registry_path.write_text(json.dumps(registry), encoding="utf-8")
        with self.assertRaises(scope.ScopeRejected) as blocked:
            scope._cover_rectangle(context, context["rect"])
        self.assertEqual(blocked.exception.reason["protected"], "retained-green")
        target = scope._rect_corners((-5552, 1247, -5551, 1248))
        self.assertEqual(scope._cover_rectangle(context, context["rect"], footprints=[target]), context["rect"])

    def test_missing_incomplete_and_wrong_city_registry_never_authorize_cover(self):
        context = {"rect": (0, 0, 5, 5), "outline": scope._rect_corners((0, 0, 5, 5)), "plan": {}, "order": self.cover_order}
        incomplete = {key: value for key, value in self.registry.items() if key != "reserved_corridors"}
        wrong_city = {**self.registry, "save_id": "elsewhere"}
        identity_conflict = {**self.registry, "identity": {"save_id": "elsewhere", "synthetic": False}}
        malformed = {**self.registry, "reserved_corridors": [{"name": "missing-geometry", "z_layer": "0m"}]}
        for record in (incomplete, wrong_city, identity_conflict, malformed):
            with self.subTest(record=record):
                self.registry_path.write_text(json.dumps(record), encoding="utf-8")
                with self.assertRaises(scope.ScopeRejected):
                    scope._cover_rectangle(context, context["rect"])
        self.registry_path.unlink()
        with self.assertRaises(scope.ScopeRejected) as blocked:
            scope._cover_rectangle(context, context["rect"])
        self.assertEqual(blocked.exception.code, "ORDER_SCOPE_COVER")

    def test_registered_unknown_district_protection_blocks_only_overlapping_targets(self):
        context = {"rect": (0, 0, 10, 10), "outline": scope._rect_corners((0, 0, 10, 10)), "plan": {}, "order": self.cover_order}
        district = {"id": "unresolved", "role": "", "rect": [0, 0, 4, 4], "z_layer": "0m"}
        self.registry_path.write_text(json.dumps({**self.registry, "districts": [district]}), encoding="utf-8")
        with self.assertRaises(scope.ScopeRejected) as blocked:
            scope._cover_rectangle(context, context["rect"], footprints=[scope._rect_corners((1, 1, 2, 2))])
        self.assertIn("保护属性未证", blocked.exception.reason["protected"])
        self.assertEqual(scope._cover_rectangle(context, context["rect"], footprints=[scope._rect_corners((5, 5, 6, 6))]), context["rect"])

    def test_20_path_checks_real_scope_not_internal_object_count(self):
        ping, before, body = construction_preview()
        stage = {"route": "/build/place", "step": "PK-W1", "baseline": before, "handshake": ping, "scene": STAMP}
        self.assertEqual(scope.confirm_definition_preview(body, stage), before)
        authority = stage["construction_scope"]
        self.assertFalse(scope._park_preview_failures({}, 200, body, [], construction=authority)[0])
        self.assertTrue(scope._park_preview_failures({}, 200, body, [])[0])
        self.assertFalse(scope.placement_has_existing_effects(body, construction=authority))
        guard = Mock(return_value=ping)
        with patch.object(scope, "placement_definition_baseline", return_value=before):
            self.assertEqual(scope.definition_apply_param(stage, guard), {"approvedConstructionScope": "d" * 64,
                                                                          "approvedDefinitionBaseline": before["sha256"]})
            with self.assertRaises(scope.ScopeRejected):
                scope.definition_apply_param(stage, Mock(return_value=handoff_handshake(building_regeneration=True)))
        malformed = deepcopy(body)
        malformed["constructionScope"]["actualImpact"]["existingMarkers"] = [{"entity": UNRELATED, "mask": 4}]
        with self.assertRaises(scope.ScopeRejected):
            scope.confirm_definition_preview(malformed, stage)

    def test_owned_cleanup_does_not_authorize_known_blocked_permanent_effect(self):
        ping, before, body = construction_preview()
        report = body["constructionScope"]
        report.update(formalStatus="BLOCKED", formalBlockers=[{"entity": UNRELATED, "role": None,
            "reason": "NATIVE_CONSTRUCTION_EXISTING_MARKER_CHANGES_CITY", "field": "material.existingMarker"}])
        report["actualImpact"]["existingMarkers"] = [{"entity": UNRELATED, "mask": 4}]
        stage = {"route": "/build/place", "baseline": before, "handshake": ping, "scene": STAMP}
        scope.confirm_definition_preview(body, stage)
        read = Mock(side_effect=AssertionError("blocked preview must stop before preparing a write"))
        with self.assertRaises(scope.ScopeRejected) as rejected:
            scope.definition_apply_param(stage, read)
        self.assertEqual(rejected.exception.code, "ORDER_SCOPE_APPLY_EVIDENCE")
        read.assert_not_called()

    def test_apply_matches_real_effects_and_frontage_not_temporary_marker_count(self):
        _, _, body = construction_preview()
        preview = body["constructionScope"]
        applied = {**deepcopy(preview), "status": "APPLIED_VERIFIED", "phase": "apply",
                   "coverReadback": {"complete": True, "items": []}}
        applied["actualImpact"]["temporaryMarkerCount"] = 5
        self.assertEqual(scope._construction_readback({"constructionScope": applied, "applied": True}, preview), applied)
        for update in ({"sceneSha256": "0" * 64}, {"frontage": {**ENTRANCE, "start": entity(31, 2)}}, {"ownedCleanupVerified": False}):
            with self.subTest(update=update), self.assertRaises(scope.ScopeRejected):
                scope._construction_readback({"constructionScope": {**applied, **update}, "applied": True}, preview)

    def test_authorized_cover_requires_an_existing_versioned_passive_object_and_its_readback(self):
        ping, before, body = construction_preview()
        proof = body["constructionScope"]
        rect = [-5571.998, 1208.002, -5524.002, 1287.998]
        proof.update(lotRect=rect, coverRect=rect)
        proof["actualImpact"]["existingMarkers"] = [{"entity": UNRELATED, "mask": 4, "effect": "AUTHORIZED_ORDINARY_COVER",
            "cover": {"entity": UNRELATED, "prefab": entity(401), "category": "ORDINARY_TREE", "unknownComponent": None,
                      "bounds": {"minX": -5552, "minZ": 1247, "maxX": -5551, "maxZ": 1248}, "status": "VERIFIED_NATIVE_COVER_TARGET"},
            "target": {"entity": UNRELATED, "state": "EXISTING", "building": False, "ownerComponent": False, "owner": None,
                       "prefab": {"entity": entity(401), "name": "Fixture Tree", "status": "OBSERVED"},
                       "nativeFlags": {"override": True, **dict.fromkeys(("temporary", "deleted", "warning", "error", "overridden"), False)},
                       "protection": dict.fromkeys(("signaturePrefab", "placeableZonedBuildingPrefab", "placeableZonedInstance",
                                                     "uniquePrefab", "uniqueInstance", "nativeComponent"), False)}}]
        body["willHide"] = 1
        context = {"site": city_plan.Site((-5548, 1248), 180, (48, 80)), "rect": (-5572, 1208, -5524, 1288),
                   "outline": [(-5572, 1208), (-5524, 1208), (-5524, 1288), (-5572, 1288)],
                   "plan": {"reserves": [{"id": "far-end-green", "polygon": [[-5571, 1210], [-5569, 1210], [-5569, 1212], [-5571, 1212]]}]},
                   "order": self.cover_order}
        stage = {"route": "/build/place", "baseline": before, "handshake": ping, "scene": STAMP,
                 "construction_cover_context": lambda: context}
        scope.confirm_definition_preview(body, stage)
        self.assertFalse(scope._park_preview_failures({}, 200, body, [], construction=proof)[0])
        self.assertFalse(scope.placement_has_existing_effects(body, construction=proof))  # It is not a demolition.
        with patch.object(scope, "placement_definition_baseline", return_value=before):
            params = scope.definition_apply_param(stage, Mock(return_value=ping))
        self.assertEqual(params["approvedConstructionRect"], ",".join(map(str, rect)))
        applied = {**deepcopy(proof), "status": "APPLIED_VERIFIED", "phase": "apply",
                   "coverReadback": {"complete": True, "items": [{"entity": UNRELATED, "state": "OVERRIDDEN_PRESENT"}]}}
        scope._construction_readback({"constructionScope": applied, "applied": True}, proof)
        applied["coverReadback"]["items"][0]["entity"] = entity(UNRELATED["index"], 2)
        with self.assertRaises(scope.ScopeRejected):
            scope._construction_readback({"constructionScope": applied, "applied": True}, proof)

        mark = proof["actualImpact"]["existingMarkers"][0]
        mark["target"]["protection"]["uniquePrefab"] = True
        with self.assertRaises(scope.ScopeRejected):
            scope.confirm_definition_preview(body, stage)
        mark["target"]["protection"]["uniquePrefab"] = False
        mark["cover"]["bounds"]["maxX"] = -5523
        with self.assertRaises(scope.ScopeRejected):
            scope.confirm_definition_preview(body, stage)

    def test_cover_rect_cannot_extend_into_corner_of_rotated_approved_lot(self):
        radius = 5
        context = {"site": city_plan.Site((0, 0), 45, (radius * math.sqrt(2), radius * math.sqrt(2))), "rect": (-5, -5, 5, 5),
                   "outline": [(0, -5), (5, 0), (0, 5), (-5, 0)], "plan": {}, "order": self.cover_order}
        with self.assertRaises(scope.ScopeRejected):
            scope._cover_rectangle(context, [3, 3, 4, 4])
        self.assertEqual(scope._cover_rectangle(context, [-1, -1, 1, 1]), (-1, -1, 1, 1))

    def test_non_200_after_independently_verified_cleanup_is_not_retried(self):
        ping, before, _ = construction_preview()
        for clean in (True, False):
            with self.subTest(clean=clean):
                reply = {"error": "native tool busy", "applied": False, "cleanupVerified": clean,
                         "unchanged": {"status": "PASS", "changed": []}}
                bridge = Mock()
                bridge.call.return_value = (409, reply)
                hold = Mock()
                hold.simulation.return_value = {"paused": True}
                look = pp._Look(bridge, hold, 0)
                look.preview_handshake = ping
                look.definition_sample = Mock(side_effect=[(before, {"updateSequence": 1}), (before, {"updateSequence": 2})])
                look.tools_idle = Mock(return_value=True)
                if clean:
                    self.assertEqual(look.dry_call("/build/preview/place", {}), (409, reply))
                    self.assertFalse(look.cleanup_pending)
                else:
                    with self.assertRaises(pe.Halt) as exc:
                        look.dry_call("/build/preview/place", {})
                    self.assertEqual(exc.exception.code, "PREVIEW_CLEANUP_UNKNOWN")
                    self.assertTrue(look.cleanup_pending)
                self.assertEqual(bridge.call.call_count, 1)


if __name__ == "__main__":
    unittest.main()
