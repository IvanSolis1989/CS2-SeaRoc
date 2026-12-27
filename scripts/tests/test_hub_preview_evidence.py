"""枢纽诊断真入口与假桥回归。"""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest.mock import patch

from test_definition_evidence import preserved, stable_handshake
from test_plan_preview import PreviewCase, pe, pp
import airport_access_preflight as airport


PLACE = pp.PREVIEWS["/build/place"]
SHORELINE = pp.PREVIEWS["/build/place/shoreline"]


def native(operation: str) -> dict:
    return {
        "preview": True, "applied": False, "verdict": "pass", "operation": operation, "ok": True,
        "coverage": {"gameValidated": True, "scope": "single_operation_against_current_city"},
        "warnings": [], "warningCount": 0, "errors": [], "errorCount": 0,
        "unchanged": {"status": "PASS", "residue": {"temp": 0, "errorMarkers": 0, "definitions": 0}, "changed": [], "moneyChecked": False},
        "willDemolish": {"items": [], "count": 0, "buildings": 0, "truncated": False},
        "demolition": {"target": [], "collateral": [], "collateralCount": 0, "rebuiltRoads": [], "rebuiltRoadCount": 0, "truncated": False},
        "result": {"created": [], "createdCount": 0, "createdTruncated": False, "modified": 0, "deleted": [], "deletedCount": 0, "deletedTruncated": False},
    }


