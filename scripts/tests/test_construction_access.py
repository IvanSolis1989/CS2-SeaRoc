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
from test_building_regeneration import BEFORE, CLOCK, formal_readback, local_proof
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


def topology_receipt(attachment=True):
    ping, baseline, body = construction_preview()
    ping = attachment_handshake(ping)
    ping["capabilities"].append(scope.definition_evidence.CONSTRUCTION_FOUR_CHECKS_CAPABILITY)
    frontage = dict(zip(("edge", "start", "end"), (ref(*value) for value in FRONTAGE)))
    road = {**frontage, "prefab": ref(140)}
    report = body["constructionScope"]
    report.update(frontage=frontage, root=ref(301), roadTopology={"complete": True, "roads": [road]})
    report["actualImpact"].update(originals=[{"entity": frontage["edge"], "role": "edge", "effect": "UNCHANGED"}], removals=[])
    del report["actualImpact"]["temporaryMarkerCount"]
    if attachment:
        report["access"] = {"schemaVersion": 2, "policy": "APPROVED_FACILITY_FRONTAGE_TOPOLOGY",
                            "status": "APPROVED_FRONTAGE_ATTACHMENT", "root": report["root"], "frontage": frontage,
                            "topologyComplete": True, "bidirectionalVerified": True, "facilityRoadAttached": False,
                            "originalConnections": [{"node": ref(400), "edges": [road["edge"], ref(401)]}],
                            "addedConnections": [{"node": ref(302), "owner": report["root"], "privateEdges": []}]}
    return ping, baseline, body


def physical_service():
    return {"consumer": True, "connected": False, "wanted": 0, "applicability": "REQUIRED", "binding": {"status": "OBSERVED",
            "physicalStatus": "STRUCTURALLY_CONNECTED", "source": "ROAD_SHARED_SINK_EDGE",
            "edge": {"entity": ref(100), "disconnected": False, "adverse": False}}}


