from copy import deepcopy
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import traffic_reload as reload


ASSET = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
CITY = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
SOURCE_ASSET = "cccccccc-cccc-4ccc-cccc-cccccccccccc"
OLD_SCENE = "11111111111111111111111111111111.2"
NEW_SCENE = "11111111111111111111111111111111.3"
SAVE_NAME = "accept-traffic-independent"


def point(x, z):
    return {"x": x, "y": 100, "z": z}


def export(kind, node, scene, load, frame, data, runtime_profile=None):
    return {"schema": 1, "kind": kind, "node": node, "scene": scene, "loadGeneration": load,
            "frame": frame, "sessionGuid": CITY, "status": "OK", "data": data,
            "runtimeProfile": runtime_profile, "isolatedStorage": True}


def packet(offset, after, operation):
    node, e1, e2, e3 = [f"{offset + i}:1" for i in (10, 21, 22, 23)]
    lane1, lane2 = (8, 7) if after else (1, 2)
    prefix = offset + 200
    approach = [(e1, lane1, True, False), (e2, lane2, False, True), (e3, 3, False, True)]
    def ref(edge, lane):
        return {"edge": edge, "lane": lane}
    def movement(idx, edge, lane, turn):
        return {"laneEntity": f"{prefix + idx}:1", "from": ref(e1, lane1),
                "to": ref(edge, lane), "turn": turn, "forbidden": False, "unsafeConnection": False,
                "pathMethodMask": 16386, "path": [[0.0, -9.0], [0.0, 0.0], [float(idx), 9.0]],
                "nativePriority": "stop" if operation == "priority" else "default", "hasTrafficSignal": False}
    lanes = [{**ref(edge, lane), "laneEntity": f"{prefix + 50 + i}:1", "use": "general",
              "incoming": incoming, "outgoing": outgoing, "lateralOrderBasis": "native_lane_end_projection",
              "pathMethodMask": 16386,
              "lateralOrderIncoming": 1 if incoming else None, "lateralOrderOutgoing": 1 if outgoing else None,
              "nativePriority": "stop" if incoming and operation == "priority" else "default"}
             for i, (edge, lane, incoming, outgoing) in enumerate(approach)]
    connections = [movement(1, e2, lane2, "left")]
    if operation not in ("turn",):
        connections.append(movement(2, e3, 3, "straight"))
    scope = {"scope": "road_car_lanes", "trafficVersion": "0.2.14.2", "node": node,
             "approaches": [{"edge": edge, "bearing": bearing} for edge, bearing in zip((e1,e2,e3), (180,270,0))],
             "lanes": lanes, "connections": connections, "trafficSavedPriorities": [],
             "trafficSavedConnections": [{"fromEdge": e1, "fromLane": lane1, "targets": [
                 {**row["to"], "pathMethodMask": 16386, "unsafeConnection": False} for row in connections]}]}
    if operation == "disable_connection":
        scope["connections"].pop(0)
        scope["trafficSavedConnections"][0]["targets"].pop(0)
    if operation == "priority":
        scope["trafficSavedPriorities"] = [{**ref(e1, lane1), "group": 0, "carriageway": 0, "isEnd": False, "priority": "Stop"}]
    state = {"cityLoaded": True, "isLoading": False, "simulation": {"frameIndex": 122 if after else 120},
             "session": {"loadGeneration": 3 if after else 2, "loadedFrameIndex": 120 if after else 80,
                         "instigatorGuid": ASSET if after else SOURCE_ASSET, "sessionGuid": CITY,
                         "nextTrafficScene": NEW_SCENE if after else OLD_SCENE, "editsSinceCheckpoint": 0,
                         "trafficIsolatedStorage": True,
                         "trafficRuntimeProfile": None if after else reload.ISOLATED_PROFILE,
                         "lastSave": None if after else {"name": SAVE_NAME, "status": "completed", "frameIndex": 120,
                                                         "startedAt": "2031-01-08T12:00:05+00:00"},
                         "lastLoad": {"slot": SAVE_NAME, "guid": ASSET, "startedGeneration": 2} if after else None}}
    scene, _, load, _, frame = reload.scope(state)
    value = {"state_before": state, "state_after": deepcopy(state),
             "saves": {"count": 1, "saves": [{"id": "User/" + ASSET.replace("-", ""), "name": SAVE_NAME, "local": True, "valid": True,
                                            "sessionGuid": CITY, "lastModified": "2031-01-08T12:00:10+00:00"}]},
             "lanes": export("lanes", node, scene, load, frame, scope, state["session"]["trafficRuntimeProfile"]),
             "road_graph": {"roadsMatched": 3, "junctions": [{"node": node, "position": point(0, 0), "roadsConnected": 3}],
                            "roads": [{"road": edge, "prefab": "Small Road", "length": 100, "start": point(0, 0),
                                       "end": point(x, z), "startNode": offset + 10, "endNode": offset + number}
                                      for edge, x, z, number in ((e1, 0, -100, 11), (e2, -100, 0, 12), (e3, 0, 100, 13))]}}
    if operation in ("protectedTurn", "exclusivePedestrian"):
        config = {"pattern": "ProtectedTurns", "pedestrianMode": "Exclusive",
                  "mode": 256, "patternFlags": 17}
        refs = [f"{prefix+i}:1" for i in (1, 2, 3)]
        timings = [{"phase": i, "maximumSteps": 20, "clearanceSteps": 3} for i in range(1, 4)]
        signal = {"phaseConfiguration": config, "configuration": {**config, "pedestrianSignalGroupMask": 4},
                  "phaseImpact": {"node": node, "edges": [{"edge": edge} for edge in (e1,e2,e3)], "lanes": refs,
                                  "laneGeometry": [{"lane": key, **{pt: point(i, z) for z, pt in enumerate("abcd")}}
                                                   for i, key in enumerate(refs)]},
                  "generatedPhasePlan": {"groupCount": 3, "pedestrianSignalGroupMask": 4, "timings": timings,
                                         "nativeInitializationPending": False, "protectedLeftProven": True,
                                         "exclusivePedestrianProven": True,
                                         "movements": [{"lane": key, "kind": kind,
                                                        # A road lane: the junction geometry never lists it.
                                                        "sourceLane": None if kind == "Crosswalk" else f"{offset + 21 + i}7:1",
                                                        "goMask": go, "yieldMask": 0, "nativeYieldMask": 0,
                                                        "signalMask": go, "yieldRespectsPriority": 1}
                                                       for i, (key, kind, go) in enumerate(zip(refs, ("CentreTurn", "Straight", "Crosswalk"), (1,2,4)))]},
                  "native": {"signalGroupCount": 3}, "concurrentGreen": [], "coordination": None, "leftHandTraffic": False, "tleVersion": "1.2.0.0"}
        value["signals"] = export("signals", node, scene, load, frame, signal, state["session"]["trafficRuntimeProfile"])
    return value