class AccessEvidenceTests(PreviewCase):
    def setUp(self) -> None:
        super().setUp()
        self.city.speed = 0
        self.city.session = {"sessionGuid": "city-session", "loadGeneration": 2, "loadedFrameIndex": 42, "editsSinceCheckpoint": 7,
                             "instigatorGuid": "not-for-the-receipt"}
        plan = self.small_plan(facilities=[
            {"id": "AIR", "phase": 1, "service": "airport", "prefab": "Airport01", "place": "free", "x": 1400, "z": 700, "rotation": 25},
            {"id": "PORT", "phase": 1, "service": "harbor", "prefab": "CargoHarbor01", "place": "shoreline", "x": 2800, "z": 1500},
        ])
        for prefab in ("Airport01", "CargoHarbor01"):
            plan["prefabs"][prefab] = {"building": {"lotMeters": {"width": 64, "depth": 48}}}
        self.write_plan(plan)

    def cli(self, *ids: str, retain: bool = True, vary: dict | None = None) -> tuple[int, str]:
        def with_fake_bridge(*args, **kwargs):
            return run_preview(*args, **kwargs, transport=self.city)

        run_preview = pp.preview
        args = ["preview", "--plan", str(self.plan_path), "--ids", *ids, "--out", str(self.out)]
        if retain:
            args.append("--retain-access-evidence")
        if vary is not None:
            path = self.dir / "vary.json"
            path.write_text(json.dumps(vary), encoding="utf-8")
            args.extend(["--vary", str(path)])
        printed = io.StringIO()
        with patch.object(pp, "preview", side_effect=with_fake_bridge), contextlib.redirect_stdout(printed):
            return pe.main(args), printed.getvalue()

    def evidence(self) -> list[dict]:
        return self.record()["variants"][0]["access_evidence"]

    def test_cli_keeps_airport_and_native_network_as_distinct_requests(self) -> None:
        pose = {"x": 1400, "y": 52, "z": 700}

        def road_response(_, reply):
            segments = reply["segments"]
            segments[0]["start"] = {"position": {"x": 123, "y": 52, "z": 234}, "joined": True,
                                    "snappedTo": {"kind": "junction", "index": 991, "version": 3}}
            return {**reply, **native("build_network"), "segments": segments}

        self.rewrite(pp.NETWORK, road_response)
        self.rewrite(PLACE, lambda q, _: {**native("place_building"),
                                         "input": {"prefab": q["prefab"], "position": pose, "rotationDegrees": float(q["rotation"]), "token": "secret"},
                                         "unexpected_secret": "secret"})
        with patch.object(self.city, "get", wraps=self.city.get) as gets:
            self.assertEqual(self.cli("L1", "L2", "AIR", retain=False)[0], 0)
            ordinary_gets = list(gets.call_args_list)
            ordinary_posts = list(self.city.posts)
            self.assertNotIn("access_evidence", self.record()["variants"][0])
            self.city.posts.clear()
            gets.reset_mock()
            self.assertEqual(self.cli("L1", "L2", "AIR")[0], 0)
            self.assertEqual(gets.call_args_list, ordinary_gets)
            self.assertEqual(self.city.posts, ordinary_posts)
        road, air = self.evidence()
        self.assertEqual((road["route"], road["op_ids"]), (pp.NETWORK, ["L1#1", "L2#1"]))
        self.assertEqual((air["route"], air["op_ids"]), (PLACE, ["AIR"]))
        self.assertEqual(road["reply"]["segments"][0]["start"]["snappedTo"]["version"], 3)
        self.assertEqual(road["request"]["body"]["segments"][0]["id"], "L1#1")
        self.assertEqual(air["reply"]["input"]["position"], pose)
        self.assertEqual(air["reply"]["input"]["rotationDegrees"], 25)
        self.assertTrue(air["reply"]["coverage"]["gameValidated"])
        for evidence in (road, air):
            self.assertTrue(evidence["diagnostic_only"])
            self.assertIsNone(evidence["native_frame"])
            self.assertIsNone(evidence["native_identity"])
            self.assertIn("HUB_AND_ACCESS_SHARED_TEMPORARY_SCENE", evidence["missing_evidence"])
            self.assertEqual(evidence["observed_pause"]["loadGeneration"], 2)
            self.assertEqual(evidence["observed_pause"]["frameIndex"], self.city.frame)
            self.assertEqual(evidence["audit_identity"]["save_id"], "sample-plan-save")
        self.assertNotIn("secret", str(self.evidence()))
        self.assertEqual((self.city.nets, self.city.formal(), self.lock_path.exists()), ([], [], False))

    def test_shoreline_keeps_pose_warning_and_native_truncation(self) -> None:
        computed = {"position": {"x": 2802, "y": 49, "z": 1504}, "rotationDegrees": 41,
                    "facesLandToward": {"x": 0.6, "z": 0.8}, "waterSurfaceHeight": 47.1, "snapRadius": 200,
                    "shorelinePlacement": True, "roadAccess": {"reachesRoad": True, "nearestRoad": {"index": 15, "version": 1}}}
        overlap = {"type": "OverlapExisting", "position": computed["position"], "entity": {"index": 55, "version": 2, "prefab": "Medium Road"}}
        self.rewrite(SHORELINE, lambda q, _: {**native("place_shoreline"), "verdict": "blocked", "ok": False,
                                             "input": {"prefab": q["prefab"], "computed": computed}, "errors": [overlap], "errorCount": 1,
                                             "warnings": [], "warningCount": 4, "willDemolish": {"items": [], "count": 3, "truncated": True}})
        self.assertEqual(self.cli("PORT")[0], 0)
        port, = self.evidence()
        self.assertEqual(port["request"]["params"]["x"], 2800)
        self.assertEqual(port["reply"]["input"]["computed"], computed)
        self.assertEqual(port["reply"]["errors"], [overlap])
        self.assertEqual(port["reply"]["warningCount"], 4)
        self.assertEqual(port["reply"]["willDemolish"], {"items": [], "count": 3, "truncated": True})
        self.assertIn("NATIVE_FACILITY_WATER_SIDE_PORT", port["missing_evidence"])
        self.assertNotEqual(self.row("PORT")["state"], pp.OK)

    def test_15_isolation_survives_the_opt_in_projection_without_granting_joint_evidence(self) -> None:
        definitions = pp.definition_evidence
        native_scene = {key: self.city.session[key] for key in definitions.CLOCK if key != "frameIndex"}
        native_scene.update(frameIndex=self.city.frame, count=2088, sha256="a" * 64, definitionsSha256="b" * 64,
                            isolation=definitions.STABLE_ISOLATION)
        scope = preserved(native_scene)
        scope["before"]["unlisted_token"] = "private-material"
        scope["unlisted_token"] = "private-material"
        get = self.city.get

        def get_native(route, query):
            if route == "/ping":
                return {**stable_handshake(), "unlisted_token": "private-material",
                        "capabilities": [*stable_handshake()["capabilities"], "private-material"]}
            reply = get(route, query)
            if route == "/state":
                return {**reply, "simulation": {**reply["simulation"], "effectiveSpeed": 0}}
            return reply
        body = native("place_building")
        body["unchanged"]["residue"]["definitions"] = 2088
        self.rewrite(PLACE, lambda _, __: {**body, "definitionScope": scope})
        with patch.object(self.city, "get", side_effect=get_native):
            self.assertEqual(self.cli("AIR")[0], 0)
        air, = self.evidence()
        self.assertEqual(air["reply"]["definitionScope"], preserved(native_scene))
        self.assertEqual(air["bridge_handshake"], stable_handshake())
        self.assertFalse(air["projection_incomplete"])
        self.assertNotIn("private-material", str(air))
        report = airport.check([self.out], "AIR", 0, "L1#1", 0)
        self.assertEqual(report["status"], "JOINT_NATIVE_EVIDENCE_MISSING")
        self.assertFalse(report["admission_evidence"])
        cleanup, = report["checks"]["protected_objects_and_cleanup"]["native_cleanup"]
        self.assertEqual((cleanup["status"], cleanup["native_definition_baseline"]["count"]), ("PER_CALL_BRIDGE_ISOLATED", 2088))
        self.assertEqual(self.city.formal(), [])

    def test_cache_hit_in_later_variant_does_not_create_native_road_evidence(self) -> None:
        start = {"x": -350, "y": 20, "z": 500}
        self.rewrite(pp.CONNECT, lambda q, reply: {**reply, **native("connect_road"),
                                                  "input": {"prefab": q["prefab"], "start": start,
                                                            "startSnappedTo": {"kind": "junction", "index": 41, "version": 1}}})
        self.assertEqual(self.cli("L1", "AIR", vary={"vary": [{"id": "AIR", "dx": [16]}]})[0], 0)
        base, offset = self.record()["variants"]
        self.assertEqual([call["route"] for call in base["access_evidence"]], [pp.CONNECT, PLACE])
        self.assertEqual([call["route"] for call in offset["access_evidence"]], [PLACE])
        road = base["access_evidence"][0]
        self.assertEqual(road["reply"]["input"]["start"], start)
        self.assertIn("NATIVE_TEMPORARY_NETWORK_ENDPOINTS", road["missing_evidence"])
        self.assertTrue(road["received_at"])
        self.assertEqual(sum(path == pp.CONNECT for path, _ in self.city.posts), 1)

    def test_new_audit_run_never_reuses_incomplete_opt_in_report(self) -> None:
        self.rewrite(PLACE, lambda _, __: (500, {**native("place_building"), "verdict": "failed", "unchanged": {"status": "RESIDUE"}}))
        self.assertEqual(self.cli("AIR")[0], 2)
        original = self.record()
        self.audit(run_id="snap-2")
        self.assertEqual(self.cli("AIR")[0], 2)
        self.assertNotEqual(self.record()["fingerprint"], original["fingerprint"])
        air, = self.evidence()
        self.assertEqual(air["audit_identity"]["run_id"], "snap-2")
        self.assertEqual(sum(path == PLACE for path, _ in self.city.posts), 2)

    def test_detected_residue_retains_failed_response_and_preserves_pause(self) -> None:
        changed = {"status": "RESIDUE", "residue": {"temp": 1, "errorMarkers": 0, "definitions": 0}, "changed": []}
        self.rewrite(PLACE, lambda _, __: (500, {**native("place_building"), "verdict": "failed", "unchanged": changed}))
        code, printed = self.cli("AIR")
        self.assertEqual(code, 2)
        self.assertIn("PREVIEW_LEFT_TRACE", printed)
        air, = self.evidence()
        self.assertEqual((air["http_status"], air["reply"]["unchanged"]), (500, changed))
        self.assertEqual(self.record()["variants"][0]["rows"], {})
        self.assertEqual((self.city.speed, self.lock_path.exists()), (0, False))

    def test_missing_original_fields_remain_missing_and_projection_can_truncate(self) -> None:
        self.city.session = {}
        self.rewrite(PLACE, lambda _, __: (404, {"error": "x" * (pp.ACCESS_MAX_STRING + 5)}))
        self.assertEqual(self.cli("AIR")[0], 0)
        air, = self.evidence()
        self.assertIsNone(air["observed_pause"]["sessionGuid"])
        self.assertNotIn("coverage", air["reply"])
        self.assertNotIn("unchanged", air["reply"])
        self.assertTrue(air["projection_incomplete"])
        self.assertEqual(len(air["reply"]["error"]), pp.ACCESS_MAX_STRING)


if __name__ == "__main__":
    unittest.main()
