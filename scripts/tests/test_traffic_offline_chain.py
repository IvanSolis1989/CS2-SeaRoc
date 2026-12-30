"""Five-operation Traffic/TLE chain with an explicitly simulated transport and save."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import sys
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from test_plan_executor import ExecutorCase, SLOT, bridge_guard, city_plan, pe, work_order_lock
from test_rollback_slots import OPTIONS
from test_traffic_execute import TrafficCity
import plan_parts
import rollback_slots
import traffic_profile
import traffic_reload
import traffic_control_draft
import traffic_execute
import traffic_rules


CONNECTION = "REPLAY-CONNECTION"
TURN = "REPLAY-TURN"
PRIORITY = "REPLAY-PRIORITY"
PROTECTED = "REPLAY-PROTECTED"
PEDESTRIAN = "REPLAY-PEDESTRIAN"
SCENE = "11111111111111111111111111111111.2"
NEW_SCENE = "22222222222222222222222222222222.1"
CHECKPOINT = "fe000000-0000-4000-8000-000000000001"
CHECKPOINT_NAME = "offline-traffic-checkpoint"
THREE_SAVE_MODE = "same_root_three_saves_v1"
THREE_SAVE_GUIDS = {
    "formal": "ff000000-0000-4000-8000-000000000001",
    "test": "ff000000-0000-4000-8000-000000000002",
    "recovery": "ff000000-0000-4000-8000-000000000003",
}
THREE_SAVE_NAMES = dict(zip(THREE_SAVE_GUIDS, ("特拉普-正式保留", "特拉普-交通测试", "特拉普-备用恢复")))
CASES = (
    (CONNECTION, "lanes", "501:3", {
        "kind": "connection", "fromEdge": "611:2", "fromLane": 0,
        "toEdge": "612:1", "toLane": 1, "enabled": True,
    }),
    (TURN, "lanes", "502:3", {"kind": "turn", "fromEdge": "621:2", "fromLane": 0, "turn": "left"}),
    (PRIORITY, "lanes", "503:3", {"kind": "priority", "edge": "631:2", "lane": 0, "priority": "yield"}),
    (PROTECTED, "signals", "504:3", {"operation": "protectedTurn", "enabled": True}),
    (PEDESTRIAN, "signals", "505:3", {"operation": "exclusivePedestrian", "enabled": True}),
)


def _lane(edge, lane):
    return {"edge": edge, "lane": lane}


def _connection(source, target, turn):
    return {"from": source, "to": target, "turn": turn, "forbidden": False, "unsafeConnection": False,
            "pathMethodMask": traffic_rules.SHARED, "nativePriority": "default", "hasTrafficSignal": False}


def _lane_before(case_id):
    edge = {CONNECTION: 611, TURN: 621, PRIORITY: 631}[case_id]
    source, target, alternate = _lane(f"{edge}:2", 0), _lane(f"{edge + 1}:1", 1), _lane(f"{edge + 2}:1", 0)
    connections = [_connection(source, target, "left"), _connection(source, alternate, "straight")]
    return {
        "scope": "road_car_lanes",
        "lanes": [{**row, "incoming": row is source, "outgoing": row is not source, "nativePriority": "default",
                   "pathMethodMask": traffic_rules.SHARED} for row in (source, target, alternate)],
        "connections": connections[1:] if case_id == CONNECTION else connections,
        "trafficSavedConnections": [], "trafficSavedPriorities": [],
    }


def _lane_inventory(data, node, signals=None):
    edges = [row["edge"] for row in data["lanes"]]
    index = int(node.split(":")[0])
    data.update(node=node, trafficVersion="0.2.14.2", crosswalkInventoryComplete=True,
                crosswalkReason=None, crosswalks=[],
                approaches=[{"edge": edge, "bearing": i * 90} for i, edge in enumerate(edges)])
    for i, lane in enumerate(data["lanes"]):
        signal_ref = signals["phaseImpact"]["lanes"][i] if signals else None
        native = f'{signal_ref["index"]}:{signal_ref["version"]}' if signal_ref else f"{index + 500 + i}:1"
        lane.update(laneEntity=native, use="general", lateralOrder=1,
                    lateralOrderIncoming=1 if lane["incoming"] else None,
                    lateralOrderOutgoing=1 if lane["outgoing"] else None,
                    lateralOrderBasis="native_edge_tangent_and_lane_endpoint_left_to_right_in_travel_direction")
    for i, row in enumerate(data["connections"]):
        row.update(laneEntity=f"{index + 800 + i}:1", path=[[-3, 0], [0, 0], [0, 3]])
    return data


def _ref(entity):
    index, version = map(int, entity.split(":"))
    return {"index": index, "version": version}


def _point(x, z):
    return {"x": x, "y": 7.0, "z": z}


def _signal_changes(case_id, node):
    protected = case_id == PROTECTED
    config = {"pattern": "PermittedTurns", "patternFlags": 16, "mode": 0, "pedestrianMode": "WithTraffic"}
    projected = {**config, **({"pattern": "ProtectedTurns", "patternFlags": 18, "mode": 4294967295}
                              if protected else {"pedestrianMode": "Exclusive"})}
    edge = 641 if protected else 651
    lane, walk_lane = _ref(f"{edge + 100}:1"), _ref(f"{edge + 101}:1")
    remote = int(node.split(":")[0]) + 900
    impact = {
        "node": _ref(node), "nodePosition": _point(0, 0), "lanes": [lane, walk_lane],
        "edges": [{"edge": _ref(f"{edge}:2"), "start": _ref(f"{remote}:1"), "end": _ref(node)},
                  {"edge": _ref(f"{edge + 1}:1"), "start": _ref(node), "end": _ref(f"{remote + 1}:1")}],
        "laneGeometry": [
            {"lane": lane, **dict(zip("abcd", [_point(-4, 0), _point(-1, 0), _point(0, 1), _point(0, 4)]))},
            {"lane": walk_lane, **dict(zip("abcd", [_point(-4, 2), _point(-2, 2), _point(2, 2), _point(4, 2)]))},
        ],
    }

    def reading(selected, vehicle_go, vehicle_yield, walk, dedicated):
        phases = {
            "groupCount": 2, "pedestrianSignalGroupMask": dedicated,
            "timings": [{"phase": phase, "maximumSteps": 20, "clearanceSteps": 4} for phase in (1, 2)],
            "movements": [
                {"lane": lane, "sourceLane": lane, "kind": "CentreTurn", "goMask": vehicle_go,
                 "yieldMask": vehicle_yield, "signalMask": vehicle_go | vehicle_yield,
                 "nativeYieldMask": vehicle_yield, "yieldRespectsPriority": 0},
                {"lane": walk_lane, "sourceLane": None, "kind": "Crosswalk",
                 "goMask": walk, "yieldMask": 0, "signalMask": walk, "nativeYieldMask": 0, "yieldRespectsPriority": 0},
            ],
            "nativeInitializationPending": False,
            "protectedLeftProven": selected["pattern"] == "ProtectedTurns",
            "exclusivePedestrianProven": selected["pedestrianMode"] == "Exclusive",
        }
        return {
            "coordination": None, "leftHandTraffic": False, "tleVersion": "fixture-tle",
            "native": {"signalGroupCount": phases["groupCount"]},
            "configuration": {**selected, "pedestrianSignalGroupMask": dedicated},
            "phaseConfiguration": selected, "phaseImpact": impact,
            "phaseProposals": [{"operation": "protectedTurn" if protected else "exclusivePedestrian",
                                "enabled": True, "proposed": projected}],
            "generatedPhasePlan": phases, "concurrentGreen": [],
        }

    before = reading(config, 0, 1, 1, 0)
    after = reading(projected, 1, 0, 2, 0) if protected else reading(projected, 0, 1, 2, 2)
    return before, after


class IsolatedTrafficReplay(TrafficCity):
    """Stand-in for native observations and replies. No native code executes here."""

    def __init__(self):
        super().__init__()
        self.session.update(trafficRuntimeProfile=traffic_execute.ISOLATED_PROFILE, nextTrafficScene=SCENE,
                            trafficIsolatedStorage=True, instigatorGuid="fa000000-0000-4000-8000-000000000001")
        self.bridge_scene = SCENE
        junctions, results = {}, {}
        for case_id, kind, node, _ in CASES:
            if kind == "lanes":
                junctions[node] = _lane_inventory(_lane_before(case_id), node)
            else:
                junctions[node], results[node] = _signal_changes(case_id, node)
        self.start_direct(junctions, results)
        self.expected = {node: (kind, changes) for _, kind, node, changes in CASES}

    def envelope(self, kind, query, **fields):
        return super().envelope(kind, query, runtimeProfile=traffic_execute.ISOLATED_PROFILE,
                                isolatedStorage=True, **fields)

    def get(self, path, query):
        if not path.startswith("/next/traffic/"):
            return super().get(path, query)
        node = query["node"]
        if node not in self.native_rows:
            return 409, self.envelope(path.rsplit("/", 1)[-1], query, status="NODE_NOT_FOUND")
        return self.envelope(path.rsplit("/", 1)[-1], query, status="OK", data=self.native_rows[node])

    def post(self, path, params):
        if "/traffic/" not in path:
            return super().post(path, params)
        self.posts.append((path, deepcopy(params)))
        kind, changes = self.expected[params["node"]]
        assert params.get("changes", changes) == changes
        if params["scene"] != self.bridge_scene:
            return 409, self.envelope(kind, params, status="SCENE_CHANGED", applied=False, data=None)
        assert path.removesuffix("/undo").endswith(f"/{kind}")
        if "/preview/" in path and self.preview_kind == "diagnostic":
            return 409, self.envelope(kind, params, status="NATIVE_PREVIEW_UNSUPPORTED", state="unsupported",
                                      previewKind="diagnostic", previewToken=None, applied=False)
        return self.direct(path, params)


class SameRootTrafficReplay(IsolatedTrafficReplay):
    """Model the native same-root mode contract under injected transport."""

    def __init__(self):
        super().__init__()
        self.session["sessionGuid"] = "ff000000-0000-4000-8000-000000000004"
        self.checkpoints = [self._checkpoint(role, THREE_SAVE_NAMES[role], guid)
                            for role, guid in THREE_SAVE_GUIDS.items()]
        self.session.update(trafficIsolationMode=THREE_SAVE_MODE, trafficIsolatedStorage=False,
                            trafficSaveCheckpoints=self.checkpoints, editsSinceCheckpoint=0, options=dict(OPTIONS))
        self._select(self.checkpoints[1])
        self.saves = [self._save_row(proof["name"], proof["checkpointGuid"], "2026-01-01T00:00:00+00:00")
                      for proof in self.checkpoints]
        self.saves += [self._save_row(name, f"fa000000-0000-4000-8000-{i:012d}", "2026-01-01T00:00:00+00:00")
                       for i, name in enumerate(work_order_lock.BASELINE_SLOTS, 1)]
        self.write_log = []

    def _checkpoint(self, role, name, guid):
        return {"role": role, "name": name, "checkpointGuid": guid, "sessionGuid": self.session["sessionGuid"]}

    def _save_row(self, name, guid, modified):
        return {"name": name, "cityName": "特拉普", "id": "User/" + guid.replace("-", ""), "autoSave": False,
                "checkpointGuid": guid, "sessionGuid": self.session["sessionGuid"],
                "valid": True, "local": True, "lastModified": modified}

    def _select(self, checkpoint):
        self.session.update(trafficSaveCheckpoint=checkpoint, instigatorGuid=checkpoint["checkpointGuid"],
                            trafficRuntimeProfile=traffic_execute.ISOLATED_PROFILE if checkpoint["role"] == "test" else None)

    def envelope(self, kind, query, **fields):
        return TrafficCity.envelope(self, kind, query, runtimeProfile=self.session["trafficRuntimeProfile"],
                                   isolationMode=THREE_SAVE_MODE, isolatedStorage=False,
                                   saveCheckpoints=deepcopy(self.checkpoints),
                                   saveCheckpoint=deepcopy(self.session["trafficSaveCheckpoint"]), **fields)

    def snapshot(self, revision):
        snapshot = super().snapshot(revision)
        snapshot["state"]["cityName"] = "特拉普"
        return snapshot

    def get(self, path, query):
        if path == "/state":
            return {**super().get(path, query), "cityName": "特拉普"}
        if path == "/game/saves":
            return {"count": len(self.saves), "saves": deepcopy(self.saves),
                    "userDataPathVerified": True, "userDataPath": r"X:\offline-traffic-test-root"}
        return super().get(path, query)

    def post(self, path, params):
        self.write_log.append((path, deepcopy(params)))
        if path != "/game/save":
            if self.session["trafficRuntimeProfile"] != traffic_execute.ISOLATED_PROFILE:
                raise AssertionError("Any mutating request on a protected or reloaded asset is a replay failure")
            return super().post(path, params)
        name = params.get("name")
        assert self.session["trafficSaveCheckpoint"] == self.checkpoints[1]
        assert name in work_order_lock.TRAFFIC_BASELINE_SLOTS or name.startswith("post-traffic-")
        assert params.get("expectTrafficScene") == self.bridge_scene
        assert params.get("expectSession") == self.session["sessionGuid"]
        assert params.get("expectLoadGeneration") == str(self.session["loadGeneration"])
        assert set(params) == {"name", "expectTrafficScene", "expectSession", "expectLoadGeneration"}
        frame, stamp = self.frame, rollback_slots._now()
        guid = f"fb000000-0000-4000-8000-{len(self.write_log):012d}"
        self.saves = [row for row in self.saves if row["name"] != name] + [self._save_row(name, guid, stamp)]
        self.session.update(lastSave={"name": name, "status": "completed", "frameIndex": frame,
                                      "startedAt": stamp, "checkpointGuid": guid}, editsSinceCheckpoint=0)
        return {"saved": True}


class OfflineTrafficChain(ExecutorCase):
    report = {}
    city_class = IsolatedTrafficReplay

    def setUp(self):
        super().setUp()
        socket_call = patch("socket.socket.connect", side_effect=AssertionError("Offline replay opened a socket"))
        socket_call.start()
        self.addCleanup(socket_call.stop)
        self.city = self.city_class()
        base_path = self.plan_path.with_name("base.json")
        cases_path = self.dir / "cases.json"
        base = self.small_plan(synthetic=False)
        self._write(base_path, base)
        rows = []
        for case_id, kind, node, changes in CASES:
            saved = self.city.get(f"/next/traffic/{kind}", {"node": node})
            observation_path = self.dir / f"{case_id}.json"
            self._write(observation_path, saved)
            rows.append({"id": case_id, "phase": 1, "node": node, "changes": changes,
                         "observation": observation_path.name})
        cases = {"schema_version": 1, "cases": rows}
        self._write(cases_path, cases)
        self.draft = traffic_control_draft.make_draft(city_plan.load_plan(base_path), base_path, cases, cases_path)
        self.assertEqual("REVIEW_REQUIRED", self.draft["status"])
        part_path = base_path.parent / f"{base['proposal_id']}.parts" / f"{plan_parts.TRAFFIC}.json"
        part_path.parent.mkdir()
        self._write(part_path, self.draft["part"])
        self.merged = plan_parts.merge(base, base_path, self.city.snapshot(self.revision), self.plan_path)
        self.assertTrue(self.merged["ok"], self.merged)
        self.assertEqual(0, self.merged["after"]["errors"], self.merged)
        self.approval = city_plan.approve(city_plan.load_plan(self.plan_path), [1],
                                         "SYNTHETIC OFFLINE FIXTURE", "TEMPORARY TEST APPROVAL ONLY")
        self._write(self.plan_path.with_name("plan-a.approval.json"), self.approval)
        self.compile()
        self._baseline()

    @staticmethod
    def _write(path, value):
        path.write_text(json.dumps(value, allow_nan=False), encoding="utf-8")

    def _baseline(self):
        ledger = work_order_lock.ledger_path(self.lock_path)
        ledger.parent.mkdir(exist_ok=True)
        saved = {key: self.order()[key] for key in ("save_id", "synthetic", "wo_id", "revision")}
        saved.update(saved_at=self.city.saves[0]["lastModified"], session_guid=self.city.session["sessionGuid"])
        self._write(ledger, {"cities": {}, "slots": {SLOT: saved}, "pending": None, "history": []})
        self.audit(synthetic=False, build_allowed=False, health_blockers=["FORECAST_BREACHED"])

    def _run_case(self, case_id):
        return self.run_order(wanted=lambda step: step["op_id"] == case_id, max_ops=1)

    def _step(self, case_id):
        return next(step for step in self.order()["steps"] if step["op_id"] == case_id)

    def _reload_packets(self, case_id, kind, node):
        """Model a distinct reload with new native IDs and unchanged physical geometry."""
        index = int(node.split(":")[0])
        after_dispatch = deepcopy(self.city.native_rows[node])
        signals = after_dispatch if kind == "signals" else None
        if signals:
            edges = [f'{row["edge"]["index"]}:{row["edge"]["version"]}' for row in signals["phaseImpact"]["edges"]]
            lane_data = {"scope": "road_car_lanes", "connections": [], "trafficSavedConnections": [],
                         "trafficSavedPriorities": [],
                         "lanes": [{**_lane(edge, 0), "incoming": i == 0, "outgoing": i != 0,
                                    "nativePriority": "default"} for i, edge in enumerate(edges)]}
        else:
            lane_data = after_dispatch
            edges = [lane["edge"] for lane in lane_data["lanes"]]
        if signals:
            _lane_inventory(lane_data, node, signals)

        center = {"x": 0.0, "y": 7.0, "z": 0.0}
        far = [{"x": -100.0, "y": 7.0, "z": 0.0}, {"x": 0.0, "y": 7.0, "z": 100.0},
               {"x": 100.0, "y": 7.0, "z": 0.0}]
        graph = {"roadsMatched": len(edges), "roads": [],
                 "junctions": [{"node": node, "position": center, "roadsConnected": len(edges)}]}
        for i, edge in enumerate(edges):
            remote = index + 900 + i
            start, end = (remote, index) if i == 0 else (index, remote)
            start_pos, end_pos = (far[i], center) if i == 0 else (center, far[i])
            graph["roads"].append({"road": edge, "startNode": start, "endNode": end,
                                   "prefab": "Small Road", "length": 100, "start": start_pos, "end": end_pos})

        state, saves, output = self._checkpoint_packets(case_id)
        frame = state["simulation"]["frameIndex"]
        saved = {
            "state_before": state, "state_after": deepcopy(state), "road_graph": graph,
            "lanes": self.city.envelope("lanes", {"node": node}, status="OK", data=lane_data),
            "saves": saves,
        }
        if signals:
            saved["signals"] = self.city.envelope("signals", {"node": node}, status="OK", data=signals)

        def renumber(value):
            if isinstance(value, dict):
                if set(value) == {"index", "version"}:
                    return {"index": value["index"] + 10000, "version": 9}
                return {key: item + 10000 if key in ("startNode", "endNode") else renumber(item)
                        for key, item in value.items()}
            if isinstance(value, list):
                return [renumber(row) for row in value]
            if isinstance(value, str) and traffic_execute.entity(value):
                return f"{int(value.split(':')[0]) + 10000}:9"
            return value

        reloaded = renumber(saved)
        for key in ("state_before", "state_after"):
            newer = reloaded[key]
            newer["simulation"]["frameIndex"] = frame + 12
            newer["session"].update(lastSave=None, lastLoad=None, instigatorGuid=output["checkpointGuid"],
                                    loadedFrameIndex=frame, trafficRuntimeProfile=None)
            if "trafficSaveCheckpoint" in newer["session"]:
                newer["session"]["trafficSaveCheckpoint"] = output
        for channel in ("lanes", "signals"):
            if channel in reloaded:
                reloaded[channel].update(frame=frame + 12, runtimeProfile=None)
                if "saveCheckpoint" in reloaded[channel]:
                    reloaded[channel]["saveCheckpoint"] = output
        session = state["session"]
        scene, generation = NEW_SCENE, 1
        if session.get("trafficIsolationMode") == THREE_SAVE_MODE:
            # The native author registry lives in this bridge process only.
            generation = session["loadGeneration"] + 1
            scene = f'{session["nextTrafficScene"].rsplit(".", 1)[0]}.{generation}'
        self._set_reloaded_scene(reloaded, scene, generation)
        return saved, reloaded

    @staticmethod
    def _set_reloaded_scene(packet, scene, generation):
        for key in ("state_before", "state_after"):
            packet[key]["session"].update(nextTrafficScene=scene, loadGeneration=generation)
        for channel in ("lanes", "signals"):
            if channel in packet:
                packet[channel].update(scene=scene, loadGeneration=generation)

    def _checkpoint_packets(self, case_id):
        state = deepcopy(self.city.get("/state", {}))
        timestamp = self._step(case_id)["result"]["sent_at"]
        frame = state["simulation"]["frameIndex"]
        state["session"].update(editsSinceCheckpoint=0, lastSave={
            "status": "completed", "name": CHECKPOINT_NAME, "frameIndex": frame, "startedAt": timestamp,
        })
        saves = {"count": 1, "saves": [{"name": CHECKPOINT_NAME, "id": "User/" + CHECKPOINT.replace("-", ""), "local": True,
                                       "valid": True, "sessionGuid": self.city.session["sessionGuid"],
                                       "lastModified": timestamp}]}
        return state, saves, {"checkpointGuid": CHECKPOINT}

    def test_five_operations_follow_approved_plan_and_settle_after_readback(self):
        stages = [
            "draft", "merge", "fixture_approval", "compile", "preview", "dispatch", "readback", "verify", "reload_compare",
        ]
        results = []
        for case_id, kind, node, changes in CASES:
            with self.subTest(case=case_id):
                drafted = next(row for row in self.draft["cases"] if row["id"] == case_id)
                actual_hash = hashlib.sha256((self.dir / f"{case_id}.json").read_bytes()).hexdigest()
                self.assertEqual(actual_hash, drafted["source_sha256"])
                self.assertFalse(drafted["send_authorized"])
                self.assertEqual(self.approval["plan_sha256"], self.order()["plan_sha256"])
                self.assertEqual({"node": node, "changes": changes}, self._step(case_id)["params"])
                original_posts = len(self.city.posts)
                original_states = self.states()
                seen_before_dispatch = []

                def apply_once(request_kind, params):
                    step = self._step(case_id)
                    seen_before_dispatch.append((step["state"], step["attempts"]))
                    return self.city.commit(request_kind, params)

                self.city.after_dispatch = apply_once
                result = self._run_case(case_id)
                self.assertEqual(("PHASE_PARTIAL", 1), (result["code"], result["sent"]), result)
                self.assertEqual([("sent", 1)], seen_before_dispatch)
                self.assertEqual(
                    [f"/build/preview/traffic/{kind}", f"/build/traffic/{kind}"],
                    [path for path, _ in self.city.posts[original_posts:]],
                )
                step = self._step(case_id)
                self.assertEqual(("ok", 1, "built"), (step["state"], step["attempts"],
                                                      step["result"]["traffic_readback"]["found"]))
                self.assertEqual({**original_states, case_id: "ok"}, self.states())
                self.assertIn(case_id, self.verify()["built"])
                self.assertEqual(0, self._run_case(case_id)["sent"])
                self.assertEqual(original_posts + 2, len(self.city.posts))
                self.assertFalse(self.lock_path.exists())
                saved, reloaded = self._reload_packets(case_id, kind, node)
                read_after_reload = traffic_reload.verify(self.order(), case_id, saved, reloaded)
                self.assertEqual("VERIFIED", read_after_reload["status"], read_after_reload)
                self.assertEqual(("MATCH", "MATCH"), (read_after_reload["persisted"], read_after_reload["effective"]))
                old_session, new_session = saved["state_after"]["session"], reloaded["state_after"]["session"]
                old_instance = old_session["nextTrafficScene"].rsplit(".", 1)[0]
                new_instance = new_session["nextTrafficScene"].rsplit(".", 1)[0]
                if read_after_reload["checkpoint"]["isolation_mode"] == THREE_SAVE_MODE:
                    self.assertEqual(old_instance, new_instance)
                    self.assertGreater(new_session["loadGeneration"], old_session["loadGeneration"])
                    self.assertIsNone(new_session["lastLoad"])
                else:
                    self.assertNotEqual(old_instance, new_instance)
                if case_id == CONNECTION and read_after_reload["checkpoint"]["isolation_mode"] == THREE_SAVE_MODE:
                    restarted = deepcopy(reloaded)
                    self._set_reloaded_scene(restarted, NEW_SCENE, 1)
                    stale_proof = traffic_reload.verify(self.order(), case_id, saved, restarted)
                    self.assertEqual("UNVERIFIED", stale_proof["status"], stale_proof)
                    for key in ("state_before", "state_after"):
                        restarted[key]["session"]["trafficSaveCheckpoint"] = None
                    restarted["lanes"]["saveCheckpoint"] = None
                    no_author = traffic_reload.verify(self.order(), case_id, saved, restarted)
                    self.assertEqual("UNVERIFIED", no_author["status"], no_author)
                    self.report["restart_loses_output_author"] = {
                        "without_process_proof": no_author["status"],
                        "with_stale_claimed_proof": stale_proof["status"], "writes": 0,
                    }
                    contradicted = deepcopy(reloaded)
                    contradicted["lanes"]["runtimeProfile"] = traffic_execute.ISOLATED_PROFILE
                    blocked = traffic_reload.verify(self.order(), case_id, saved, contradicted)
                    self.assertEqual("UNVERIFIED", blocked["status"], blocked)
                    self.report["reload_wrong_writable_profile"] = {"status": blocked["status"], "writes": 0}
                if case_id == CONNECTION:
                    wrong_load = deepcopy(reloaded)
                    for key in ("state_before", "state_after"):
                        wrong_load[key]["session"]["instigatorGuid"] = "fe000000-0000-4000-8000-000000000002"
                    check = traffic_reload.verify(self.order(), case_id, saved, wrong_load)
                    self.assertEqual("UNVERIFIED", check["status"], check)
                    self.report["wrong_checkpoint"] = {"status": check["status"], "new_dispatches": 0}
                    incomplete = deepcopy((saved, reloaded))
                    for packet in incomplete:
                        data = packet["lanes"]["data"]
                        data["connections"].pop()
                        data["trafficSavedConnections"][0]["targets"].pop()
                    check = traffic_reload.verify(self.order(), case_id, *incomplete)
                    self.assertEqual(("MISMATCH", "MISMATCH", "MISMATCH"),
                                     (check["status"], check["persisted"], check["effective"]), check)
                    self.report["reload_shared_lane_omission"] = {
                        "status": check["status"], "persisted": check["persisted"], "effective": check["effective"],
                    }
                if case_id == PROTECTED:
                    incomplete = deepcopy((saved, reloaded))
                    for packet in incomplete:
                        packet["signals"]["data"]["generatedPhasePlan"]["movements"].pop()
                    check = traffic_reload.verify(self.order(), case_id, *incomplete)
                    self.assertEqual(("UNVERIFIED", "MATCH", "UNVERIFIED"),
                                     (check["status"], check["persisted"], check["effective"]), check)
                    self.assertIn("original successful native application", check["reason"])
                    self.report["reload_shared_phase_omission"] = {
                        "status": check["status"], "persisted": check["persisted"], "effective": check["effective"],
                    }
                if case_id == PEDESTRIAN:
                    missing_source = deepcopy(reloaded)
                    crossing = missing_source["signals"]["data"]["generatedPhasePlan"]["movements"][1]
                    self.assertIn("sourceLane", crossing)
                    self.assertIsNone(crossing.pop("sourceLane"))
                    check = traffic_reload.verify(self.order(), case_id, saved, missing_source)
                    self.assertEqual(("UNVERIFIED", "MATCH", "UNVERIFIED"),
                                     (check["status"], check["persisted"], check["effective"]), check)
                    self.report["reload_missing_crossing_source"] = {
                        "status": check["status"], "persisted": check["persisted"], "effective": check["effective"],
                    }
                self.assertNotEqual(saved["lanes"]["node"], reloaded["lanes"]["node"])
                self.assertEqual(original_posts + 2, len(self.city.posts))
                results.append({"id": case_id, "stages": stages, "route": step["route"],
                                "operation": changes.get("kind") or changes["operation"],
                                "preview_kind": step["result"]["traffic_preview"]["body"]["previewKind"],
                                "simulated_dispatches": 1, "replay_dispatches": 0, "readback": "built",
                                "simulated_reload": {"status": read_after_reload["status"],
                                                     "load_source": read_after_reload["checkpoint"]["load_source"],
                                                     "archive_name": read_after_reload["checkpoint"]["slot"],
                                                     "archive_guid": read_after_reload["checkpoint"]["checkpoint_guid"],
                                                     "same_bridge_instance": old_instance == new_instance,
                                                     "generation_before": old_session["loadGeneration"],
                                                     "generation_after": new_session["loadGeneration"],
                                                     "before_node": saved["lanes"]["node"],
                                                     "after_node": reloaded["lanes"]["node"]}})
        self.report["operations"] = results

    def test_failures_send_zero_formal_requests(self):
        cases = []
        self.city.preview_kind = "diagnostic"
        for case_id, _, _, _ in CASES:
            with self.subTest(case=case_id):
                result = self._run_case(case_id)
                self.assertEqual(("PREVIEW_UNAVAILABLE", 0), (result["code"], result["sent"]), result)
                self.assertEqual(0, self._step(case_id)["attempts"])
                cases.append(case_id)
        self.assertFalse(self.city.formal())
        self.assertFalse(self.lock_path.exists())
        self.report["diagnostic_only"] = {"cases": cases, "simulated_dispatches": 0}

    def test_signal_acknowledgement_cannot_replace_missing_effective_movement(self):
        def incomplete_native_readback(kind, params):
            body = self.city.commit(kind, params)
            # Keep the approved configuration and impact intact. The independently
            # queried effective plan loses only the crossing movement.
            actual = deepcopy(self.city.native_rows[params["node"]])
            actual["generatedPhasePlan"]["movements"].pop()
            self.city.native_rows[params["node"]] = actual
            return body

        self.city.after_dispatch = incomplete_native_readback
        result = self._run_case(PROTECTED)
        self.assertEqual(("TRAFFIC_NOT_EFFECTIVE", 1, "pending"), (result["code"], result["sent"], self.states()[PROTECTED]))
        self.assertEqual(["/build/traffic/signals", "/build/traffic/signals/undo"], [path for path, _ in self.city.formal()])
        node, = (node for case, _, node, _ in CASES if case == PROTECTED)
        self.assertEqual("PermittedTurns", self.city.native_rows[node]["phaseConfiguration"]["pattern"])
        self.report["generated_movement_missing"] = {"state": "undone", "replay_dispatches": 0}

    def test_existing_priority_is_observed_without_counting_a_new_send(self):
        node, = (node for case, _, node, _ in CASES if case == PRIORITY)
        change = self.city.expected[node][1]
        self.city.native_rows[node] = traffic_rules.write(
            self.city.native_rows[node], change, traffic_rules.plan(self.city.native_rows[node], change))
        result = self._run_case(PRIORITY)
        self.assertEqual(0, result["sent"])
        self.assertEqual([], self.city.formal())
        reading = self._step(PRIORITY)["result"]["traffic_readback"]
        self.assertEqual("observed_existing", reading["found"])
        self.assertFalse(reading["applied_in_this_run"])

    def test_priority_that_misses_one_original_movement_is_undone(self):
        def one_movement_less(kind, params):
            def lose(row):
                row["connections"].pop()
                return row
            return self.city.commit(kind, params, lose)

        self.city.after_dispatch = one_movement_less
        result = self._run_case(PRIORITY)
        self.assertEqual(("TRAFFIC_NOT_EFFECTIVE", 1, "pending"), (result["code"], result["sent"], self.states()[PRIORITY]), result)
        self.assertEqual(2, len(self.city.native_rows["503:3"]["connections"]))
        self.city.after_dispatch = None
        self.assertEqual(1, self._run_case(PRIORITY)["sent"])
        self.assertEqual("ok", self.states()[PRIORITY])

    def test_clean_native_refusal_remains_definite_without_fabricating_readback(self):
        def refuse(kind, params):
            return 409, self.city.envelope(kind, params, status="REFUSED", applied=False, cleanupVerified=True,
                                           writeFenceActive=False, data={"reason": "saved_value_changed"})

        self.city.after_dispatch = refuse
        result = self._run_case(PRIORITY)
        self.assertEqual(("REQUEST_REFUSED", 1, "pending"),
                         (result["code"], result["sent"], self.states()[PRIORITY]), result)
        self.assertEqual(1, len(self.city.formal()))
        self.assertNotIn("traffic_readback", self._step(PRIORITY)["result"])

    def test_clean_scope_does_not_resolve_a_reported_unknown_native_application(self):
        def uncertain(kind, params):
            self.city.commit(kind, params)
            return 503, self.city.envelope(kind, params, status="APPLY_UNVERIFIED", applied=None, cleanupVerified=True,
                                           writeFenceActive=True, data={"reason": "readback_incomplete"})

        self.city.after_dispatch = uncertain
        result = self._run_case(PRIORITY)
        self.assertEqual(("STEP_UNKNOWN", 1, "unknown"),
                         (result["code"], result["sent"], self.states()[PRIORITY]), result)
        self.assertEqual(0, self._run_case(PRIORITY)["sent"])
        self.assertEqual(1, len(self.city.formal()))

    def test_native_signal_returns_unknown_after_apply_timeout(self):
        def native_application_uncertain(kind, params):
            return 503, self.city.envelope(kind, params, status="APPLY_UNVERIFIED", applied=None, cleanupVerified=False,
                                           data={"reason": "tle_initialization_did_not_finish_at_the_original_frame"})

        self.city.after_dispatch = native_application_uncertain
        result = self._run_case(PEDESTRIAN)
        self.assertEqual(("STEP_UNKNOWN", 1), (result["code"], result["sent"]), result)
        self.assertEqual(0, self._run_case(PEDESTRIAN)["sent"])
        self.assertEqual(1, len(self.city.formal()))
        self.assertFalse(self.lock_path.exists())
        self.report["native_apply_timeout"] = {"state": "unknown", "initial_dispatches": 1, "replay_dispatches": 0}

    def test_unknown_after_timeout_remains_frozen_across_restart_and_recompile(self):
        def timeout(kind, params):
            if "previewToken" in params:
                self.city.commit(kind, params)
                self.city.native_rows.pop(params["node"])
            raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "synthetic missing acknowledgement")

        self.city.after_dispatch = self.city.after_undo = timeout
        first = self._run_case(CONNECTION)
        self.assertEqual(("STEP_UNKNOWN", 1, "unknown"), (first["code"], first["sent"], self.states()[CONNECTION]))
        same_order = self._run_case(CONNECTION)
        self.assertEqual(("STEP_UNKNOWN", 0), (same_order["code"], same_order["sent"]))
        self.revision += 1
        self.compile()
        self._baseline()
        recompiled = self._run_case(CONNECTION)
        self.assertEqual(("STEP_UNKNOWN", 0), (recompiled["code"], recompiled["sent"]))
        self.assertEqual("unknown", self.states()[CONNECTION])
        changed_load = self.city.get("/state", {})["session"]
        changed_load.update(nextTrafficScene=NEW_SCENE, loadGeneration=1, loadedFrameIndex=self.city.frame)
        self.city.bridge_scene = NEW_SCENE
        after_reload = self._run_case(CONNECTION)
        self.assertEqual(0, after_reload["sent"], after_reload)
        self.assertEqual("unknown", self.states()[CONNECTION])
        self.assertEqual(1, [path for path, _ in self.city.formal()].count("/build/traffic/lanes"))
        self.assertFalse(self.lock_path.exists())
        self.report["unknown"] = {"id": CONNECTION, "initial_dispatches": 1, "new_load_replay_dispatches": 0,
                                  "same_order_replay_dispatches": 0, "recompiled_replay_dispatches": 0}


class SameRootOfflineTrafficChain(OfflineTrafficChain):
    city_class = SameRootTrafficReplay
    report = {}

    @property
    def order_path(self):
        return self.dir / "work-orders" / "plan-a-p1.json"

    @contextmanager
    def _traffic_lock(self, **fields):
        identity = {key: self.order()[key] for key in ("save_id", "run_id", "wo_id", "synthetic", "revision")}
        held = work_order_lock.acquire(**{**identity, **fields}, lock_path=self.lock_path, traffic_test=True)
        try:
            yield held["token"]
        finally:
            work_order_lock.release(held["token"], lock_path=self.lock_path)

    def _rollback(self, token):
        return rollback_slots.Rollback(token, lock_path=self.lock_path, transport=self.city, timeout=0.2, traffic_test=True)

    def _baseline(self):
        original_ledger = work_order_lock.ledger_path(self.lock_path)
        if not original_ledger.exists():
            original_ledger.parent.mkdir(parents=True, exist_ok=True)
            self._write(original_ledger, {"cities": {}, "slots": {}, "pending": None, "history": []})
        self.original_ledger_bytes = original_ledger.read_bytes()
        self.protected_saves = self._protected_rows()
        profile = traffic_profile.make_profile(self.city.get("/game/saves", {}))
        self.assertEqual(THREE_SAVE_MODE, profile["mode"])
        self.assertEqual({role: profile[f"{role}SaveGuid"] for role in THREE_SAVE_GUIDS}, THREE_SAVE_GUIDS)
        self.assertEqual(self.city.session["sessionGuid"], profile["citySessionGuid"])
        summary = work_order_lock.traffic_root(self.lock_path) / "snapshot" / "audit_summary.json"
        summary.parent.mkdir(parents=True, exist_ok=True)
        self.audit(synthetic=False, build_allowed=False, health_blockers=["FORECAST_BREACHED"])
        summary.write_bytes(self.summary_path.read_bytes())
        with self._traffic_lock() as token:
            result = self._rollback(token).save(
                approved_by="OFFLINE FIXTURE", evidence="test-only baseline setup", traffic_order=self.order_path,
            )
        self.assertEqual(("SAVED", True), (result["code"], result["ok"]), result)
        self.traffic_slot = result["slot"]
        self.assertIn(self.traffic_slot, work_order_lock.TRAFFIC_BASELINE_SLOTS)
        self.assertEqual(self.protected_saves, self._protected_rows())
        self.assertEqual(self.original_ledger_bytes, original_ledger.read_bytes())

    def _protected_rows(self):
        names = set(THREE_SAVE_NAMES.values()) | set(work_order_lock.BASELINE_SLOTS)
        return [deepcopy(row) for row in self.city.saves if row["name"] in names]

    def _run_case(self, case_id):
        with self._traffic_lock() as token:
            return pe.run(self.order_path, token, self.traffic_slot, transport=self.city,
                          wanted=lambda step: step["op_id"] == case_id, max_ops=1, max_seconds=600)

    def _checkpoint_packets(self, case_id):
        with self._traffic_lock() as token:
            archived = self._rollback(token).archive(traffic_order=self.order_path)
        self.assertEqual(("ARCHIVED", True), (archived["code"], archived["ok"]), archived)
        state = deepcopy(self.city.get("/state", {}))
        saves = self.city.get("/game/saves", {})
        [row] = [row for row in saves["saves"] if row["name"] == archived["name"]]
        self.assertIsNotNone(traffic_reload.TRAFFIC_ARCHIVE.fullmatch(row["name"]))
        output = self.city._checkpoint("test_output", row["name"], row["checkpointGuid"])
        self.assertNotIn(output["checkpointGuid"], THREE_SAVE_GUIDS.values())
        self.assertEqual(self.protected_saves, self._protected_rows())
        original_ledger = work_order_lock.ledger_path(self.lock_path)
        self.assertEqual(self.original_ledger_bytes, original_ledger.read_bytes())
        self.report["protected_assets"] = {"same_city_distinct_originals": 3, "original_slots_unchanged": 5,
                                           "original_ledger_unchanged": True}
        return state, saves, output

    def test_five_operations_follow_approved_plan_and_settle_after_readback(self):
        super().test_five_operations_follow_approved_plan_and_settle_after_readback()
        checkpoints = [op["simulated_reload"] for op in self.report["operations"]]
        self.assertEqual(len(CASES), len({row["archive_guid"] for row in checkpoints}))
        saves = [params["name"] for path, params in self.city.write_log if path == "/game/save"]
        self.assertEqual([self.traffic_slot, *(row["archive_name"] for row in checkpoints)], saves)
        self.assertEqual(self.protected_saves, self._protected_rows())
        self.report["test_scope_save_counts"] = {"baseline": 1, "archives": len(CASES)}

    def test_each_operation_can_be_undone_written_again_and_compared_after_reload(self):
        for case_id, kind, node, _ in CASES:
            with self.subTest(case=case_id):
                original = deepcopy(self.city.native_rows[node])
                first = len(self.city.posts)
                self.assertEqual(1, self._run_case(case_id)["sent"])
                self.assertEqual("ok", self._step(case_id)["state"])
                written = deepcopy(self.city.native_rows[node])
                self.assertNotEqual(original, written)

                with self._traffic_lock() as token:
                    undone = pe.traffic_action(self.order_path, token, case_id, "undo", transport=self.city)
                self.assertEqual((True, "UNDONE", "pending"), (undone["ok"], undone["code"], undone["step_state"]), undone)
                self.assertEqual(original, self.city.native_rows[node])

                self.assertEqual(1, self._run_case(case_id)["sent"])
                self.assertEqual("ok", self._step(case_id)["state"])
                self.assertEqual(written, self.city.native_rows[node])
                route = f"/build/preview/traffic/{kind}", f"/build/traffic/{kind}"
                self.assertEqual([*route, f"/build/traffic/{kind}/undo", *route],
                                 [path for path, _ in self.city.posts[first:]])

                saved, reloaded = self._reload_packets(case_id, kind, node)
                compared = traffic_reload.verify(self.order(), case_id, saved, reloaded)
                self.assertEqual(("VERIFIED", "MATCH", "MATCH"),
                                 (compared["status"], compared["persisted"], compared["effective"]), compared)

    def test_legacy_write_profile_does_not_authorize_the_same_root_order(self):
        before = deepcopy(self.city.write_log)
        old_fields = self.city.get("/next/traffic/lanes", {"node": CASES[0][2]})
        for key in ("trafficIsolationMode", "trafficSaveCheckpoint", "trafficSaveCheckpoints"):
            self.city.session.pop(key)
        self.city.session["trafficIsolatedStorage"] = True
        for key in ("isolationMode", "saveCheckpoint", "saveCheckpoints"):
            old_fields.pop(key, None)
        old_fields["isolatedStorage"] = True
        original_get = self.city.get

        def old_observation(path, query):
            if path == "/next/traffic/lanes" and query.get("node") == CASES[0][2]:
                return old_fields
            return original_get(path, query)

        with patch.object(self.city, "get", side_effect=old_observation):
            refused = self._run_case(CONNECTION)
        self.assertEqual(0, refused["sent"], refused)
        self.assertEqual(before, self.city.write_log)
        self.assertEqual("pending", self.states()[CONNECTION])
        self.assertFalse(self.lock_path.exists())
        self.report["legacy_profile_for_new_order"] = {"code": refused["code"], "writes": 0}

    def test_shared_lock_cannot_overwrite_original_named_saves_or_five_slots(self):
        before = deepcopy(self.city.write_log)
        names = (*THREE_SAVE_NAMES.values(), *work_order_lock.BASELINE_SLOTS)
        with self._traffic_lock() as token:
            for name in names:
                with self.subTest(save=name), self.assertRaises(bridge_guard.BridgeGuardError):
                    target = "/game/save?" + urlencode({"name": name})
                    bridge_guard.guarded_request("POST", target, role="builder-ops", rollback=True,
                                                 lock_token=token, lock_path=self.lock_path, transport=self.city)
        self.assertEqual(before, self.city.write_log)
        self.assertEqual(self.protected_saves, self._protected_rows())
        self.report["guard_protected_overwrite"] = {"refused_targets": len(names), "writes": 0}

    def test_formal_recovery_and_reloaded_archive_are_zero_write(self):
        result = self._run_case(CONNECTION)
        self.assertEqual(1, result["sent"], result)
        _, _, output = self._checkpoint_packets(CONNECTION)
        self.assertTrue(self.city.write_log)
        posts_before = deepcopy(self.city.write_log)
        results = {}
        for proof in (self.city.checkpoints[0], self.city.checkpoints[2], output):
            with self.subTest(role=proof["role"]):
                self.city._select(proof)
                observed = self.city.get("/next/traffic/lanes", {"node": CASES[1][2]})
                self.assertIsNone(observed["runtimeProfile"])
                self.assertEqual(proof, observed["saveCheckpoint"])
                outcome = self._run_case(TURN)
                self.assertEqual(0, outcome["sent"], outcome)
                self.assertEqual("pending", self.states()[TURN])
                with self._traffic_lock() as token:
                    manager = self._rollback(token)
                    baseline = manager.save(traffic_order=self.order_path)
                    archive = manager.archive(traffic_order=self.order_path)
                self.assertFalse(baseline["ok"], baseline)
                self.assertFalse(archive["ok"], archive)
                self.assertEqual(posts_before, self.city.write_log)
                results[proof["role"]] = {"execution_code": outcome["code"], "baseline_code": baseline["code"],
                                          "archive_code": archive["code"], "writes": 0}
        self.assertFalse(self.lock_path.exists())
        self.assertEqual(self.protected_saves, self._protected_rows())
        self.report["protected_contexts"] = results


def main():
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(test_class)
                               for test_class in (OfflineTrafficChain, SameRootOfflineTrafficChain))
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(suite)
    print(json.dumps({"schema_version": 1, "kind": "traffic_offline_chain",
                      "transport": "fixture_only", "native_execution_verified": False,
                      "real_save_reload_verified": False, "live_operations": 0,
                      "status": "PASS" if result.wasSuccessful() else "FAIL",
                      "tests_run": result.testsRun, **OfflineTrafficChain.report,
                      "same_root_three_saves_v1": SameRootOfflineTrafficChain.report}, indent=2))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