def preview_rows(data, change):
    """What the bridge previewed for the fixture's change: the source lane's rows before and after."""
    source = {"edge": change.get("fromEdge", change.get("edge")), "lane": change.get("fromLane", change.get("lane"))}
    exits = [row for row in data["connections"] if row["from"] == source]
    def saved(row, **fields):
        return {**row["to"], "pathMethodMask": 16386, "unsafeConnection": row["unsafeConnection"], **fields}
    if change["kind"] == "priority":
        return {"source": source, "savedBefore": None, "savedAfter": [
            {"lane": source["lane"], "group": 0, "carriageway": 0, "isEnd": False, "priority": "Stop"}]}
    after, extra = [saved(row) for row in exits], {**exits[0], "to": {"edge": "23:1", "lane": 3}, "turn": "straight"}
    before = [saved(row, turn=row["turn"]) for row in exits]
    if change["kind"] == "turn":
        before.append(saved(extra, turn="straight"))
    else:
        target = {"edge": change["toEdge"], "lane": change["toLane"]}
        before = ([row for row in before if (row["edge"], row["lane"]) != (target["edge"], target["lane"])] if change["enabled"]
                  else [*before, saved({**extra, "to": target}, turn="left")])
    return {"source": source, "savedBefore": None, "savedAfter": after, "effectiveBefore": before}


def fixture(operation):
    if operation in ("protectedTurn", "exclusivePedestrian"):
        kind, change = "signals", {"operation": operation, "enabled": True}
    else:
        kind = "lanes"
        if operation == "priority":
            change = {"kind": "priority", "edge": "21:1", "lane": 1, "priority": "stop"}
        elif operation == "turn":
            change = {"kind": "turn", "fromEdge": "21:1", "fromLane": 1, "turn": "left"}
        else:
            change = {"kind": "connection", "fromEdge": "21:1", "fromLane": 1, "toEdge": "22:1", "toLane": 2,
                      "enabled": operation != "disable_connection"}
    node, op = "10:1", "TEST-001"
    applied = export(kind, node, OLD_SCENE, 2, 100, {}, reload.ISOLATED_PROFILE)
    applied.update(status="APPLIED_OBSERVED", cleanupVerified=True, applied=True)
    order = {"save_id": "traffic-test", "run_id": "exercise", "revision": 1, "synthetic": False,
             "steps": [{"state": "ok", "attempts": 1, "op_id": op, "route": f"/build/traffic/{kind}",
                        "params": {"node": node, "changes": change},
                        "expect": {"kind": "traffic_control", "control": kind, "node": node, "changes": change,
                                   "isolated_test": True},
                        "result": {"sent_frame": 100, "sent_revision": 1, "sent_at": "2031-01-08T12:00:00Z",
                                   "traffic_scene": {"scene": OLD_SCENE, "load": [CITY, SOURCE_ASSET, 2, 80]},
                                   "traffic_readback": {"found": "built", "scene": OLD_SCENE, "frame": 102},
                                   "traffic_verdict": {"passed": True, "failures": []},
                                   "response": {"status": 200, "body": applied}}}]}
    before, after = packet(0, False, operation), packet(100, True, operation)
    if kind == "signals":
        data = before["signals"]["data"]
        applied["data"] = {"observed": deepcopy(data["phaseConfiguration"]), "impact": deepcopy(data["phaseImpact"]),
                           "generatedPhasePlan": deepcopy(data["generatedPhasePlan"])}
    else:
        applied["data"] = {"after": deepcopy(before["lanes"]["data"])}
        order["steps"][0]["result"]["traffic_preview"] = {"body": {"data": preview_rows(before["lanes"]["data"], change)}}
    return order, op, before, after


