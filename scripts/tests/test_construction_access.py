"""The approved facility's new access is separate from existing road changes."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import city_plan
import order_scope as scope
import plan_executor as pe
from test_construction_scope import construction_preview


def ref(index, version=1):
    return {"index": index, "version": version}


FRONTAGE = ((996407, 1), (1080565, 1), (1856647, 1))
START = {"x": -5632, "y": 410.631256, "z": 1200}
END = {"x": -5464, "y": 410.631256, "z": 1200}
ROAD = {"road": ref(996407), "prefab": "Small Road", "partOfBuilding": False, "startNode": 1080565, "endNode": 1856647,
        "start": START, "end": END, "length": 168, "controls": [-5576, 410.631256, 1200, -5520, 410.631256, 1200]}
SITE = city_plan.Site((-5548, 1248), 180, (48, 80))
APPROVED = {"prefab": "ParkingHall02", "x": -5548, "z": 1248, "rotation": 180}


def frontend_packet(frontage, root, port, point, *, mode, applied=False):
    return {"schemaVersion": 1, "status": "APPLIED_FRONTAGE_ATTACHMENT_VERIFIED" if applied else "APPROVED_FRONTAGE_ATTACHMENT",
            "root": ref(root), "frontage": frontage, "frontageLot": {"halfWidth": 24, "halfDepth": 40},
            "topologyComplete": True, "bidirectionalVerified": True,
            "originalConnections": [{"node": ref(800), "curvePosition": 0.23, "edges": [frontage["edge"], ref(802)]}],
            "addedConnections": [{"node": ref(port), "owner": ref(root), "prefab": ref(701), "position": point,
                                  "frontagePoint": point, "curvePosition": 0.5, "parameterKind": "NATIVE_BEZIER_T",
                                  "requiredModes": [mode], "privateEdges": [ref(port + 1)]}],
            "entryAndExitVerified": applied, "permanentVehiclePathVerified": applied and mode == "VEHICLE",
            "permanentPedestrianPathVerified": applied and mode == "PEDESTRIAN",
            "vehicleLanes": ([ref(port + 5)] if mode == "VEHICLE" else []) if applied else None,
            "pedestrianLanes": ([ref(port + 5)] if mode == "PEDESTRIAN" else []) if applied else None}


def attachment_handshake(ping):
    return {**ping, "capabilities": [*ping["capabilities"], scope.definition_evidence.CONSTRUCTION_ATTACHMENT_CAPABILITY]}


class ConstructionAccessTests(unittest.TestCase):
    def test_road_parameter_must_be_in_front_of_this_facility_not_elsewhere_on_the_same_road(self):
        current = {"frontage": FRONTAGE, "road": ROAD, "width": 16, "site": SITE}
        self.assertEqual(scope.construction_access_t(current, 0.5), (-5548, 1200))
        for t in (0, 1, 0.9, 0.1, True):
            with self.subTest(t=t), self.assertRaises(scope.ScopeRejected):
                scope.construction_access_t(current, t)
        with self.assertRaises(scope.ScopeRejected):
            scope.construction_access_t({**current, "site": city_plan.Site(SITE.at, 0, SITE.size)}, 0.5)

    def test_only_current_expected_pose_can_receive_the_versioned_frontage_argument(self):
        facility = {"id": "PK-W1", "phase": 104, "place": "free", **APPROVED}
        order = {"phase": 104}
        step = {"source": "PK-W1", "op_id": "PK-W1", "route": "/build/place", "params": APPROVED,
                "expect": {"kind": "building", "prefab": APPROVED["prefab"]}}
        plan = {"facilities": [facility], "prefabs": {"Small Road": {"network": {"width": 16}}}}
        frozen = {"road_graph": {"roads": [ROAD], "junctions": [{"node": ref(1080565)}, {"node": ref(1856647)}]}}
        scene = {"frame": 10}
        scope_before = {"scene": scene, "binding": {"test": True}, "traffic_snapshot": frozen,
                        "report": {"step": "PK-W1", "frontage_roads": ["996407:1"]}}
        layout = lambda: (None, None, {}, {"PK-W1": SITE})
        with patch.object(scope, "_park_binding", return_value=scope_before["binding"]):
            for changed in ({"x": -5549}, {"rotation": 0}, {"prefab": "Other"}):
                with self.subTest(changed=changed), self.assertRaises(scope.ScopeRejected):
                    scope.construction_access_authority(plan, order, step, {**APPROVED, **changed}, scene,
                                                        layout, Mock(), local_scope=scope_before)
            access = scope.construction_access_authority(plan, order, step, APPROVED, scene, layout, Mock(), local_scope=scope_before)
        self.assertEqual(access["frontage"], FRONTAGE)
        job = pe._Run.__new__(pe._Run)
        ping, _, _ = construction_preview()
        job.placement_definition = {"route": "/build/place", "construction_access_authority": access,
                                    "handshake": attachment_handshake(ping)}
        job.bridge = Mock()
        job.bridge.call.return_value = (200, {})
        job.dry_call("/build/preview/place", APPROVED)
        job.bridge.call.assert_called_once_with("POST", "/build/preview/place", {**APPROVED, "approvedConstructionFrontage": "996407:1"})
        self.assertNotIn("approvedConstructionFrontage", APPROVED)
        job.placement_definition["handshake"] = ping
        with self.assertRaises(pe.Halt):
            job.dry_call("/build/preview/place", APPROVED)
        self.assertEqual(job.bridge.call.call_count, 1)

    def test_nonparking_public_entrance_binds_actual_curve_signed_pose_and_permanent_pedestrian_path(self):
        site = city_plan.Site((48, 50), 270, (48, 80))
        params = {"prefab": "CityPark03", "x": 48, "z": 50, "rotation": 270}
        item = {"id": "CITY-GREEN", "phase": 47, "place": "free", **params}
        step = {"source": item["id"], "op_id": item["id"], **city_plan._facility_step({}, item, site)}
        plan = {"facilities": [item], "prefabs": {"Small Road": {"network": {"width": 16}}}}
        a, b = {"x": 0, "y": 100, "z": -34}, {"x": 0, "y": 100, "z": 134}
        road = {**ROAD, "start": a, "end": b, "controls": [0, 100, 22, 0, 100, 78]}
        nodes = [{"node": ref(index), "position": position, "trafficLights": False, "roundabout": False,
                  "outsideConnection": False, "roadsConnected": 1, "segmentsConnected": 1, "partOfBuilding": False,
                  "approaches": [{"road": road["road"]}]}
                 for index, position in ((road["startNode"], a), (road["endNode"], b))]
        session = {"sessionGuid": "fixture", "loadGeneration": 4, "instigatorGuid": "fixture-o", "loadedFrameIndex": 12,
                   "editsSinceCheckpoint": 0}
        state = {"cityName": "fixture-city", "session": session, "simulation": {"frameIndex": 32, "paused": True}}
        scene = scope.local._scene(state)
        snapshot = {"road_graph": {"roads": [road], "junctions": nodes}, "state": state, "terrain": {}}
        old_ping, before, body = construction_preview()
        ping = attachment_handshake(old_ping)

        def read(path, **params):
            if path == "/ping":
                return ping
            self.assertEqual(path, scope.sc.ROAD_GRAPH_PATH)
            coordinates = {key: params[key] for key in ("x", "z", "radius")}
            return {"area": coordinates, "roadsMatched": 1, "roads": [road], "junctions": nodes, "curves": [road["controls"]]}

        layout = lambda: (None, None, {}, {item["id"]: site})
        with patch.object(scope.sc, "_terrain_height_at", return_value=(100, "fixture-grid")):
            authority = scope.construction_access_authority(plan, {"phase": 47}, step, params, scene, layout, read,
                                                            snapshot=lambda: snapshot)
            for changed in ({"x": 49}, {"rotation": 90}):
                with self.subTest(changed=changed), self.assertRaises(scope.ScopeRejected):
                    scope.construction_access_authority(plan, {"phase": 47}, step, {**params, **changed}, scene, layout, read,
                                                        snapshot=lambda: snapshot)
        frontage = dict(zip(("edge", "start", "end"), (ref(*value) for value in FRONTAGE)))
        proof = body["constructionScope"]
        proof.update(frontage=frontage, root=ref(2000),
                     access=frontend_packet(frontage, 2000, 2100, {"x": 0, "y": 100, "z": 50}, mode="PEDESTRIAN"))
        proof["actualImpact"]["originals"] = [{"entity": frontage["edge"], "role": "edge", "effect": "UNCHANGED", "reportedModified": True}]
        stage = {"route": "/build/place", "baseline": before, "handshake": ping, "scene": scene,
                 "construction_access_authority": authority}
        with self.assertRaises(scope.ScopeRejected):
            scope.confirm_definition_preview(body, {**stage, "handshake": old_ping})
        scope.confirm_definition_preview(body, stage)
        with patch.object(scope, "placement_definition_baseline", return_value=before):
            self.assertEqual(scope.definition_apply_param(stage, read)["approvedConstructionFrontage"], "996407:1")
            with self.assertRaises(scope.ScopeRejected):
                scope.definition_apply_param(stage, lambda path, **params: old_ping if path == "/ping" else read(path, **params))
        packet = {"x": 0, "y": 100, "z": 50}
        applied = {**deepcopy(proof), "status": "APPLIED_VERIFIED", "phase": "apply", "root": ref(3000),
                   "access": frontend_packet(frontage, 3000, 3100, packet, mode="PEDESTRIAN"),
                   "accessReadback": frontend_packet(frontage, 3000, 3100, packet, mode="PEDESTRIAN", applied=True),
                   "coverReadback": {"complete": True, "items": []}}
        self.assertEqual(scope._construction_readback({"constructionScope": applied, "applied": True}, proof, authority), applied)
        for loss in ({"permanentPedestrianPathVerified": False}, {"pedestrianLanes": []}, {"entryAndExitVerified": False},
                     {"root": ref(4000)}, {"originalConnections": []}):
            with self.subTest(loss=loss), self.assertRaises(scope.ScopeRejected):
                changed = {**applied, "accessReadback": {**applied["accessReadback"], **loss}}
                scope._construction_readback({"constructionScope": changed, "applied": True}, proof, authority)
        for change in ({"curvePosition": 0.9}, {"frontagePoint": {**packet, "z": 51}}, {"owner": frontage["end"]}):
            bad = deepcopy(body)
            bad["constructionScope"]["access"]["addedConnections"][0].update(change)
            with self.subTest(change=change), self.assertRaises(scope.ScopeRejected):
                scope.confirm_definition_preview(bad, stage)

    def test_endpoint_graph_excludes_only_the_verified_public_mid_edge_arm(self):
        snapshot = {"roads": [ROAD], "junctions": [{"node": ref(1080565)}, {"node": ref(1856647)}]}
        road = {"road": ref(9101), "startNode": 9100, "endNode": 9102, "partOfBuilding": True}
        new = {(9101, 1): (((9100, 1), (9102, 1)), (2, 1))}
        attachment = {"addedConnections": [{"node": ref(9100), "privateEdges": [ref(9101)]}]}
        now = {"roads": [ROAD, road], "junctions": [*snapshot["junctions"], {"node": ref(9100), "roadsConnected": 2},
                                                   {"node": ref(9102), "roadsConnected": 1}]}
        allow, check = scope._internal_road_checks(snapshot, new, attachment=attachment)
        with self.assertRaises(scope.ScopeRejected):
            check(snapshot)
        self.assertTrue(allow(road, {}))
        check(now)
        for edit in ({"roadsConnected": 3}, {"node": ref(9100, 2)}):
            bad = deepcopy(now)
            bad["junctions"][-2].update(edit)
            with self.subTest(edit=edit), self.assertRaises(scope.ScopeRejected):
                check(bad)
        allow, check = scope._internal_road_checks(snapshot, new)
        self.assertTrue(allow(road, {}))
        with self.assertRaises(scope.ScopeRejected):
            check(now)

    def test_clean_refusal_retains_every_native_reason_without_claiming_an_unverified_cleanup(self):
        ping, baseline, body = construction_preview()
        rows = [{"entity": ref(50 + i), "field": field, "reason": reason, "role": role} for i, (field, reason, role) in enumerate((
            ("access.owner", "NATIVE_ACCESS_FOREIGN_SUBNET", "node"),
            ("access.preserve", "NATIVE_ACCESS_ORIGINAL_MISSING", "edge"),
            ("access.preserve", "NATIVE_ACCESS_ORIGINAL_MISSING", "edge"),
        ))]
        body["constructionScope"].update(formalStatus="BLOCKED", formalBlockers=rows)
        body["nativeCause"] = rows[0]
        stage = {"handshake": ping, "baseline": baseline, "scene": {"frame": 22}}
        with patch.object(scope, "placement_definition_baseline", return_value=baseline) as fresh:
            verified = scope.confirm_construction_preview_refusal_clean(body, stage, Mock())
            fresh.assert_called_once()
        refusal = scope.native_building_failure(body, None, stage["scene"], cleanup_verified=verified)
        self.assertTrue(refusal["recovery"]["cleanup_verified"])
        self.assertEqual(refusal["formal_blockers"]["details"]["body"], rows)
        self.assertEqual([(row["reason"], row["count"]) for row in refusal["formal_blockers"]["groups"]],
                         [("NATIVE_ACCESS_FOREIGN_SUBNET", 1), ("NATIVE_ACCESS_ORIGINAL_MISSING", 2)])
        pending = deepcopy(body)
        pending["nativeHandbackPending"] = True
        pending["constructionScope"]["ownedCleanupVerified"] = False
        read = Mock(side_effect=AssertionError("an unacknowledged refusal cannot claim cleanup"))
        self.assertFalse(scope.confirm_construction_preview_refusal_clean(pending, stage, read))
        self.assertTrue(scope.native_building_failure(pending, None, stage["scene"])["recovery"]["fenced"])
        read.assert_not_called()

    def test_large_refusal_reads_raw_cleanup_and_lists_all_reason_groups_once(self):
        ping, before, body = construction_preview()
        rows = [{"entity": ref(50 + number), "role": "edge", "field": f"access.check[{number % 3}]",
                 "reason": "NATIVE_ACCESS_REFUSAL_" + str(number % 3)} for number in range(3000)]
        body.update(error="scoped_creation_definitions_refused", nativeCause=rows[0])
        body["constructionScope"].update(formalStatus="BLOCKED", formalBlockers=rows)
        job = pe._Run.__new__(pe._Run)
        job.parking_step = True
        job.park_scope = {"report": {"step": "PK-W1"}, "scene": {"frame": 22}}
        job.placement_definition = {"handshake": ping, "baseline": before, "scene": job.park_scope["scene"]}
        job.bridge = Mock()
        job.save = Mock()
        step = {"result": {}, "state": "pending", "attempts": 0}
        with patch.object(scope, "park_preview_diagnostic", return_value={"classified_objects": {}}), \
                patch.object(scope, "confirm_park_scene"), patch.object(scope, "placement_definition_baseline", return_value=before):
            with self.assertRaises(pe.Halt):
                job.preview_scoped_park(step, "/build/preview/place", APPROVED, received=(409, body))
        diagnostic = step["result"][scope.PARK_PREVIEW_DIAGNOSTIC]
        self.assertFalse(diagnostic["response"]["complete"])
        self.assertTrue(diagnostic["native_failure"]["recovery"]["cleanup_verified"])
        blockers = diagnostic["native_failure"]["formal_blockers"]
        self.assertEqual(blockers["count"], len(rows))
        self.assertEqual([row["count"] for row in blockers["groups"]], [1000, 1000, 1000])
        self.assertGreater(blockers["details"]["omitted_count"], 0)
        self.assertEqual(len(blockers["details"]["body"]) + blockers["details"]["omitted_count"], len(rows))
        self.assertEqual((step["state"], step["attempts"]), ("pending", 0))
        job.bridge.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
