import copy
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timezone
from math import hypot
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import order_scope as scope
import pilot_evidence as pilot
import plan_executor as pe
import definition_evidence
import test_definition_evidence as native_definition
import test_order_scope as existing
import test_pilot_evidence as native_traffic
import test_road_utility_evidence as native_utility


ORDER = {"save_id": "sample-save", "proposal_id": "sample-plan", "phase": 3, "run_id": "test",
         "wo_id": "sample-plan-p03", "synthetic": False, "revision": 8, "snapshot_frame": 100,
         "plan_sha256": "a" * 64}
STEP = {"op_id": "parking-a", "params": {"prefab": "ParkingHall02"}}
BASE = "pre_wo_slot_3"


def state(frame):
    return {"cityName": "test city", "cityLoaded": True, "isLoading": False,
            "session": {"sessionGuid": "test save", "loadGeneration": 2, "instigatorGuid": "test bridge",
                        "loadedFrameIndex": 0, "editsSinceCheckpoint": 0,
                        "lastSave": {"status": "completed", "name": BASE, "frameIndex": frame}},
            "simulation": {"paused": True, "selectedSpeed": 0, "effectiveSpeed": 0, "frameIndex": frame,
                           "forcedPause": None, "forcedPauseKnown": True, "autoPauseTargetFrame": 0}}


def snapshot():
    initial = state(100)
    return {"state": initial, "source": "cs2mcp-bridge", "collector": "capture_snapshot.py",
            "coverage": {"scope": "full", "complete": True, "problems": [], "start_frame": 100, "end_frame": 100,
                         "start_paused": True, "end_paused": True, "session_start": initial["session"],
                         "session_end": initial["session"]}}