def same_root_fixture(operation):
    order, op, saved, reloaded = fixture(operation)
    protected = [{"role": role, "name": name, "checkpointGuid": asset, "sessionGuid": CITY}
                 for role, name, asset in zip(("formal", "test", "recovery"), reload.SAME_ROOT_SAVE_NAMES,
                                             ("dddddddd-dddd-4ddd-dddd-dddddddddddd", SOURCE_ASSET,
                                              "eeeeeeee-eeee-4eee-eeee-eeeeeeeeeeee"))]
    archive = "post-traffic-r1-f120-20310108120005123456"
    output = {"role": "test_output", "name": archive, "checkpointGuid": ASSET, "sessionGuid": CITY}
    for packet, current in ((saved, protected[1]), (reloaded, output)):
        for key in ("state_before", "state_after"):
            session = packet[key]["session"]
            session["trafficIsolationMode"] = reload.SAME_ROOT_ISOLATION
            session["trafficIsolatedStorage"] = False
            session["trafficSaveCheckpoints"] = deepcopy(protected)
            session["trafficSaveCheckpoint"] = deepcopy(current)
            if session["lastSave"]:
                session["lastSave"]["name"] = archive
            if session["lastLoad"]:
                session["lastLoad"] = None
        load_scope = packet["state_after"]["session"]
        for key in ("lanes", "signals"):
            if key in packet:
                packet[key].update(isolationMode=reload.SAME_ROOT_ISOLATION, isolatedStorage=False,
                                   saveCheckpoints=deepcopy(load_scope["trafficSaveCheckpoints"]),
                                   saveCheckpoint=deepcopy(load_scope["trafficSaveCheckpoint"]))
        listing = packet["saves"]
        listing["saves"][0].update(name=archive, checkpointGuid=ASSET)
        for recording in protected:
            listing["saves"].append({"name": recording["name"], "checkpointGuid": recording["checkpointGuid"],
                                     "id": "User/" + recording["checkpointGuid"].replace("-", ""), "sessionGuid": CITY,
                                     "local": True, "valid": True, "lastModified": "2031-01-08T11:00:00Z"})
        listing["count"] = len(listing["saves"])
    body = order["steps"][0]["result"]["response"]["body"]
    body.update(isolationMode=reload.SAME_ROOT_ISOLATION, isolatedStorage=False,
                saveCheckpoints=deepcopy(protected), saveCheckpoint=deepcopy(protected[1]))
    return order, op, saved, reloaded