def with_tree_removal(preview):
    current = preview["constructionScope"]
    rect = [-5571.998, 1208.002, -5524.002, 1287.998]
    current.update(coverRect=rect, lotRect=rect)
    tree, asset = ref(451), ref(452)
    record = {"entity": tree, "effect": "AUTHORIZED_ORDINARY_REMOVAL", "target": {
              "entity": tree, "state": "EXISTING", "building": False, "ownerComponent": False, "owner": None,
              "position": {"x": -5551, "y": 410, "z": 1248},
              "prefab": {"entity": asset, "name": "Fixture Tree", "status": "OBSERVED"},
              "nativeFlags": {"temporary": False, "deleted": False, "error": False, "override": False, "warning": True},
              "protection": dict.fromkeys(("signaturePrefab", "placeableZonedBuildingPrefab", "placeableZonedInstance",
                                           "uniquePrefab", "uniqueInstance", "nativeComponent"), False)},
              "cover": {"entity": tree, "prefab": asset, "category": "ORDINARY_TREE", "unknownComponent": None,
                        "status": "VERIFIED_NATIVE_REMOVAL_TARGET",
                        "bounds": {"minX": -5552, "minZ": 1247, "maxX": -5551, "maxZ": 1248}}}
    current["actualImpact"].update(removals=[record], existingMarkers=[{**record, "mask": 2},
        {"entity": ref(970), "mask": 2, "effect": "NATIVE_ROAD_DERIVATIVE"}])
    return {"site": SITE, "rect": (-5572, 1208, -5524, 1288),
            "outline": scope._rect_corners((-5572, 1208, -5524, 1288))}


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

    def test_four_checks_use_exact_road_and_actual_effects_without_lane_or_summary_counts(self):
        ping, baseline, preview = topology_receipt()
        stage = {"handshake": ping, "baseline": baseline, "route": "/build/place",
                 "construction_access_authority": {"frontage": FRONTAGE, "four_checks": True, "local": True}}
        preview.update(result={"modified": 842}, warningCount=61, willHide=99)
        scope.confirm_definition_preview(preview, stage)
        original = preview["constructionScope"]
        failures, _, _ = scope._park_preview_failures({}, 200, preview, [], construction=original)
        self.assertFalse(failures)
        apply = {**deepcopy(original), "phase": "apply", "status": "APPLIED_VERIFIED",
                 "coverReadback": {"complete": True, "items": []}}
        apply["accessReadback"] = {**apply["access"], "status": "APPLIED_FRONTAGE_ATTACHMENT_VERIFIED",
                                   "facilityRoadAttached": True, "laneDiagnostics": {"appliedCount": None}}
        apply["access"]["laneDiagnostics"] = {"stagedCount": 13}
        self.assertEqual(scope._construction_readback({"applied": True, "constructionScope": apply}, original,
                                                       stage["construction_access_authority"]), apply)
        for key in ("prefab", "edge", "end"):
            changed = deepcopy(apply)
            changed["roadTopology"]["roads"][0][key]["version"] = 2
            with self.subTest(key=key), self.assertRaises(scope.ScopeRejected):
                scope._construction_readback({"applied": True, "constructionScope": changed}, original, stage["construction_access_authority"])
        changed = deepcopy(apply)
        changed["accessReadback"]["facilityRoadAttached"] = False
        with self.assertRaises(scope.ScopeRejected):
            scope._construction_readback({"applied": True, "constructionScope": changed}, original, stage["construction_access_authority"])
        unknown = deepcopy(preview)
        unknown["constructionScope"]["actualImpact"]["removals"] = [ref(790)]
        with self.assertRaises(scope.ScopeRejected):
            scope.confirm_definition_preview(unknown, stage)
        with self.assertRaises(scope.ScopeRejected):
            scope.confirm_definition_preview({**preview, "errorCount": 1}, stage)

    def test_four_checks_match_original_nearby_roads_without_accepting_route_remap(self):
        nodes = [{"node": ref(index), "trafficLights": True, "approaches": [{"road": ref(996407)}]}
                 for index in (1080565, 1856647)]
        snapshot = {"road_graph": {"roads": [ROAD], "junctions": nodes}}
        live = [{"node": row["node"], "trafficLights": False, "approaches": [], "segmentsConnected": 3} for row in nodes]

        def confirm(roads, junctions=live):
            def read(path, **params):
                return {"area": {key: params[key] for key in ("x", "z", "radius")}, "roadsMatched": len(roads),
                        "roads": roads, "junctions": junctions}
            return scope.pilot._live_graph(read, snapshot, [1080565, 1856647], facility_topology=True)

        self.assertEqual(confirm([ROAD])["junctions"], live)
        new = {**ROAD, "road": ref(997001), "partOfBuilding": True}
        self.assertEqual(len(confirm([ROAD, new])["roads"]), 2)
        for changed in ([], [{**ROAD, "prefab": "Two-lane Road"}], [{**ROAD, "endNode": 1080565}],
                        [ROAD, {**new, "partOfBuilding": False}]):
            with self.subTest(changed=changed), self.assertRaises(scope.pilot.PilotEvidenceError):
                confirm(changed)

    def test_four_checks_ordinary_tree_removal_respects_approved_lot_and_ignores_painted_lane_derivative(self):
        ping, before, preview = topology_receipt(attachment=False)
        site = with_tree_removal(preview)
        current = preview["constructionScope"]
        stage = {"handshake": ping, "baseline": before, "route": "/build/place", "construction_cover_context": lambda: site}
        with patch.object(scope, "_cover_protected_boundaries", return_value=[]):
            scope.confirm_definition_preview(preview, stage)
            with patch.object(scope, "placement_definition_baseline", return_value=before):
                self.assertIn("approvedConstructionRect", scope.definition_apply_param({**stage, "scene": CLOCK}, Mock(return_value=ping)))
        executor = Mock()
        items = scope.inspect_construction_demolition(executor, {"op_id": "fixture"}, current, [])
        executor.inspect_demolition.assert_not_called()
        self.assertEqual([item["kind"] for item in items], ["ordinary_object"])
        failures, requires_approval, effect = scope._park_preview_failures({}, 200, preview, items, construction=current)
        self.assertFalse(failures)
        self.assertTrue(requires_approval)
        self.assertEqual(scope.park_apply_params({"apply_impact": effect}, items), {"approvedDemolition": "451:1"})
        with patch.object(scope, "_cover_protected_boundaries", return_value=[("retained-green", scope._rect_corners((-5553, 1246, -5550, 1249)))]):
            with self.assertRaises(scope.ScopeRejected):
                scope.confirm_definition_preview(preview, stage)
        changed = deepcopy(preview)
        changed["constructionScope"]["actualImpact"]["removals"][0]["target"]["protection"]["uniqueInstance"] = True
        with self.assertRaises(scope.ScopeRejected):
            scope.confirm_definition_preview(changed, stage)
        mark_only = deepcopy(preview)
        mark_only["constructionScope"]["actualImpact"].update(removals=[], existingMarkers=[{"entity": ref(971), "mask": 2,
                                                                                             "effect": "NATIVE_ROAD_DERIVATIVE"}])
        scope.confirm_definition_preview(mark_only, stage)
        self.assertFalse(scope.placement_has_existing_effects(mark_only, construction=mark_only["constructionScope"]))

    def test_ordinary_building_preview_to_dispatch_uses_exact_tree_version_not_legacy_lane_or_counts(self):
        for route, operation in (("/build/place", "place_building"), ("/build/place/roadside", "place_roadside")):
            with self.subTest(route=route):
                self._ordinary_tree_dispatch(route, operation)

    def test_native_tree_planting_point_controls_lot_but_crown_still_checks_protection(self):
        _, _, preview = topology_receipt(attachment=False)
        context = with_tree_removal(preview)
        material = preview["constructionScope"]
        tree = material["actualImpact"]["removals"][0]
        tree["cover"].update(boundaryBasis="NATIVE_TREE_PLANTING_POINT", plantingPoint=dict(tree["target"]["position"]),
                            bounds={"minX": -5555, "minZ": 1241, "maxX": -5520, "maxZ": 1253})
        with patch.object(scope, "_cover_protected_boundaries", return_value=[]):
            self.assertEqual(scope._approved_construction_cover(material, context), tuple(material["coverRect"]))
            only_plant = deepcopy(material)
            del only_plant["actualImpact"]["removals"][0]["target"]["position"]
            self.assertEqual(scope._approved_construction_cover(only_plant, context), tuple(material["coverRect"]))
            self.assertEqual(scope.inspect_construction_demolition(Mock(), {"op_id": "fixture"}, only_plant, [])[0]["at"], [-5551, 1248])
            contradictory_native = deepcopy(material)
            contradictory_native["actualImpact"]["removals"][0]["target"]["position"]["x"] = -5550
            with self.assertRaises(scope.ScopeRejected):
                scope._approved_construction_cover(contradictory_native, context)
            for change in ({"boundaryBasis": None}, {"category": "ORDINARY_PLANT"},
                           {"plantingPoint": {**tree["target"]["position"], "x": -5521}}):
                bad = deepcopy(material)
                bad["actualImpact"]["removals"][0]["cover"].update(change)
                with self.subTest(change=change), self.assertRaises(scope.ScopeRejected):
                    scope._approved_construction_cover(bad, context)
        boundary = scope._rect_corners((-5522, 1245, -5521, 1249))
        with patch.object(scope, "_cover_protected_boundaries", return_value=[("retained-green", boundary)]), self.assertRaises(scope.ScopeRejected):
            scope._approved_construction_cover(material, context)

    def _ordinary_tree_dispatch(self, route, operation):
        ping, baseline, preview = topology_receipt(attachment=False)
        ping["capabilities"].extend((scope.PARK_APPLY_CAPABILITY, scope.GROWABLE_PROTECTION_CAPABILITY))
        site = with_tree_removal(preview)
        preview.update(operation=operation, verdict="needs_approval", warningCount=250, willHide=842,
                       buildingPreviewScope={"formalCreationEligible": False}, buildingPreviewImpact={"modified": None})
        self.assertFalse(scope.definition_evidence.supports_building_preview(ping))
        params = {**APPROVED, "prefab": "CityPark03"}
        state = {"cityName": BEFORE["city_name"], "cityLoaded": True, "isLoading": False, "session": BEFORE["identity"],
                 "simulation": {"paused": True, "selectedSpeed": 0, "effectiveSpeed": 0, "frameIndex": BEFORE["frame"]}}
        step = {"op_id": "ordinary", "source": "ordinary", "route": route, "params": params, "attempts": 0, "state": "pending",
                "result": {}, "expect": {"kind": "building", "prefab": params["prefab"]}}
        job = pe._Run.__new__(pe._Run)
        job.parking_step, job.park_scope, job.pilot_claim = None, None, None
        job.summary, job.order, job.clock, job.sent, job.demolished = {"build_allowed": True}, {"revision": 122}, BEFORE["frame"], 0, []
        job.placement_scene = state
        job.is_definition_tool_route = Mock(return_value=True)
        job.definition_route_mode = Mock(return_value="scoped")
        stage = {"handshake": ping, "baseline": baseline, "scene": scope.local._scene(state), "route": route, "step": step["op_id"],
                 "params": params, "binding": {"original": True}, "construction_cover_context": lambda: site}
        job.prepare_placement_definition = Mock(side_effect=lambda *_: setattr(job, "placement_definition", stage))
        job.site, job.bridge = Mock(), Mock()
        job.site.spots.return_value = []
        job.site.capable.side_effect = lambda name: name in ping["capabilities"]
        job.check_snap, job.check_transit, job.save, job.note_before, job.note_demolished = (Mock() for _ in range(5))
        job.auto_demolition = Mock(side_effect=AssertionError("four-check construction must not consult legacy demolition heuristics"))
        job.tools_idle = Mock(return_value=True)
        job.settle = Mock(return_value=True)
        job.bridge.read.side_effect = lambda path, **_: {"/state": state, "/ping": ping}[path]
        applied = {"applied": True, "scopedDemolitionReadback": {"complete": True, "count": 1,
                   "items": [{"entity": ref(451), "state": "DELETED"}]}}
        job.bridge.call.side_effect = [(200, preview), (200, applied)]
        facts = {"bridge_version": ping["version"], "game_version": "fixture", "stop_lines": {}}
        with patch.object(scope, "_cover_protected_boundaries", return_value=[]), \
                patch.object(scope, "_read_checked", return_value=facts), patch.object(scope, "_park_binding", return_value=stage["binding"]), \
                patch.object(scope, "placement_definition_baseline", return_value=baseline), \
                patch.object(scope, "retest_definition_apply", return_value={"fixture": True}), \
                patch.object(pe, "_check_lock"), patch.object(pe, "_check_order", return_value=({}, {})), \
                patch.object(pe, "_audit_summary", return_value=job.summary):
            self.assertTrue(job.preview(step, params))
            self.assertTrue(job.send(step, {**params, "allowDemolish": True}))
        dispatch = job.bridge.call.call_args_list
        self.assertEqual([call.args[:2] for call in dispatch], [("POST", pe._preview_path(step)), ("POST", route)])
        self.assertEqual(dispatch[1].args[2]["approvedDemolition"], "451:1")
        self.assertEqual(dispatch[1].args[2]["approvedConstructionScope"], preview["constructionScope"]["sceneSha256"])
        self.assertTrue(dispatch[1].args[2]["allowDemolish"])
        self.assertNotIn("approvedOverlapCounts", dispatch[1].args[2])
        self.assertEqual(step["result"]["scoped_demolition_readback"]["items"], applied["scopedDemolitionReadback"]["items"])
        self.assertEqual(step["attempts"], 1)

    def test_construction_demolition_limit_uses_complete_decoded_value_not_legacy_object_count(self):
        refs = [(400 + i, 1) for i in range(21)]
        proof = {"apply_impact": {"demolition": tuple(refs), "four_checks": True}}
        records = [{"entity": ref(*item), "kind": "ordinary_object", "removed": True} for item in refs]
        self.assertEqual(len(scope.park_apply_params(proof, records)["approvedDemolition"].split(",")), 21)
        boundary = [(2_000_000_000 + i, 2_000_000_000) for i in range(46)] + [(2_000_000_046, 1)]
        self.assertEqual(len(scope._construction_demolition_param(boundary, declared_limit=1024)), 1024)
        oversized = [*boundary[:-1], (2_000_000_046, 10)]
        with self.assertRaises(scope.ScopeRejected) as caught:
            scope._construction_demolition_param(oversized, declared_limit=1024)
        self.assertEqual(caught.exception.code, "NATIVE_CONSTRUCTION_DEMOLITION_AUTHORIZATION_TOO_LARGE")
        self.assertEqual((caught.exception.reason["objects"], caught.exception.reason["value_bytes"]), (47, 1025))

    def test_blocked_four_check_preview_cannot_reach_legacy_clear_and_retry(self):
        ping, baseline, preview = topology_receipt(attachment=False)
        blocked = preview["constructionScope"]
        blocked.update(formalStatus="BLOCKED", formalBlockers=[{"field": "material.removal", "reason": "PROTECTED_OBJECT"}])
        preview.update(verdict="blocked", errorCount=1)
        job = pe._Run.__new__(pe._Run)
        job.is_definition_tool_route = Mock(return_value=True)
        stage = {"handshake": ping, "baseline": baseline, "scene": CLOCK, "route": "/build/place", "step": "facility"}
        job.prepare_placement_definition = Mock(side_effect=lambda *_: setattr(job, "placement_definition", stage))
        job.dry_call = Mock(return_value=(200, preview))
        job.clearable, job.tear_down, job.bridge = Mock(), Mock(), Mock()
        job.park_scope = None
        job.parking_step = None
        step = {"op_id": "facility", "route": "/build/place", "expect": {"kind": "building"},
                "result": {}, "state": "pending", "attempts": 0}
        with patch.object(scope, "placement_definition_baseline", return_value=baseline):
            with self.assertRaises(pe.Halt):
                job.preview(step, APPROVED)
        job.clearable.assert_not_called()
        job.tear_down.assert_not_called()
        job.bridge.call.assert_not_called()
        self.assertEqual((step["state"], step["attempts"]), ("pending", 0))

    def test_frontage_main_networks_do_not_prove_actual_facility_service_or_nonapplicability(self):
        _, _, body = topology_receipt(attachment=False)
        construction = body["constructionScope"]
        utility = formal_readback(local_proof())["frontageUtilities"]
        utility.update(dict(zip(("road", "start", "end"), (ref(*value) for value in FRONTAGE))))
        utility["facility"] = {"entity": construction["root"], "bound": True,
                               "services": {name: physical_service() for name in scope.PARKING_NETWORKS}}
        readback = {"frontageUtilities": utility}
        self.assertIs(scope._construction_facility_utilities(readback, construction, CLOCK), utility)
        sewage = utility["facility"]["services"]["sewage"]
        sewage.update(consumer=False, connected=None, applicability="NOT_APPLICABLE", declaredDemand=0)
        with self.assertRaises(scope.ScopeRejected):
            scope._construction_facility_utilities(readback, construction, CLOCK)
        sewage["applicabilitySource"] = "Game.Prefabs.ConsumptionData"
        self.assertIs(scope._construction_facility_utilities(readback, construction, CLOCK), utility)
        utility["facility"]["services"]["electricity"]["binding"]["edge"]["disconnected"] = True
        utility["networks"]["water"]["status"] = "DISCONNECTED"
        with self.assertRaises(scope.ScopeRejected) as refused:
            scope._construction_facility_utilities(readback, construction, CLOCK)
        self.assertEqual({row["network"] for row in refused.exception.reason["checks_failed"]}, {"electricity", "water"})

    def test_later_service_readback_keeps_unknown_order_unchanged_and_rejects_another_load(self):
        ping, before, preview = topology_receipt(attachment=False)
        original = preview["constructionScope"]
        applied = {**original, "phase": "apply", "status": "APPLIED_VERIFIED", "coverReadback": {"complete": True, "items": []}}
        ack = {**formal_readback(), "sceneSha256": original["sceneSha256"], "root": original["root"], "facilityRoadAttached": True}
        body = {**preview, "applied": True, "constructionScope": applied, "buildingRegenerationReadback": ack}
        step = {"state": "unknown", "result": {"placement_definition_baseline": before, "placement_construction": original,
                                                 "response": {"status": 200, "body": body}}}
        identity = {**BEFORE["identity"], "sessionGuid": before["sessionGuid"], "loadGeneration": before["loadGeneration"],
                    "loadedFrameIndex": 1, "editsSinceCheckpoint": before["editsSinceCheckpoint"] + 1}
        state = {"cityLoaded": True, "isLoading": False, "session": identity, "simulation": {"paused": True,
                 "selectedSpeed": 0, "effectiveSpeed": 0, "frameIndex": before["frameIndex"] + 91}}
        edge, start, end = (original["frontage"][key] for key in ("edge", "start", "end"))
        raw = {**scope.definition_evidence.scene_stamp(state), "sameFrame": True, "simulationPaused": True,
               "road": {"entity": edge, "start": {"entity": start}, "end": {"entity": end}, "prefabEntity": ref(140)},
               "networks": formal_readback(local_proof())["frontageUtilities"]["networks"],
               "attachments": {"roadBuildings": {"complete": True, "count": 1, "items": [
                   {"entity": original["root"], "bound": True, "services": {name: physical_service() for name in scope.PARKING_NETWORKS}}]}}}
        original_step = deepcopy(step)
        reader = Mock(side_effect=lambda path, **params: {"/ping": ping, "/state": state, "/city/road-utility-evidence": raw}[path])
        outcome = scope.readback_construction_facility_services(step, reader)
        self.assertEqual(outcome["facility"]["entity"], original["root"])
        self.assertEqual(step, original_step)
        self.assertEqual([call.args[0] for call in reader.call_args_list],
                         ["/ping", "/state", "/city/road-utility-evidence", "/state"])
        identity["loadGeneration"] += 1
        with self.assertRaises(scope.ScopeRejected):
            scope.readback_construction_facility_services(step, reader)


if __name__ == "__main__":
    unittest.main()