class ParkingShortWindowTests(unittest.TestCase):
    def test_second_frame_baseline_and_paused_load_are_bound(self):
        current = state(150)
        city_key = scope.work_order_lock.city_key(ORDER["save_id"], False)
        ledger = {"slots": {BASE: {**ORDER, "frame": 150, "session_guid": "test save", "saved_at": "time"}},
                  "cities": {city_key: {"session_guid": "test save", "city_name": "test city", "revision_floor": 7}}}
        files = {"saves": [{"name": BASE, "valid": True, "local": True, "lastModified": "time"}]}

        def verify(live):
            def read(path):
                return {"/state": live, "/game/saves": files}[path]

            with patch.object(scope.work_order_lock, "read_ledger", return_value=ledger):
                return scope._parking_window_scene(ORDER, snapshot(), read, 200, BASE)

        scene, label = verify(current)
        self.assertEqual((scene["frame"], label), (150, BASE))
        for block, field, value, code in (
            ("session", "loadGeneration", 3, "ORDER_SCOPE_SCENE"),
            ("session", "instigatorGuid", "other bridge", "ORDER_SCOPE_SCENE"),
            ("session", "editsSinceCheckpoint", 1, "ORDER_SCOPE_BASELINE"),
            ("simulation", "forcedPause", "popup", "ORDER_SCOPE_SCENE"),
            ("simulation", "forcedPauseKnown", False, "ORDER_SCOPE_SCENE"),
            ("simulation", "autoPauseTargetFrame", 180, "ORDER_SCOPE_SCENE"),
            ("simulation", "autoPauseTargetFrame", False, "ORDER_SCOPE_SCENE"),
            ("simulation", "frameIndex", 201, "ORDER_SCOPE_SCENE"),
            ("simulation", "frameIndex", 99, "ORDER_SCOPE_SCENE"),
            ("session", "lastSave", {"status": "completed", "name": BASE, "frameIndex": 100}, "ORDER_SCOPE_BASELINE"),
        ):
            live = copy.deepcopy(current)
            live[block][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(scope.ScopeRejected) as raised:
                verify(live)
            self.assertEqual(raised.exception.code, code)
        ledger["cities"][city_key]["session_guid"] = "different city with same name"
        with self.assertRaises(scope.ScopeRejected) as raised:
            verify(current)
        self.assertEqual(raised.exception.code, "ORDER_SCOPE_IDENTITY")

    def test_second_window_requires_named_original_work_and_same_ordinary_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            approval = Path(folder) / "sample-plan.approval.json"
            approval.write_text('{}', encoding="utf-8")
            order = {**ORDER, "approval": str(approval)}
            sidecar = approval.with_name("sample-plan.parking-short-window.json")
            template = scope.parking_short_window_template(order, STEP)
            sidecar.write_text(json.dumps(template), encoding="utf-8")
            with self.assertRaises(scope.ScopeRejected):
                scope.parking_short_window_authorization(order, STEP)
            sidecar.write_text(json.dumps({**template, "approved_by": "mayor", "evidence": "approved this step"}),
                               encoding="utf-8")
            self.assertEqual(scope.parking_short_window_authorization(order, STEP), scope.zp.sha(sidecar))
            for alternative in ({**order, "phase": 4}, {**order, "save_id": "other"}, {**order, "plan_sha256": "b" * 64}):
                with self.assertRaises(scope.ScopeRejected):
                    scope.parking_short_window_authorization(alternative, STEP)
            with self.assertRaises(scope.ScopeRejected):
                scope.parking_short_window_authorization(order, {**STEP, "op_id": "parking-b"})
            approval.write_text('{"changed":true}', encoding="utf-8")
            with self.assertRaises(scope.ScopeRejected):
                scope.parking_short_window_authorization(order, STEP)

        lock = {**ORDER, "owner": "builder-ops", "timestamp": "time", "pid": 111, "token": "one-test-token"}
        with patch.object(scope.work_order_lock, "read_lock", return_value=lock):
            self.assertEqual(scope._parking_window_lock(ORDER), lock)
        for unsafe in (None, {**lock, "run_id": "old"}, {**lock, scope.work_order_lock.LOCAL_TRAFFIC_FIX: {}}):
            with patch.object(scope.work_order_lock, "read_lock", return_value=unsafe), self.assertRaises(scope.ScopeRejected):
                scope._parking_window_lock(ORDER)

        proof = {"report": {"authorization_sha256": "same document", "lock_fingerprint": scope._parking_lock_fingerprint(lock)}}
        with patch.object(scope, "parking_short_window_authorization", return_value="same document"), \
                patch.object(scope.work_order_lock, "read_lock", return_value={**lock, "token": "another-test-token"}), \
                self.assertRaises(scope.ScopeRejected) as raised:
            scope.confirm_parking_window(ORDER, STEP, proof, None)
        self.assertEqual(raised.exception.code, "ORDER_SCOPE_LOCK")

    def test_historical_road_precision_does_not_make_historical_traffic_current(self):
        original = {**snapshot(), "city_facts": {"frameIndex": 100, "bridgeVersion": "0.9.0-searoc.13",
                                                 "gameVersion": "test version"}}
        current = {**original["city_facts"], "frameIndex": 150}
        scene = {"frame": 150}
        self.assertTrue(pilot._same_native_length_source(original, current, scene=scene))
        self.assertFalse(pilot._same_native_length_source(original, original["city_facts"], scene=scene))
        self.assertFalse(pilot._same_native_length_source(original, {**current, "bridgeVersion": "0.9.0-searoc.12"}, scene=scene))

    def test_current_bottleneck_requires_verified_owner_and_safe_location(self):
        def ref(index):
            return {"index": index, "version": 1}

        graph = {"roads": [{"road": ref(10), "startNode": 1, "endNode": 2},
                           {"road": ref(11), "startNode": 2, "endNode": 3}],
                 "junctions": [{"node": ref(i)} for i in (1, 2, 3)]}
        proof = {"route_nodes": [1], "frontage_roads": ["10:1"]}
        site = SimpleNamespace(cells=[(0, 0), (8, 8)], front=(4, 16))

        def verify(owner, position):
            def read(*args, **kwargs):
                return {"area": None, "bottlenecks": {"count": 1, "items": [{"owner": ref(owner), "position": position}]}}

            return scope._parking_current_incidents({"road_graph": graph}, proof, site, read)

        far, near = {"x": 150, "z": 150}, {"x": 4, "z": 16}
        self.assertEqual(verify(11, far), ["11:1"])
        for owner, point in ((10, far), (11, near), (99, far), (11, {})):
            with self.subTest(owner=owner, point=point), self.assertRaises(scope.ScopeRejected):
                verify(owner, point)

    def test_current_service_accepts_imports_but_rejects_unsatisfied_or_stale_readings(self):
        power = {"production": 10, "consumption": 20, "fulfilledConsumption": 20, "import": 10, "export": 0}
        water = {"pumps": {"capacity": 0}, "outlets": {"capacity": 25}, "freshConsumption": 12,
                 "sewageConsumption": 12, "freshFulfilledConsumption": 12, "sewageFulfilledConsumption": 12,
                 "freshImport": 12, "freshExport": 0, "sewageExport": 0}
        facts = {"stalenessWarning": None, "cityName": "test city", "simulationPaused": True, "frameIndex": 150,
                 "bridgeVersion": "0.9.0-searoc.13", "gameVersion": "test version"}

        def verify():
            with patch.object(scope.city_facts, "validate_block", return_value=[]), \
                    patch.object(scope.city_facts, "sections", return_value={"electricity": power, "water": water}):
                return scope._parking_capacity(lambda *a, **kw: facts, scope.local._scene(state(150)), facts)

        electricity = verify()["electricity"]
        self.assertEqual(electricity["outside"]["import"], 10)
        self.assertEqual(electricity["status"], "CURRENT_DEMAND_FULFILLED")
        power["fulfilledConsumption"] = 19
        with self.assertRaises(scope.ScopeRejected):
            verify()
        power["fulfilledConsumption"] = 20
        facts["frameIndex"] = 100
        with self.assertRaises(scope.ScopeRejected):
            verify()

    def test_all_zero_service_requires_actual_activity_or_a_verified_zero_population(self):
        power = {"production": 0, "consumption": 0, "fulfilledConsumption": 0, "import": 0, "export": 0}
        water = {"pumps": {"capacity": 0}, "outlets": {"capacity": 0}, "freshConsumption": 0,
                 "sewageConsumption": 0, "freshFulfilledConsumption": 0, "sewageFulfilledConsumption": 0}
        facts = {"stalenessWarning": None, "cityName": "test city", "simulationPaused": True, "frameIndex": 150,
                 "bridgeVersion": "0.9.0-searoc.15", "gameVersion": "test version"}
        overview = {"cityName": "test city", "simulationPaused": True, "population": 120, "populationWithMoveIn": 120}

        def read(path, **params):
            return {"/city/facts": facts, "/city/overview": overview}[path]

        def verify():
            with patch.object(scope.city_facts, "validate_block", return_value=[]), \
                    patch.object(scope.city_facts, "sections", return_value={"electricity": power, "water": water}):
                return scope._parking_capacity(read, scope.local._scene(state(150)), facts)

        with self.assertRaises(scope.ScopeRejected) as rejected:
            verify()
        self.assertEqual(rejected.exception.code, "ORDER_SCOPE_CAPACITY")
        self.assertEqual(rejected.exception.reason["network"], "electricity")

        power["transformers"] = {"throughput": 15}
        water["freshImport"] = 5
        water["outlets"]["lastProcessed"] = 7
        observed = verify()
        self.assertEqual(observed["electricity"]["native_activity"], {"transformer_throughput": 15})
        self.assertEqual(observed["water"]["native_activity"], {"import": 5})
        self.assertEqual(observed["sewage"]["native_activity"], {"last_processed": 7})
        self.assertTrue(all(network["status"] == "NATIVE_ACTIVITY_OBSERVED_NO_REPORTED_DEMAND" for network in observed.values()))

        del power["transformers"]
        power["import"] = 9
        self.assertEqual(verify()["electricity"]["native_activity"], {"import": 9})

        power["import"] = 0
        overview.update(population=0, populationWithMoveIn=4)
        with self.assertRaises(scope.ScopeRejected):
            verify()
        overview["populationWithMoveIn"] = 0
        self.assertEqual(verify()["electricity"]["status"], "NO_REPORTED_DEMAND_CITY_POPULATION_ZERO")

    def test_preview_never_posts_when_player_activates_a_tool(self):
        tools = {"activeTool": "DefaultToolSystem", "residue": {"definitions": 0, "temp": 0, "errorMarkers": 0},
                 "hubPreviewCleanupPending": False, "hubPreviewCleanupNeedsReload": False,
                 "tools": [{"tool": name, "stage": "Idle", "active": False} for name in scope.PARKING_BRIDGE_TOOLS]}
        scope.parking_idle(lambda _: tools, strict=True)
        scope.parking_idle(lambda _: {k: v for k, v in tools.items() if k != "activeTool"})
        job = object.__new__(pe._Run)
        job.parking_step, job.park_scope = "parking-a", {"report": {"audit_frame": 100}, "scene": {}}
        step = {"route": "/build/place", "expect": {"kind": "building"}}
        for status in ({**tools, "activeTool": "ZoneToolSystem"},
                       {**tools, "tools": [{**tools["tools"][0], "active": True}, *tools["tools"][1:]]}):
            job.bridge = SimpleNamespace(read=lambda _: status)
            with patch.object(job, "dry_call") as post, self.assertRaises(pe.Halt) as raised:
                job.preview_scoped_park(step, "/build/preview/place", {})
            self.assertEqual(raised.exception.code, "ORDER_SCOPE_TOOLS")
            post.assert_not_called()

    def test_building_road_exception_is_spatial_and_excludes_real_network_dependencies(self):
        def road(z, first=3, building=True):
            return {"startNode": first, "endNode": first + 1, "partOfBuilding": building, "prefab": "Road",
                    "start": {"x": 0, "z": z}, "end": {"x": 10, "z": z},
                    "controls": [2, 1, z, 8, 1, z]}

        frontage = road(0, 1, False)
        site = SimpleNamespace(cells=[(0, 5), (10, 20)], front=(5, 3))
        plan = {"prefabs": {"Road": {"network": {"width": 4}}}}

        def independent(candidate):
            return scope._parking_unrelated_building_road(candidate, {}, site, plan, frontage)

        self.assertTrue(independent(road(32)))
        self.assertFalse(independent(road(32, first=2)))
        self.assertFalse(independent(road(32, building=False)))
        self.assertFalse(independent(road(19)))
        self.assertFalse(independent({**road(32), "controls": [2, 1, 8, 8, 1, 32]}))
        self.assertFalse(independent({**road(32), "controls": None}))

    def test_verify_and_dispatch_only_the_named_step_with_the_new_paused_frame(self):
        self.exercise_named_parking_window()

    def test_pk_w1_37_step_order_dispatches_with_2088_preserved_native_definitions(self):
        self.exercise_named_parking_window(stable_count=2088)

    def test_pk_w1_37_step_order_dispatches_once_with_19_definitions_and_ui_handoff(self):
        self.exercise_named_parking_window(stable_count=19, ui_handoff=True)

    def test_pk_w1_37_step_order_requires_and_preserves_the_17_native_window(self):
        self.exercise_named_parking_window(stable_count=68, ui_handoff=True, window=True)

    def test_pk_w1_18_requires_formal_placement_evidence_and_only_dispatches_one_step(self):
        self.exercise_named_parking_window(stable_count=15, ui_handoff=True, window=True, building_preview=True)

    def test_pk_w1_18_never_resends_a_dispatched_native_refusal_with_cleanup_pending(self):
        self.exercise_named_parking_window(stable_count=15, ui_handoff=True, window=True, building_preview=True, fenced_apply=True)

    def test_pk_w1_ui_handoff_retains_the_unrelated_deadlock_and_original_pause(self):
        self.exercise_named_parking_window(stable_count=19, ui_handoff=True, incident=True)

    def test_pk_w1_dispatch_keeps_the_real_remote_deadlock_and_does_not_resume(self):
        self.exercise_named_parking_window(stable_count=2088, incident=True)

    def test_pk_w1_refuses_a_deadlock_that_reaches_its_frontage_after_verify(self):
        self.exercise_named_parking_window(stable_count=2088, incident=True, changes_to_frontage=True)

    def exercise_named_parking_window(self, *, stable_count=0, incident=False, changes_to_frontage=False, ui_handoff=False,
                                      window=False, building_preview=False, fenced_apply=False):
        class LargeParkingPhase(existing.ParkingRunTests):
            parking_target = "PK-W1"

            def fixture_parking_plan(self):
                plan = super().fixture_parking_plan()
                if incident:
                    plan["prefabs"]["Highway"] = {"network": {"width": 24}}
                plan["facilities"] += [{"id": f"PK-fixture-{i:02}", "phase": 2, "prefab": "ParkingHall04", "place": "free",
                                        "x": 16 + 23 * (i % 17), "z": -12 if i < 17 else 12, "rotation": 180,
                                        "service": "parking"} for i in range(34)]
                return plan

        fixture = LargeParkingPhase() if stable_count else existing.ParkingRunTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        order = fixture.order(2)
        target = fixture.parking_target
        if stable_count:
            self.assertEqual((target, len(order["steps"])), ("PK-W1", 37))
        first, second = order["snapshot_frame"], order["snapshot_frame"] + 50
        old_state, current = state(first), state(second)
        old_state["cityName"] = current["cityName"] = order["city_name"]
        if stable_count:
            for frame_state in (old_state, current):
                frame_state["session"].update(sessionGuid=native_utility.SESSION_GUID, instigatorGuid=native_utility.INSTIGATOR_GUID)
        slot = "pre_wo_slot_1"
        version = definition_evidence.UI_HANDOFF_BRIDGE_VERSION if ui_handoff else definition_evidence.BRIDGE_VERSION
        if window:
            version = definition_evidence.NATIVE_WINDOW_BRIDGE_VERSION
        if building_preview:
            version = definition_evidence.BUILDING_PREVIEW_BRIDGE_VERSION
        current["session"]["lastSave"]["name"] = slot
        raw = {**snapshot(), "state": old_state, "road_graph": {"roads": [{"road": existing.entity(42)}]},
               "terrain": {"resolution": 256}, scope.sc.CITY_FACTS_BLOCK: {}}
        if stable_count:
            traffic = native_traffic.PilotEvidenceTests()
            self.addCleanup(traffic.doCleanups)
            traffic.setUp()
            continuity = traffic.add_native_two_road_connector()
            raw["road_graph"] = traffic.snapshot["road_graph"]
            if incident:
                graph = raw["road_graph"]
                points = {698604: 820, 698605: 900, 698593: 1060, 698594: 1140}
                for edge, start, end in ((514958, 698604, 698605), (126972, 698605, 698593), (516515, 698593, 698594)):
                    start_x, end_x = points[start], points[end]
                    length = end_x - start_x
                    graph["roads"].append({"road": existing.entity(edge), "prefab": "Large Road",
                                           "startNode": start, "endNode": end, "partOfBuilding": False, "length": length,
                                           "start": native_traffic.position(start_x, 240), "end": native_traffic.position(end_x, 240),
                                           "controls": [start_x + length / 3, 100, 240, end_x - length / 3, 100, 240],
                                           "volume": 2, "flowPercent": 100})
                for node, x in points.items():
                    degree = 2 if node in (698605, 698593) else 1
                    graph["junctions"].append({"node": existing.entity(node), "position": native_traffic.position(x, 240),
                                               "roadsConnected": degree, "segmentsConnected": degree, "trafficLights": False,
                                               "roundabout": False, "outsideConnection": False, "partOfBuilding": False})
                graph["roadsMatched"] = len(graph["roads"])
                # This is the .15 payload shape at the warm-up incident. It has no native vehicle frame field.
                incident_item = {"vehiclesInLoop": 2, "vehiclesQueued": 2, "locations": [
                    {"kind": "road", "entity": existing.entity(126972), "prefab": "Large Road",
                     "trafficLights": False, "position": {"x": 980, "z": 240}}]}
                traffic.snapshot["vehicles"] = {"area": None, "deadlocks": {"count": 1, "items": [incident_item]}}
            facts = traffic.snapshot[scope.sc.CITY_FACTS_BLOCK]
            facts.update(cityName=order["city_name"], frameIndex=second, bridgeVersion=version)
            sections = facts["sections"]
            sections.setdefault("electricity", {"ok": True, "data": {}})["data"].update(
                buildingsWithoutPower=0, production=20, consumption=10, fulfilledConsumption=10, **{"import": 0, "export": 0})
            sections.setdefault("water", {"ok": True, "data": {}})["data"].update(
                buildingsWithoutWater=0, buildingsWithSewageBackup=0,
                pumps={"capacity": 20}, outlets={"capacity": 20}, freshConsumption=10,
                sewageConsumption=10, freshFulfilledConsumption=10, sewageFulfilledConsumption=10,
                freshImport=0, freshExport=0, sewageExport=0)
            raw[scope.sc.CITY_FACTS_BLOCK] = {**facts, "frameIndex": first}
            continuity.update(frameIndex=second, **{key: current["session"][key] for key in
                                                   ("sessionGuid", "loadGeneration", "editsSinceCheckpoint")})
            traffic.snapshot["state"] = current
            road = raw["road_graph"]["roads"][0]
            nodes, _ = scope.jr._index_graph(raw["road_graph"])
            native_receipt = native_utility.native_readback({"scene_before": scope.local._scene(current),
                "bridge_version": facts["bridgeVersion"], "game_version": facts["gameVersion"], "observed_road": {
                    **road, **{f"{end}_node": nodes[road[f"{end}Node"]]["node"] for end in ("start", "end")}}}, connected=True)
        raw["coverage"].update(start_frame=first, end_frame=first, session_start=old_state["session"],
                               session_end=old_state["session"])
        pe.dump_json(raw, str(fixture.dir / "accepted-parking-snapshot.json"))
        order["snapshot_sha256"] = pe.city_plan._snapshot_sha256(raw)
        pe._save(fixture.wo, order)
        grant = pe.parking_short_window_template(order, target, approved_by="mayor", evidence="approve test")
        fixture.plan_path.with_suffix(".parking-short-window.json").write_text(json.dumps(grant), encoding="utf-8")

        identity = {key: order[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")}
        stamp = datetime.now(timezone.utc).isoformat()
        city = {"session_guid": current["session"]["sessionGuid"], "city_name": order["city_name"], "revision_floor": 0}
        ledger = {"slots": {slot: {**identity, **city, "frame": second, "saved_at": stamp}}, "pending": None,
                  "cities": {scope.work_order_lock.city_key(order["save_id"], False): city}}
        catalog = {"saves": [{"name": slot, "valid": True, "local": True, "cityName": order["city_name"], "lastModified": stamp}]}
        remaining = stable_count or 37
        scenario = "complete"
        native_samples = []
        traffic_reads = []
        capabilities = [definition_evidence.CAPABILITY] + ([definition_evidence.STABLE_CAPABILITY] if stable_count else [])
        handshake = (native_definition.handoff_handshake(window=window, building_preview=building_preview) if ui_handoff
                     else {"ok": True, "version": version, "capabilities": capabilities})
        sent_refusal = False

        def tools():
            stamp = definition_evidence.scene_stamp(current)
            edits = stamp["editsSinceCheckpoint"]
            sequence = len(native_samples) + 1
            if stable_count:
                read_tools = native_definition.ui_tool_status if ui_handoff else native_definition.tool_status
                sample = read_tools(stamp, count=remaining, sha=("b" if edits else "a") * 64, set_sha="d" * 64, sequence=sequence,
                                    **({"window": window} if ui_handoff else {}))
                probe = sample["definitionBaseline"]
                for key in ("passiveNativeCleanupOnly", "terminalRecoverableCount"):
                    probe.pop(key, None)
                probe.update(status="OBSERVED", isolation=definition_evidence.STABLE_ISOLATION)
                if scenario == "mixed_tool":
                    probe.pop("isolation")
                if scenario == "owned_foreign":
                    probe["ownedRemaining"] = 1
                if scenario == "unverified_clear":
                    del sample["definitionObservation"]["defaultTool"]["controlOverWorld"]
                if scenario == "blocked_window":
                    sample["definitionObservation"]["windowProof"].update(status="BLOCKED", field="selected",
                                                                           reason="NATIVE_DEFAULT_SELECTED_ENTITY_PRESENT")
                if sent_refusal:
                    sample.update(activeTool="BridgeToolSystem", hubPreviewCleanupPending=True, hubPreviewCleanupNeedsReload=True,
                                  nativeUiClearHandoff={"pending": True, "passiveHandbackPossible": False},
                                  residue={**sample["residue"], "temp": 1, "errorMarkers": 1})
                return sample
            if remaining:
                return native_definition.tool_status(stamp, count=remaining, sha="c" * 64, terminal=True, sequence=sequence)
            if edits == 0:
                return native_definition.recovered_tool_status(stamp, retired=37, sequence=sequence)
            return native_definition.tool_status(stamp, sha="b" * 64, set_sha="a" * 64, sequence=sequence)

        clean = tools() if stable_count else native_definition.recovered_tool_status(definition_evidence.scene_stamp(current), retired=37)
        initial = definition_evidence.tool_baseline(clean, state=current, handshake=handshake)
        self.assertIsNotNone(initial)
        ownership = native_definition.preserved(initial)
        if stable_count:
            ownership["isolation"] = definition_evidence.STABLE_ISOLATION
        fixture.city.preview["definitionScope"] = ownership
        fixture.city.preview["unchanged"]["residue"] = clean["residue"]
        handoff = {"isolationVariant": definition_evidence.UI_HANDOFF_VARIANT, "nativeToolHandoffVerified": True,
                   "nativeDefaultContinuity": False} if ui_handoff else {}
        if window:
            handoff["windowProof"] = native_definition.native_window("handback")
        fixture.city.preview.update(handoff)
        if building_preview:
            root = existing.entity(7000)
            fixture.city.preview.update(operation="place_building", buildingPreviewScope={
                "schemaVersion": 1, "status": "OWNED_PREVIEW_MATERIAL", "safeCleanup": True,
                "formalCreationEligible": True, "formalRefusal": None, "root": root, "total": 842,
                "originalCount": 0, "counts": {"building": 1, "lane": 841}, "truncated": True,
                "samples": [{"entity": root, "role": "building", "original": None, "flags": "Create"}] + [
                    {"entity": existing.entity(i), "role": "lane", "original": None, "owner": root, "flags": "None", "flagsMask": 0}
                    for i in range(7001, 7020)]})
        prior_get, prior_post = fixture.city.get, fixture.city.post

        def get(path, query):
            if path == "/build/tools/status":
                native = tools()
                native_samples.append(native)
                return copy.deepcopy(native)
            if stable_count and path in ("/city/facts", "/city/vehicles", "/city/road-graph", "/city/traffic"):
                traffic_reads.append((path, {**query}))
                if path == "/city/traffic" and "junctions" not in query:
                    return {"area": None, "bottlenecks": {"count": 0, "items": []}}
                typed = {key: float(value) if key in ("x", "z", "radius") else int(value)
                         if key in ("continuityNodeIndex", "continuityNodeVersion") else value for key, value in query.items()}
                response = copy.deepcopy(traffic.native_read(path, **typed))
                if path == "/city/road-graph" and "continuityNodeIndex" in typed:
                    response["editsSinceCheckpoint"] = current["session"]["editsSinceCheckpoint"]
                if incident and path == "/city/road-graph" and "x" in typed:
                    # Straight fixture roads have the same Bezier midpoint as their endpoint average.
                    roads = [road for road in response["roads"] if hypot(
                        (road["start"]["x"] + road["end"]["x"]) / 2 - typed["x"],
                        (road["start"]["z"] + road["end"]["z"]) / 2 - typed["z"]) <= typed["radius"]]
                    ends = {road[key] for road in roads for key in ("startNode", "endNode")}
                    response.update(roads=roads, roadsMatched=len(roads), curves=[road["controls"] for road in roads],
                                    junctions=[node for node in response["junctions"] if node["node"]["index"] in ends])
                return response
            ping = {**handshake, "capabilities": [definition_evidence.CAPABILITY]} if scenario == "old_capabilities" else handshake
            responses = {"/state": current, "/game/saves": catalog, "/city/terrain": raw["terrain"],
                         "/city/road-utility-evidence": native_receipt if stable_count else {"test_native": True}, "/ping": ping}
            return copy.deepcopy(responses[path]) if path in responses else prior_get(path, query)

        def post(path, query):
            nonlocal sent_refusal
            if path == "/build/place" and fenced_apply:
                fixture.city.posts.append((path, query))
                sent_refusal = True
                cause = {"phase": "apply-material", "field": "temporary.original", "reason": "UNAPPROVED_TEMP_IMPACT"}
                return 409, {"applied": False, "nativeCause": cause, "error": "scoped_creation_definitions_refused",
                             "reason": "NATIVE_APPLY_MARKERS_PRESENT", "nativeToolHandoffVerified": False}
            result = prior_post(path, query)
            if path == "/build/preview/place" and scenario == "mixed_preview":
                result = copy.deepcopy(result)
                if window:
                    result["windowProof"]["phase"] = "acquire"
                elif ui_handoff:
                    result["nativeToolHandoffVerified"] = False
                else:
                    result["definitionScope"].pop("isolation")
            if path == "/build/place":
                fixture.city.buildings[-1]["facingDegrees"] = float(query["rotation"])
                current["session"]["editsSinceCheckpoint"] += 1
                result = {**result, **handoff, "applied": True, "definitionScope": ownership}
            return result

        with ExitStack() as stack:
            stack.enter_context(patch.object(scope.work_order_lock, "DEFAULT_LOCK_PATH", fixture.lock_path))
            stack.enter_context(patch.object(fixture.city, "get", side_effect=get))
            stack.enter_context(patch.object(fixture.city, "post", side_effect=post))
            site = SimpleNamespace(cells=[(-64, 8), (-48, 24)], front=(-56, 8)) if stable_count else SimpleNamespace(
                cells=[(0, 0), (24, 24)], front=(12, 0))
            common = [(scope.work_order_lock, "read_ledger", ledger), (scope, "_parking_site", (site, (10 if stable_count else 42, 1)))]
            legacy = [(scope, "_read_checked", {"stop_lines": dict.fromkeys(scope.zp.STOP_KEYS, 0),
                                          "bridge_version": definition_evidence.BRIDGE_VERSION}),
                (scope, "_parking_capacity", {}), (scope, "_parking_traffic_scope", {"route_nodes": []}),
                (scope.pilot, "_live_graph", {}), (scope.pilot, "revalidate_live", None), (scope, "_park_water", None),
                (scope, "_facility_traffic", ({}, [], {"traffic_snapshot": raw, "unrelated_new_road": None}))]
            for module, name, value in common + ([] if stable_count else legacy):
                stack.enter_context(patch.object(module, name, return_value=value))

            lock = scope.work_order_lock.acquire(**identity, lock_path=fixture.lock_path)
            stack.callback(scope.work_order_lock.release, lock["token"], lock_path=fixture.lock_path)

            def verify():
                return pe.verify_park_water(order, target, "snapshot-analyst", transport=fixture.city,
                                            parking=True, parking_short_window=True)

            if stable_count and not incident:
                variants = ("old_capabilities", "mixed_tool", "owned_foreign")
                if ui_handoff:
                    variants += ("unverified_clear",)
                if window:
                    variants += ("blocked_window",)
                for scenario in variants:
                    with self.subTest(scenario=scenario), self.assertRaises(pe.Halt) as rejected:
                        verify()
                    self.assertEqual(rejected.exception.code, "ORDER_SCOPE_DEFINITIONS")
                scenario = "complete"
            elif not stable_count:
                for _ in range(2):
                    with self.assertRaises(pe.Halt) as rejected:
                        verify()
                    self.assertEqual(rejected.exception.code, "ORDER_SCOPE_DEFINITIONS")
                self.assertEqual([sample["residue"]["definitions"] for sample in native_samples], [37, 37])
                remaining = 0  # Earlier native builds needed natural retirement before they could prove a safe definition baseline.
            self.assertEqual(fixture.city.posts, [])
            receipt = verify()
            self.assertEqual((receipt["short_window"]["audit_frame"], receipt["scene"]["frame"]), (first, second))
            self.assertEqual(receipt["short_window"]["definition_baseline"]["count"], stable_count)
            if stable_count:
                self.assertEqual({name: receipt["native"]["networks"][name]["status"] for name in scope.PARKING_NETWORKS},
                                 dict.fromkeys(scope.PARKING_NETWORKS, "CONNECTED"))
            if incident:
                self.assertEqual(receipt["stop_lines"]["deadlocks"], 1)
                separated = receipt["separated_deadlocks"]
                self.assertEqual(separated["disposition"], "REPAIR_REQUIRED_OUTSIDE_ORDER")
                self.assertEqual(separated["items"], [incident_item])
                self.assertEqual(separated["roads"], [{"road": existing.entity(126972),
                                                       "endpoints": [existing.entity(698605), existing.entity(698593)]}])
            else:
                self.assertTrue(definition_evidence.newer_sample(native_samples[-2], native_samples[-1]))
            self.assertEqual(fixture.city.posts, [])

            def dispatch():
                return pe.run(fixture.wo, lock["token"], slot, parking_step=target, parking_utilities=receipt,
                              parking_short_window=True, transport=fixture.city)

            if changes_to_frontage:
                incident_item["locations"] = [{"kind": "road", "entity": existing.entity(10), "prefab": "Small Road",
                                               "trafficLights": False, "position": {"x": -50, "z": 0}}]
                failed = dispatch()
                self.assertFalse(failed["ok"], failed)
                self.assertEqual((failed["code"], failed["sent"], fixture.city.posts), ("STOP_LINE", 0, []), failed)
                self.assertEqual(failed["reason"]["deadlock_sample"], [incident_item])
                self.assertEqual(fixture.order(2)["steps"], order["steps"])
                return
            if stable_count and not incident:
                scenario = "mixed_preview"
                mixed = dispatch()
                self.assertEqual(mixed["code"], "ORDER_SCOPE_DEFINITIONS", mixed)
                self.assertEqual([p for p, _ in fixture.city.posts], ["/build/preview/place"])
                fixture.city.posts.clear()
                scenario = "complete"
                if building_preview:
                    material = fixture.city.preview.pop("buildingPreviewScope")
                    self.assertEqual(dispatch()["code"], "ORDER_SCOPE_NATIVE_IMPACT")
                    fixture.city.preview["buildingPreviewScope"] = {**material, "formalCreationEligible": False,
                                                                   "formalRefusal": "UNAPPROVED_TEMP_IMPACT"}
                    self.assertEqual(dispatch()["code"], "ORDER_SCOPE_APPLY_EVIDENCE")
                    fixture.city.preview["buildingPreviewScope"] = material
                    fixture.city.preview["result"]["modified"] = 1
                    self.assertEqual(dispatch()["code"], "ORDER_SCOPE_PREVIEW")
                    fixture.city.preview["result"]["modified"] = 0
                    self.assertEqual([p for p, _ in fixture.city.posts], ["/build/preview/place"] * 3)
                    still_pending = scope.parking_pending(fixture.order(2), target)
                    self.assertEqual((still_pending["state"], still_pending["attempts"]), ("pending", 0))
                    fixture.city.posts.clear()
            elif not stable_count:
                remaining = 37
                self.assertEqual(dispatch()["code"], "ORDER_SCOPE_DEFINITIONS")
                self.assertEqual(fixture.city.posts, [])
                remaining = 0
            current["session"]["loadGeneration"] += 1
            self.assertEqual(dispatch()["code"], "ORDER_SCOPE_SCENE")
            self.assertEqual(fixture.city.posts, [])
            current["session"]["loadGeneration"] -= 1
            result = dispatch()
            if fenced_apply:
                self.assertEqual((result["code"], result["sent"]), ("STEP_UNKNOWN", 1), result)
                self.assertEqual(result["reason"]["native_failure"]["cause"]["reason"], "UNAPPROVED_TEMP_IMPACT")
                self.assertEqual(result["reason"]["native_failure"]["recovery"]["action"], "REGISTERED_BASELINE_REVIEW")
                actual = fixture.order(2)["steps"]
                placed = next(s for s in actual if s["op_id"] == target)
                self.assertEqual((placed["state"], placed["attempts"], placed["was_sent"]), ("unknown", 1, True))
                self.assertEqual([s for s in actual if s["op_id"] != target], [s for s in order["steps"] if s["op_id"] != target])
                self.assertEqual(dispatch()["code"], "ORDER_SCOPE_WORK")
                self.assertEqual([p for p, _ in fixture.city.posts], ["/build/preview/place", "/build/place"])
                return
            self.assertEqual(result["code"], "PARKING_STEP_DONE", result)
            self.assertEqual(result["sent"], 1)
            self.assertEqual([p for p, _ in fixture.city.posts], ["/build/preview/place", "/build/place"])
            self.assertEqual(fixture.city.posts[-1][1]["approvedDefinitionBaseline"], initial["sha256"])
            placed = next(s for s in fixture.order(2)["steps"] if s["op_id"] == target)
            observed = placed["result"]["placement_definition_readback"]["tools_baseline"]
            self.assertEqual((observed["count"], observed["definitionsSha256"], observed["editsSinceCheckpoint"]),
                             (stable_count, ("d" if stable_count else "a") * 64, 1))
            self.assertEqual([s for s in fixture.order(2)["steps"] if s["op_id"] != target],
                             [s for s in order["steps"] if s["op_id"] != target])
            if stable_count:
                self.assertTrue(all(sample["residue"]["definitions"] == stable_count for sample in native_samples))
                self.assertIn(("/city/road-graph", {"continuityNodeIndex": "2", "continuityNodeVersion": "1"}), traffic_reads)
            if ui_handoff:
                self.assertEqual(observed["isolationVariant"], definition_evidence.UI_HANDOFF_VARIANT)
            if window:
                self.assertEqual(observed["windowProofSchemaVersion"], 1)
            if incident:
                readback = result["parking_readback"]
                self.assertEqual(readback["stop_lines"]["deadlocks"], 1)
                self.assertEqual(readback["separated_deadlocks"]["items"], [incident_item])
                self.assertEqual(readback["separated_deadlocks"]["disposition"], "REPAIR_REQUIRED_OUTSIDE_ORDER")
                self.assertEqual(placed["result"]["order_scope"]["stop_lines"]["deadlocks"], 1)
                self.assertTrue(definition_evidence.newer_sample(native_samples[-2], native_samples[-1]))
                self.assertEqual(traffic.snapshot["vehicles"]["deadlocks"], {"count": 1, "items": [incident_item]})
                self.assertEqual((current["simulation"]["frameIndex"], current["simulation"]["effectiveSpeed"]), (second, 0))
            self.assertEqual(dispatch()["code"], "ORDER_SCOPE_WORK")
            self.assertEqual(len(fixture.city.posts), 2)


if __name__ == "__main__":
    unittest.main()