class ReloadTest(unittest.TestCase):
    def test_five_same_root_controls_regenerate_against_an_authored_read_only_checkpoint(self):
        for operation in ("connection", "turn", "priority", "protectedTurn", "exclusivePedestrian"):
            with self.subTest(operation=operation):
                result = reload.verify(*same_root_fixture(operation))
                self.assertEqual(result["status"], "VERIFIED", result)
                self.assertEqual(result["checkpoint"]["isolation_mode"], reload.SAME_ROOT_ISOLATION)
                self.assertEqual(result["node_map"], {"saved": "10:1", "reloaded": "110:1"})

    def test_same_root_menu_reload_rejects_a_new_bridge_instance_or_reused_load_generation(self):
        for scene, generation in (("22222222222222222222222222222222.1", 1), (NEW_SCENE, 2)):
            with self.subTest(scene=scene, generation=generation):
                order, op, saved, reloaded = same_root_fixture("protectedTurn")
                for key in ("state_before", "state_after"):
                    reloaded[key]["session"].update(nextTrafficScene=scene, loadGeneration=generation)
                for key in ("lanes", "signals"):
                    reloaded[key].update(scene=scene, loadGeneration=generation)
                result = reload.verify(order, op, saved, reloaded)
                self.assertEqual(result["status"], "UNVERIFIED", result)
                self.assertIn("newer load in the original bridge instance", result["reason"])

    def test_same_root_rejects_non_traffic_slots_and_wrong_archive_revision_or_frame(self):
        for name in ("pre_wo_slot_2", "pre_traffic_slot_2", *reload.SAME_ROOT_SAVE_NAMES,
                     "post-traffic-r2-f120-20310108120005123456", "post-traffic-r1-f121-20310108120005123456"):
            with self.subTest(name=name):
                order, op, saved, reloaded = same_root_fixture("connection")
                for key in ("state_before", "state_after"):
                    saved[key]["session"]["lastSave"]["name"] = name
                    reloaded[key]["session"]["trafficSaveCheckpoint"]["name"] = name
                reloaded["lanes"]["saveCheckpoint"]["name"] = name
                for packet in (saved, reloaded):
                    packet["saves"]["saves"][0]["name"] = name
                self.assertEqual(reload.verify(order, op, saved, reloaded)["status"], "UNVERIFIED")

    def test_same_root_rejects_crossed_named_assets_and_same_guid_copies(self):
        for index in (1, 2, 3):
            with self.subTest(index=index):
                order, op, saved, reloaded = same_root_fixture("turn")
                for packet in (saved, reloaded):
                    entries = packet["saves"]["saves"]
                    entries[0].update(id=entries[index]["id"], checkpointGuid=entries[index]["checkpointGuid"])
                role = deepcopy(reloaded["state_after"]["session"]["trafficSaveCheckpoint"])
                role["checkpointGuid"] = reloaded["saves"]["saves"][0]["checkpointGuid"]
                for key in ("state_before", "state_after"):
                    reloaded[key]["session"].update(instigatorGuid=role["checkpointGuid"],
                                                     trafficSaveCheckpoint=deepcopy(role))
                reloaded["lanes"]["saveCheckpoint"] = deepcopy(role)
                self.assertEqual(reload.verify(order, op, saved, reloaded)["status"], "UNVERIFIED")
        order, op, saved, reloaded = same_root_fixture("connection")
        for packet in (saved, reloaded):
            listing = packet["saves"]
            listing["saves"].append({**listing["saves"][0], "name": "仅重命名的副本"})
            listing["count"] += 1
        result = reload.verify(order, op, saved, reloaded)
        self.assertIn("duplicate local asset GUID", result["reason"])
        self.assertEqual(result["status"], "UNVERIFIED")

    def test_same_root_requires_native_authorship_and_no_write_profile_on_reload(self):
        for field, value in (("trafficSaveCheckpoint", None), ("trafficRuntimeProfile", reload.ISOLATED_PROFILE),
                             ("trafficIsolationMode", None), ("trafficIsolatedStorage", True)):
            with self.subTest(field=field):
                order, op, saved, reloaded = same_root_fixture("protectedTurn")
                for key in ("state_before", "state_after"):
                    reloaded[key]["session"][field] = value
                self.assertEqual(reload.verify(order, op, saved, reloaded)["status"], "UNVERIFIED")
        order, op, saved, reloaded = same_root_fixture("exclusivePedestrian")
        reloaded["signals"]["saveCheckpoints"][0]["role"] = "test"
        self.assertIn("native response unverified", reload.verify(order, op, saved, reloaded)["reason"])
        order, op, saved, reloaded = same_root_fixture("exclusivePedestrian")
        reloaded["signals"]["runtimeProfile"] = reload.ISOLATED_PROFILE
        self.assertIn("native response unverified", reload.verify(order, op, saved, reloaded)["reason"])

    def test_same_root_cannot_claim_original_writes_from_the_formal_save(self):
        order, op, saved, reloaded = same_root_fixture("connection")
        formal = saved["state_after"]["session"]["trafficSaveCheckpoints"][0]["checkpointGuid"]
        for key in ("state_before", "state_after"):
            saved[key]["session"]["instigatorGuid"] = formal
        order["steps"][0]["result"]["traffic_scene"]["load"][1] = formal
        result = reload.verify(order, op, saved, reloaded)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertIn("approved writable test asset", result["reason"])

    def test_same_root_rejects_three_role_guid_conflicts_and_asset_identifier_mismatch(self):
        order, op, saved, reloaded = same_root_fixture("priority")
        for packet in (saved, reloaded):
            for key in ("state_before", "state_after"):
                packet[key]["session"]["trafficSaveCheckpoints"][0]["role"] = "recovery"
        order["steps"][0]["result"]["response"]["body"]["saveCheckpoints"][0]["role"] = "recovery"
        result = reload.verify(order, op, saved, reloaded)
        self.assertIn("three-save role binding", result["reason"])
        order, op, saved, reloaded = same_root_fixture("priority")
        reloaded["saves"]["saves"][0]["checkpointGuid"] = SOURCE_ASSET
        self.assertIn("save-list checkpoint GUID", reload.verify(order, op, saved, reloaded)["reason"])

    def test_five_controls_with_reassigned_entity_and_lane_indices(self):
        for operation in ("connection", "turn", "priority", "protectedTurn", "exclusivePedestrian", "disable_connection"):
            with self.subTest(operation=operation):
                result = reload.verify(*fixture(operation))
                self.assertEqual(result["status"], "VERIFIED", result)
                self.assertEqual(result["node_map"], {"saved": "10:1", "reloaded": "110:1"})
                self.assertEqual((result["persisted"], result["effective"]), ("MATCH", "MATCH"))

    def test_no_reload_wrong_checkpoint_changed_file_and_unbound_get(self):
        for field, value in (("nextTrafficScene", OLD_SCENE), ("instigatorGuid", SOURCE_ASSET),
                             ("loadedFrameIndex", 121), ("lastLoad", {"slot": "wrong", "guid": ASSET, "startedGeneration": 2}),
                             ("trafficIsolatedStorage", False)):
            with self.subTest(field=field):
                order, op, before, after = fixture("connection")
                for key in ("state_before", "state_after"):
                    after[key]["session"][field] = value
                self.assertEqual(reload.verify(order, op, before, after)["status"], "UNVERIFIED")
        order, op, before, after = fixture("connection")
        after["saves"]["saves"][0]["lastModified"] = "2031-01-08T12:00:11+00:00"
        self.assertEqual(reload.verify(order, op, before, after)["status"], "UNVERIFIED")
        order, op, before, after = fixture("connection")
        after["lanes"]["frame"] -= 1
        self.assertEqual(reload.verify(order, op, before, after)["status"], "UNVERIFIED")

    def test_menu_load_with_exact_native_asset_identity_and_no_runtime_write_profile(self):
        order, op, before, after = fixture("exclusivePedestrian")
        for key in ("state_before", "state_after"):
            after[key]["session"]["lastLoad"] = None
        result = reload.verify(order, op, before, after)
        self.assertEqual(result["status"], "VERIFIED", result)
        self.assertEqual(result["checkpoint"]["load_source"], "native_instigator")
        # The original physically separate profile supports an independently restarted bridge.
        new_instance = "22222222222222222222222222222222.1"
        for key in ("state_before", "state_after"):
            after[key]["session"].update(nextTrafficScene=new_instance, loadGeneration=1)
        for key in ("lanes", "signals"):
            after[key].update(scene=new_instance, loadGeneration=1)
        self.assertEqual(reload.verify(order, op, before, after)["status"], "VERIFIED")
        for key in ("state_before", "state_after"):
            after[key]["session"]["instigatorGuid"] = None
        self.assertEqual(reload.verify(order, op, before, after)["status"], "UNVERIFIED")

    def test_missing_observation_is_distinct_from_effective_mismatch(self):
        order, op, before, after = fixture("connection")
        after["lanes"]["data"]["connections"].pop(0)
        result = reload.verify(order, op, before, after)
        self.assertEqual((result["persisted"], result["effective"], result["status"]), ("MATCH", "MISMATCH", "MISMATCH"))
        after["lanes"]["data"].pop("connections")
        self.assertEqual(reload.verify(order, op, before, after)["status"], "UNVERIFIED")

    def test_same_extra_recognized_turn_in_saved_and_reloaded_data_is_mismatch(self):
        order, op, before, after = fixture("turn")
        for offset, packet in ((0, before), (100, after)):
            lane_data = packet["lanes"]["data"]
            extra = deepcopy(lane_data["connections"][0])
            extra["laneEntity"] = f"{offset + 209}:1"
            extra["to"] = {"edge": f"{offset + 23}:1", "lane": 3}
            lane_data["connections"].append(extra)
            lane_data["trafficSavedConnections"][0]["targets"].append(
                {**extra["to"], "pathMethodMask": 16386, "unsafeConnection": False})
        result = reload.verify(order, op, before, after)
        self.assertEqual((result["persisted"], result["effective"], result["status"]),
                         ("MISMATCH", "MISMATCH", "MISMATCH"))

    def test_same_runtime_mode_without_live_phases_is_not_a_pass(self):
        order, op, before, after = fixture("exclusivePedestrian")
        after["signals"]["data"].pop("generatedPhasePlan")
        result = reload.verify(order, op, before, after)
        self.assertEqual((result["persisted"], result["effective"]), ("MATCH", "UNVERIFIED"))

    def test_two_equally_incomplete_saved_plans_do_not_prove_effect(self):
        order, op, before, after = fixture("protectedTurn")
        for packet in (before, after):
            packet["signals"]["data"]["generatedPhasePlan"]["movements"].pop()
        result = reload.verify(order, op, before, after)
        self.assertEqual((result["persisted"], result["effective"]), ("MATCH", "UNVERIFIED"))

    def test_mask_mismatch_or_shared_centre_phase_cannot_pass(self):
        order, op, before, after = fixture("protectedTurn")
        movements = after["signals"]["data"]["generatedPhasePlan"]["movements"]
        movements[1].update(goMask=1, signalMask=1)
        result = reload.verify(order, op, before, after)
        self.assertEqual(result["effective"], "MISMATCH")
        movements[1]["nativeYieldMask"] = 1
        self.assertEqual(reload.verify(order, op, before, after)["effective"], "UNVERIFIED")

    def test_duplicate_geometry_truncated_arms_and_invalid_lane_order(self):
        order, op, before, after = fixture("connection")
        after["road_graph"]["junctions"].append({"node": "99:2", "position": point(0.1, 0.1)})
        self.assertEqual(reload.verify(order, op, before, after)["status"], "UNVERIFIED")
        after["road_graph"]["junctions"].pop()
        after["road_graph"]["roadsMatched"] = 4
        self.assertEqual(reload.verify(order, op, before, after)["status"], "UNVERIFIED")
        after["road_graph"]["roadsMatched"] = 3
        after["lanes"]["data"]["lanes"][0]["lateralOrderIncoming"] = 2
        self.assertEqual(reload.verify(order, op, before, after)["status"], "UNVERIFIED")

    def test_diagnostic_and_already_present_are_not_successful_dispatch(self):
        order, op, before, after = fixture("turn")
        order["steps"][0]["result"]["response"]["body"].update(status="DIAGNOSTIC_ONLY", applied=False)
        self.assertEqual(reload.verify(order, op, before, after)["status"], "UNVERIFIED")
        order["steps"][0]["result"]["response"]["body"].update(status="NO_CHANGE", applied=False)
        self.assertEqual(reload.verify(order, op, before, after)["status"], "UNVERIFIED")

    def test_priority_effect_must_be_present_on_native_junction_connectors(self):
        order, op, before, after = fixture("priority")
        row = after["lanes"]["data"]["connections"][0]
        row["nativePriority"] = "default"
        result = reload.verify(order, op, before, after)
        self.assertEqual(("MATCH", "MISMATCH"), (result["persisted"], result["effective"]), result)
        row.pop("nativePriority")
        result = reload.verify(order, op, before, after)
        self.assertEqual("UNVERIFIED", result["status"], result)

    def test_connection_retains_only_its_proven_original_unsafe_uturn(self):
        order, op, before, after = fixture("connection")
        step = order["steps"][0]
        for i, packet_ in enumerate((before, after)):
            data = packet_["lanes"]["data"]
            source = data["lanes"][0]
            outgoing = {"edge": source["edge"], "lane": i + 28}
            data["lanes"].append({**source, **outgoing, "laneEntity": f"{3090 + i}:1",
                                  "incoming": False, "outgoing": True, "lateralOrderIncoming": None,
                                  "lateralOrderOutgoing": 1})
            data["connections"].append({
                "laneEntity": f"{3190 + i}:1",
                "from": {"edge": source["edge"], "lane": source["lane"]},
                "to": outgoing, "turn": "uturn", "unsafeConnection": True, "forbidden": False,
                "path": [[-1, 0], [0, 1], [1, 0]], "pathMethodMask": 16386, "nativePriority": "default", "hasTrafficSignal": False,
            })
            data["trafficSavedConnections"][0]["targets"].append(
                {**outgoing, "pathMethodMask": 16386, "unsafeConnection": True})
        original = before["lanes"]["data"]
        step["result"]["response"]["body"]["data"]["after"] = deepcopy(original)
        planned = preview_rows(original, step["expect"]["changes"])
        step["result"]["traffic_preview"] = {"body": {"data": planned}}
        result = reload.verify(order, op, before, after)
        self.assertEqual("VERIFIED", result["status"], result)
        after["lanes"]["data"]["connections"][-1]["path"][1][0] = 1.0
        self.assertEqual("UNVERIFIED", reload.verify(order, op, before, after)["status"])
        after["lanes"]["data"]["connections"][-1]["path"][1][0] = 0.0
        planned["savedAfter"][-1]["unsafeConnection"] = False
        self.assertEqual("UNVERIFIED", reload.verify(order, op, before, after)["status"])

    def test_native_compatible_uturn_does_not_hide_protected_left_after_reload(self):
        order, op, before, after = fixture("protectedTurn")
        for packet_ in (before, after):
            data = packet_["signals"]["data"]
            plan = data["generatedPhasePlan"]
            centre, peer, _ = plan["movements"]
            peer.update(kind="UTurn", goMask=1, signalMask=1)
            plan["protectedLeftProven"] = False
            data["concurrentGreen"] = [{
                "centreLane": centre["lane"], "peerLane": peer["lane"], "peerKind": "UTurn", "phaseMask": 1, "sameSource": False,
                "nativeForward": "None", "nativeReverse": "None", "geometryForward": "None", "geometryReverse": "Merge",
            }]
        dispatch = order["steps"][0]["result"]["response"]["body"]["data"]
        dispatch["generatedPhasePlan"] = deepcopy(before["signals"]["data"]["generatedPhasePlan"])
        result = reload.verify(order, op, before, after)
        self.assertEqual("VERIFIED", result["status"], result)

        after["signals"]["data"]["concurrentGreen"][0]["geometryReverse"] = "Cross"
        result = reload.verify(order, op, before, after)
        self.assertEqual(("MATCH", "MISMATCH"), (result["persisted"], result["effective"]), result)

        after["signals"]["data"]["concurrentGreen"][0]["geometryReverse"] = "Merge"
        after["signals"]["data"]["generatedPhasePlan"]["movements"][0].update(goMask=0, signalMask=0)
        result = reload.verify(order, op, before, after)
        self.assertEqual(("MATCH", "MISMATCH"), (result["persisted"], result["effective"]), result)

    def test_first_tle_configuration_reloads_as_its_owned_native_plan(self):
        order, op, before, after = same_root_fixture("exclusivePedestrian")
        step = order["steps"][0]
        action = {"operation": reload.TLE_BOOTSTRAP}
        step["expect"]["changes"] = step["params"]["changes"] = action
        configured = {"pattern": "PermittedTurns", "pedestrianMode": "WithTraffic",
                      "patternFlags": 16, "mode": 2**32 - 1}
        for packet_ in (before, after):
            data = packet_["signals"]["data"]
            data["phaseConfiguration"] = configured.copy()
            data["configuration"] = {**configured, "pedestrianSignalGroupMask": 0}
            data["generatedPhasePlan"]["pedestrianSignalGroupMask"] = 0
            data["generatedPhasePlan"]["exclusivePedestrianProven"] = False
        original = before["signals"]["data"]
        plan = original["generatedPhasePlan"]
        step["expect"]["configuration_diff"] = {
            "operation": reload.TLE_BOOTSTRAP, "nativeDryRun": False, "before": None,
            "proposed": configured, "impact": original["phaseImpact"],
            "beforeGenerated": {"source": "native_mod_default", "groupCount": plan["groupCount"],
                                "effectiveDefault": {"pattern": "Vanilla", "pedestrianMode": "WithTraffic", "turnOnRed": False},
                                "nativeLanes": [{"lane": row["lane"], "role": "Crosswalk" if row["kind"] == "Crosswalk" else "Vehicle",
                                                 "signalMask": row["signalMask"], "nativeYieldMask": row["nativeYieldMask"]}
                                                for row in plan["movements"]]},
        }
        dispatch = step["result"]["response"]["body"]["data"]
        dispatch.update(observed=deepcopy(configured), generatedPhasePlan=deepcopy(plan))
        result = reload.verify(order, op, before, after)
        self.assertEqual("VERIFIED", result["status"], result)
        after["signals"]["data"]["generatedPhasePlan"]["movements"].pop()
        result = reload.verify(order, op, before, after)
        self.assertEqual(("MATCH", "UNVERIFIED"), (result["persisted"], result["effective"]), result)

    def test_removed_movement_that_returns_after_reload_is_a_mismatch(self):
        order, op, before, after = fixture("disable_connection")
        self.assertEqual("VERIFIED", reload.verify(order, op, before, after)["status"])
        data = after["lanes"]["data"]
        source, target = ({"edge": row["edge"], "lane": row["lane"]} for row in data["lanes"][:2])
        data["connections"].append({**data["connections"][0], "from": source, "to": target, "turn": "left"})
        result = reload.verify(order, op, before, after)
        self.assertEqual(("MATCH", "MISMATCH"), (result["persisted"], result["effective"]), result)

    def test_reload_cannot_hide_bicycle_loss_at_a_different_junction_source(self):
        order, op, before, after = fixture("disable_connection")
        for index, packet_ in enumerate((before, after)):
            data = packet_["lanes"]["data"]
            sibling = {"edge": data["lanes"][1]["edge"], "lane": index + 35}
            terminal = {field: data["lanes"][2][field] for field in ("edge", "lane")}
            data["lanes"].append({**data["lanes"][0], **sibling, "laneEntity": f"{920 + index}:1"})
            data["connections"].append({**data["connections"][0], "from": sibling, "to": terminal, "turn": "straight"})
            data["trafficSavedConnections"].append({"fromEdge": sibling["edge"], "fromLane": sibling["lane"],
                                                   "targets": [{**terminal, "pathMethodMask": 16386, "unsafeConnection": False}]})
        order["steps"][0]["result"]["response"]["body"]["data"]["after"] = deepcopy(before["lanes"]["data"])
        result = reload.verify(order, op, before, after)
        self.assertEqual("VERIFIED", result["status"], result)
        after["lanes"]["data"]["connections"][-1]["pathMethodMask"] = 2
        after["lanes"]["data"]["trafficSavedConnections"][-1]["targets"][0]["pathMethodMask"] = 2
        result = reload.verify(order, op, before, after)
        self.assertEqual(("MISMATCH", "MISMATCH"), (result["persisted"], result["effective"]), result)

    def test_later_approved_change_of_another_lane_does_not_fail_an_earlier_item(self):
        order, op, before, after = fixture("disable_connection")
        for index, packet_ in enumerate((before, after)):
            data = packet_["lanes"]["data"]
            sibling = {"edge": data["lanes"][1]["edge"], "lane": index + 35}
            data["lanes"].append({**data["lanes"][0], **sibling, "laneEntity": f"{920 + index}:1"})
            exits = [{**data["connections"][0], "from": sibling, "to": {key: row[key] for key in ("edge", "lane")}, "turn": turn}
                     for row, turn in ((data["lanes"][2], "straight"),)]
            data["connections"] += exits
        applied = deepcopy(before["lanes"]["data"])
        applied["connections"][-1]["turn"] = "right"  # what the other lane did before its own later step
        order["steps"][0]["result"]["response"]["body"]["data"]["after"] = applied
        self.assertEqual("VERIFIED", reload.verify(order, op, before, after)["status"])

    def test_pedestrian_item_still_verifies_after_a_later_protected_left_step(self):
        order, op, before, after = same_root_fixture("exclusivePedestrian")
        dispatch = order["steps"][0]["result"]["response"]["body"]["data"]
        dispatch["observed"].update(pattern="PermittedTurns", patternFlags=16)
        dispatch["generatedPhasePlan"].update(groupCount=2, timings=dispatch["generatedPhasePlan"]["timings"][:2])
        self.assertEqual("VERIFIED", reload.verify(order, op, before, after)["status"])
        dispatch["observed"]["pedestrianMode"] = "WithTraffic"
        self.assertEqual("UNVERIFIED", reload.verify(order, op, before, after)["status"])

    def test_pedestrian_item_survives_a_later_approved_lane_step_but_a_protected_left_does_not(self):
        """The later step dropped one vehicle movement and the game renumbered the lanes of the junction."""
        for operation, expected in (("exclusivePedestrian", "VERIFIED"), ("protectedTurn", "UNVERIFIED")):
            order, op, before, after = same_root_fixture(operation)
            dispatch = order["steps"][0]["result"]["response"]["body"]["data"]
            plan, impact = dispatch["generatedPhasePlan"], dispatch["impact"]
            for row in (*plan["movements"], *impact["laneGeometry"]):
                row["lane"] = row["lane"].replace(":1", ":9")
            impact["lanes"] = [ref.replace(":1", ":9") for ref in impact["lanes"]] + ["888:9"]
            impact["laneGeometry"].append({"lane": "888:9", **{key: point(50, z) for z, key in enumerate("abcd")}})
            plan["movements"].append({**plan["movements"][1], "lane": "888:9"})
            with self.subTest(operation=operation):
                self.assertEqual(expected, reload.verify(order, op, before, after)["status"])
        order, op, before, after = same_root_fixture("exclusivePedestrian")
        dispatch = order["steps"][0]["result"]["response"]["body"]["data"]
        extra = {"lane": "889:1", "kind": "Crosswalk"}  # a crossing the saved junction no longer has
        dispatch["generatedPhasePlan"]["movements"].append({**dispatch["generatedPhasePlan"]["movements"][2], **extra})
        dispatch["impact"]["lanes"].append("889:1")
        dispatch["impact"]["laneGeometry"].append({"lane": "889:1", **{key: point(60, z) for z, key in enumerate("abcd")}})
        self.assertEqual("UNVERIFIED", reload.verify(order, op, before, after)["status"])

    def test_movements_of_two_source_lanes_cannot_reload_from_one(self):
        order, op, before, after = same_root_fixture("protectedTurn")
        moves = after["signals"]["data"]["generatedPhasePlan"]["movements"]
        moves[1]["sourceLane"] = moves[0]["sourceLane"]
        result = reload.verify(order, op, before, after)
        self.assertEqual("UNVERIFIED", result["status"])
        self.assertIn("source-lane", result["reason"])

    def test_verdict_of_the_original_write_is_required(self):
        order, op, before, after = fixture("connection")
        order["steps"][0]["result"]["traffic_verdict"]["passed"] = False
        self.assertEqual("UNVERIFIED", reload.verify(order, op, before, after)["status"])

    def test_evidence_folders_find_the_same_junction_by_position(self):
        order, op, before, after = same_root_fixture("priority")
        with tempfile.TemporaryDirectory() as temp:
            sides = []
            for name, packet_ in (("saved", before), ("reloaded", after)):
                folder = Path(temp) / name
                folder.mkdir()
                for key in ("state_before", "state_after", "saves", "road_graph"):
                    wrapped = {"executed": True, "authorization": {"allowed": True}, "status": 200,
                               "body": json.dumps(packet_[key])}  # as the bridge_guard command prints it
                    (folder / f"{key}.json").write_text(json.dumps(wrapped), encoding="utf-8")
                (folder / "lanes-a.json").write_text(json.dumps(packet_["lanes"]), encoding="utf-16")  # Windows PowerShell redirection
                (folder / "lanes-b.json").write_text(json.dumps({**packet_["lanes"], "node": "77:1"}), encoding="utf-8")
                sides.append(folder)
            result = reload.verify(order, op, *reload.load_evidence(order, op, *sides))
            self.assertEqual("VERIFIED", result["status"], result)
            self.assertEqual({"saved": "10:1", "reloaded": "110:1"}, result["node_map"])
            with self.assertRaisesRegex(ValueError, "two evidence"):
                reload.load_evidence(order, op, sides[0], sides[1] / "lanes-a.json")

    def test_cli_reads_files_without_writing(self):
        order, op, before, after = fixture("priority")
        with tempfile.TemporaryDirectory() as temp:
            paths = [Path(temp) / file for file in ("order.json", "saved.json", "reloaded.json")]
            for path, payload in zip(paths, (order, before, after)):
                path.write_text(json.dumps(payload), encoding="utf-8")
            argv = ["--wo", str(paths[0]), "--op", op, "--saved", str(paths[1]), "--reloaded", str(paths[2])]
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(reload.main(argv), 0)
            self.assertEqual(json.loads(out.getvalue())["status"], "VERIFIED")
            self.assertEqual([json.loads(path.read_text()) for path in paths], [order, before, after])


if __name__ == "__main__":
    unittest.main()
