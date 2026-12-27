"""Exercise the builder entry point with the real guard and a synthetic bridge transport."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import local_traffic_run as local  # noqa: E402
import test_definition_evidence as definition_fixture  # noqa: E402
import test_local_traffic_admission as evidence_fixture  # noqa: E402
import test_local_traffic_observe as scene_fixture  # noqa: E402
import test_rollback_slots as saves_fixture  # noqa: E402
from test_road_utility_evidence import INSTIGATOR_GUID, native_readback  # noqa: E402


class LocalGame(saves_fixture.FakeGame):
    def __init__(self, fixture):
        super().__init__()
        self.fixture = fixture
        self.scope = fixture.evidence
        self.target = self.scope["target"]
        self.generation = self.scope["session"]["load_generation"]
        self.world["frame"] = self.scope["session"]["frame"]
        self.city = self.scope["session"]["session_guid"]
        self.city_name = fixture.order["city_name"]
        self.scene = self.site(after=False)
        self.preview_body = evidence_fixture.preview_body()
        self.preview_status = 200
        self.read_status = {}
        self.capture_send = None
        self.after_preview = lambda: None
        self.after_replace = lambda: None
        self.drop_reply = False
        self.left_hand_traffic = False
        self.gets = []
        self.definition_count = None
        self.definition_set_digest = "a" * 64
        self.definition_capabilities = definition_fixture.stable_handshake()
        self.definition_capabilities["capabilities"].append("scopedRoadDefinitions")
        self.edit_definition_status = lambda status: None
        self.edit_definition_preview = lambda response: None
        self.edit_definition_apply = lambda response: None

    def get(self, path):
        response = super().get(path)
        if path == "/state" and self.definition_count is not None and isinstance(response.get("simulation"), dict):
            response["simulation"]["effectiveSpeed"] = response["simulation"]["selectedSpeed"]
        return response

    def definition_status(self):
        proof = definition_fixture.tool_status(local.definitions.scene_stamp(self.get("/state")),
                                               count=self.definition_count, isolated=True,
                                               sha=local.pe._sha256([self.definition_set_digest, self.edits]),
                                               set_sha=self.definition_set_digest)
        self.edit_definition_status(proof)
        return proof

    def definition_scope(self):
        native = self.definition_status()["definitionBaseline"]["scene"]
        return definition_fixture.preserved({**native, "isolation": local.definitions.STABLE_ISOLATION})

    @staticmethod
    def translate(point):
        return {"x": -500 - point["z"], "y": point["y"], "z": point["x"]}

    def site(self, *, after):
        scene = scene_fixture.FakeScene(after=after)
        if not after:
            scene.roads[0]["road"] = self.target["road"]
        for road in scene.roads:
            for key in ("start", "end"):
                road[key] = self.translate(road[key])
        scene.nodes = [scene_fixture.junction(node["node"]["index"], {node["node"]["index"]: self.translate(node["position"])},
                                               scene.roads, after=after) for node in scene.nodes]
        scene.controls = [[coordinate for point in (self.translate(dict(zip(("x", "y", "z"), line[0:3]))),
                                                     self.translate(dict(zip(("x", "y", "z"), line[3:6]))))
                           for coordinate in point.values()] for line in scene.controls]
        scene.facts.update(frameIndex=self.world["frame"], cityName=self.city_name, bridgeVersion=self.scope["bridge_version"],
                           gameVersion=self.scope["game_version"])
        return scene

    def write_file(self, name, **extra):
        row = super().write_file(name, **extra)
        row["lastModified"] = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        return row

    def __call__(self, *, method, url, **kwargs):
        parts = urlsplit(url)
        route = parts.path
        if route in ("/state", "/game/saves", "/game/save", "/sim/control", "/city/overview"):
            return super().__call__(method=method, url=url, **kwargs)
        query = dict(parse_qsl(parts.query))
        status = 200
        if method == "GET":
            self.gets.append((route, query))
            if route in self.read_status:
                status, value = self.read_status[route], {}
            elif route == "/ping":
                value = self.definition_capabilities
            elif route == "/build/tools/status":
                value = self.definition_status() if query.get("sample") == "cleanup" else {"tools": [{"stage": "Idle"}]}
            elif route == "/city/facts" and query["sections"] == "settings":
                value = {**self.scene.facts, "sections": {"settings": {"ok": True, "data": {"leftHandTraffic": self.left_hand_traffic}}}}
            else:
                for key in ("x", "z", "radius", "limit"):
                    if key in query:
                        query[key] = float(query[key])
                value = self.scene.read(route, **query)
        else:
            self.posts.append((route, query))
            if route == local.PREVIEW_ROUTE:
                value = copy.deepcopy(self.preview_body)
                if self.definition_count is not None:
                    value["definitionScope"] = self.definition_scope()
                    value["unchanged"]["residue"] = {"definitions": self.definition_count, "temp": 0, "errorMarkers": 0}
                    self.edit_definition_preview(value)
                self.after_preview()
                status = self.preview_status
            elif route == local.ROUTE:
                self.capture_send = local._load(self.fixture.wo)
                scope = self.definition_scope() if self.definition_count is not None else None
                self.scene = self.site(after=True)
                self.edits += 1
                self.after_replace()
                if self.drop_reply:
                    raise local.bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "假桥写成后回复丢失")
                value = {"replaced": 1, "prefab": self.target["prefab"], "inverted": self.target["invert"],
                         "roads": [{"road": self.scene.roads[0]["road"]}]}
                if scope is not None:
                    value.update(applied=True, resultVerified=True, nativeDefaultContinuity=True, definitionScope=scope)
                    self.edit_definition_apply(value)
            else:
                raise AssertionError(f"unexpected POST: {route}")
        return {"status": status, "body": json.dumps(value)}


class RunFixture(unittest.TestCase):
    def setUp(self):
        self.fixture = evidence_fixture.LocalTrafficAdmissionTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        evidence = self.fixture.evidence
        evidence.update(game_version=f"{local.ASSET_GAME_RELEASE} (1452.d68f) [6384.36357]", bridge_version=local.ASSET_BRIDGE_VERSION)
        self.game = LocalGame(self.fixture)
        evidence["edits_since_checkpoint"] = self.game.edits
        evidence["preview"]["edits_since_checkpoint"] = self.game.edits
        for item in evidence["continuity"].values():
            item["scope"]["edits_since_checkpoint"] = self.game.edits
        observed = self.game.scene
        evidence["junctions"] = [{"node": row["node"], "traffic_lights": row["trafficLights"], "complete": True,
                                  "approaches": [{"road": arm["road"], "crosswalk": arm["crosswalk"]} for arm in row["approaches"]]}
                                 for row in observed.nodes]
        evidence["protected"]["objects"] = copy.deepcopy(observed.protected)
        self.root = root = self.fixture.root
        self.lock_path = root / "work-order.lock"
        self.receipt_file, self.tia_file, self.evidence_file = (root / name for name in ("admission.json", "tia.json", "site.json"))
        self.inputs = (self.fixture.wo, self.receipt_file, self.tia_file, self.evidence_file)
        self.write_scope()
        self.profile_path = root / "save-profile.json"
        self.mode("unlimited")
        source = root / "demo" / "snapshot"
        source.mkdir(parents=True)
        evidence_fixture.write(source / "raw_fixture.json", {**evidence["identity"],
                                                             "state": {"cityName": self.game.city_name, "session": {"sessionGuid": self.game.city}}})
        for module, name, value in ((local.rollback_slots, "time", saves_fixture.Clock()),
                                    (local.bridge_guard, "DEFAULT_LOCK_PATH", self.lock_path)):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def mode(self, name):
        order = self.fixture.order
        evidence_fixture.write(self.profile_path, {"profiles": {order["save_id"]: {"save_id": order["save_id"],
                                                                                   "synthetic": order["synthetic"], "economy_mode": name}}})

    def write_scope(self):
        evidence_fixture.write(self.tia_file, self.fixture.tia)
        evidence_fixture.write(self.evidence_file, self.fixture.evidence)
        evidence_fixture.write(self.receipt_file, local.admission.admit(self.fixture.order, self.fixture.tia, self.fixture.evidence))

    def use_native_utility(self, *, bridge_version=local.admission.NATIVE_UTILITY_BRIDGE_VERSION):
        evidence = self.fixture.evidence
        evidence["bridge_version"] = bridge_version
        self.game.scene.facts["bridgeVersion"] = evidence["bridge_version"]
        self.game.instigator = INSTIGATOR_GUID

        def read(path, **params):
            response = self.game(method="GET", url=f"http://synthetic.test{path}?{urlencode(params)}")
            return json.loads(response["body"])

        observation = local.observe.observe(read, evidence["target"], identity=evidence["identity"],
                                            protected=evidence["protected"]["objects"])
        observation["road_utility_observation"] = native_readback(observation, connected=True)
        evidence["observation"] = observation
        evidence["preview"]["body"] = evidence_fixture.native_preview_body(observation)
        self.game.preview_body = copy.deepcopy(evidence["preview"]["body"])
        self.write_scope()
        return observation

    def use_scoped_definitions(self):
        self.game.definition_count = 2088
        self.use_native_utility(bridge_version=local.definitions.BRIDGE_VERSION)

    def execute(self, **kwargs):
        output = local.run(*self.inputs, transport=self.game, **kwargs)
        self.assertFalse(self.lock_path.exists())
        return output

    @property
    def sent_routes(self):
        return [route for route, _ in self.game.posts]

    @property
    def saved_step(self):
        step, = local._load(self.fixture.wo)["steps"]
        return step


class RunTests(RunFixture):
    def test_scoped_definitions_keep_exact_preview_and_bind_only_formal_post(self):
        self.use_scoped_definitions()
        output = self.execute()
        self.assertEqual(output["code"], "UTILITY_POSTCHECK_REQUIRED", output)
        self.assertEqual(self.sent_routes, ["/game/save", local.PREVIEW_ROUTE, local.ROUTE])
        native = self.saved_step["result"]["local_traffic"]
        baseline = native["preview"]["definition_baseline"]
        original_query = {key: str(value).lower() if isinstance(value, bool) else value for key, value in native["params"].items()}
        self.assertEqual(self.game.posts[1][1], original_query)
        self.assertEqual(self.game.posts[2][1], {**original_query, "approvedDefinitionBaseline": baseline["sha256"]})
        self.assertEqual(baseline["count"], 2088)
        self.assertTrue(local.definitions.same_baseline(baseline, native["after"]["definition_baseline"], edit_delta=1))
        self.assertEqual(self.execute()["code"], "LOCAL_ORDER_ALREADY_USED")
        self.assertTrue(self.execute(verify_only=True)["utility_postcheck_required"])
        self.assertEqual(self.sent_routes.count(local.ROUTE), 1)

    def test_scoped_definitions_refuse_unknown_or_active_native_state_before_preview(self):
        self.use_scoped_definitions()
        handshake = copy.deepcopy(self.game.definition_capabilities)
        self.game.definition_capabilities["capabilities"].remove(local.definitions.STABLE_CAPABILITY)
        refused = self.execute()
        self.assertEqual(refused["code"], "LOCAL_ROAD_DEFINITION_CAPABILITY_UNVERIFIED", refused)
        self.game.definition_capabilities = handshake
        self.game.edit_definition_status = lambda status: status["residue"].update(temp=1)
        refused = self.execute()
        self.assertEqual(refused["code"], "LOCAL_DEFINITION_BASELINE_UNVERIFIED", refused)
        self.assertEqual(self.sent_routes, ["/game/save"])
        self.assertEqual(self.saved_step["attempts"], 0)

    def test_same_dot15_version_without_road_capability_cannot_save_or_preview(self):
        self.use_scoped_definitions()
        self.game.definition_capabilities["capabilities"].remove("scopedRoadDefinitions")
        result = self.execute()
        self.assertEqual(result["code"], "LOCAL_ROAD_DEFINITION_CAPABILITY_UNVERIFIED", result)
        result = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        self.assertEqual(result["code"], "LOCAL_ROAD_DEFINITION_CAPABILITY_UNVERIFIED", result)
        self.assertEqual(self.sent_routes, [])
        self.assertEqual(self.saved_step["attempts"], 0)
        self.assertFalse(self.lock_path.exists())

    def test_dot13_keeps_legacy_road_parameters_without_road_capability(self):
        self.use_native_utility(bridge_version="0.9.0-searoc.13")
        self.game.definition_capabilities["capabilities"] = []
        result = self.execute()
        self.assertEqual(result["code"], "UTILITY_POSTCHECK_REQUIRED", result)
        self.assertEqual(self.sent_routes, ["/game/save", local.PREVIEW_ROUTE, local.ROUTE])
        self.assertEqual(self.game.posts[1][1], self.game.posts[2][1])
        self.assertNotIn("approvedDefinitionBaseline", self.game.posts[2][1])

    def test_scoped_definitions_refuse_stale_preview_and_same_count_different_set(self):
        self.use_scoped_definitions()

        def old_scope(reply):
            for phase in ("before", "after"):
                reply["definitionScope"][phase]["frameIndex"] -= 1

        self.game.edit_definition_preview = old_scope
        output = self.execute()
        self.assertEqual(output["code"], "LOCAL_DEFINITION_PREVIEW_UNVERIFIED", output)
        self.game.edit_definition_preview = lambda response: None
        self.game.after_preview = lambda: setattr(self.game, "definition_set_digest", "b" * 64)
        output = self.execute()
        self.assertEqual(output["code"], "LOCAL_DEFINITION_BASELINE_CHANGED", output)
        self.assertEqual(self.sent_routes.count(local.PREVIEW_ROUTE), 2)
        self.assertNotIn(local.ROUTE, self.sent_routes)
        self.assertEqual(self.saved_step["attempts"], 0)

    def test_scoped_definitions_dont_accept_success_when_owned_definitions_remain(self):
        self.use_scoped_definitions()
        self.game.edit_definition_apply = lambda body: body["definitionScope"].update(ownedRemaining=1)
        output = self.execute()
        self.assertEqual(output["code"], "LOCAL_DEFINITION_APPLY_UNVERIFIED", output)
        self.assertEqual(self.saved_step["state"], "unknown")
        self.assertEqual(self.execute()["code"], "LOCAL_ORDER_ALREADY_USED")
        self.assertEqual(self.execute(verify_only=True)["code"], "LOCAL_DEFINITION_APPLY_UNVERIFIED")
        self.assertEqual(self.sent_routes.count(local.ROUTE), 1)

    def test_scoped_definition_readback_requires_every_native_apply_field(self):
        self.use_scoped_definitions()
        output = self.execute()
        self.assertEqual(output["code"], "UTILITY_POSTCHECK_REQUIRED", output)
        original = local._load(self.fixture.wo)
        for field in ("applied", "resultVerified", "nativeDefaultContinuity", "definitionScope"):
            with self.subTest(field=field):
                changed = copy.deepcopy(original)
                trace = changed["steps"][0]["result"]
                del trace["response"]["body"][field]
                trace["trace_sha256"] = local.trace_digest(trace)
                evidence_fixture.write(self.fixture.wo, changed)
                output = self.execute(verify_only=True)
                self.assertEqual(output["code"], "LOCAL_DEFINITION_APPLY_UNVERIFIED", output)
        self.assertEqual(self.sent_routes.count(local.ROUTE), 1)

    def test_scoped_definitions_dont_finish_when_post_apply_live_set_differs(self):
        self.use_scoped_definitions()
        self.game.after_replace = lambda: setattr(self.game, "definition_set_digest", "b" * 64)
        output = self.execute()
        self.assertEqual(output["code"], "LOCAL_DEFINITION_APPLY_UNVERIFIED", output)
        self.assertEqual(self.saved_step["state"], "unknown")
        self.assertEqual(self.sent_routes.count(local.ROUTE), 1)

    def test_scoped_definitions_cannot_override_first_stop_line_or_missing_apply_receipt(self):
        self.use_scoped_definitions()
        self.game.after_preview = lambda: self.game.scene.vehicles["deadlocks"].update(count=1)
        self.assertEqual(self.execute()["code"], "LOCAL_STOP_LINE")
        self.assertEqual(self.saved_step["attempts"], 0)
        self.assertNotIn(local.ROUTE, self.sent_routes)

        self.game.after_preview = lambda: None
        self.game.scene.vehicles["deadlocks"]["count"] = 0
        self.game.drop_reply = True
        self.assertEqual(self.execute()["code"], "LOCAL_DEFINITION_APPLY_UNVERIFIED")
        self.assertEqual(self.saved_step["state"], "unknown")
        self.assertEqual(self.execute()["code"], "LOCAL_ORDER_ALREADY_USED")
        self.assertEqual(self.sent_routes.count(local.ROUTE), 1)

    def test_native_preview_only_has_no_baseline_or_formal_send_without_manual_proof(self):
        observation = self.use_native_utility()
        observation["road_utility_observation"] = native_readback(observation)
        self.fixture.evidence.pop("preview")
        self.fixture.evidence.pop("continuity")
        evidence_fixture.write(self.evidence_file, self.fixture.evidence)
        output = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        self.assertEqual(output["code"], "LOCAL_PREVIEW_PASS", output)
        self.assertNotIn("diagnostic", output)
        self.assertEqual(output["preview"]["body"]["roadUtilityStructure"]["continuity"], "UNKNOWN")
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE])
        self.assertEqual(self.saved_step["state"], "pending")
        self.assertEqual(self.saved_step["attempts"], 0)
        self.assertFalse(self.lock_path.exists())
        self.assertNotIn("/city/road-utility-evidence", [path for path, _ in self.game.gets])

    def test_candidate_clean_impact_passes_preview_and_same_formal_runner(self):
        self.use_native_utility(bridge_version=local.admission.PREVIEW_IMPACT_BRIDGE_VERSION)
        output = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        self.assertEqual(output["code"], "LOCAL_PREVIEW_PASS", output)
        self.assertEqual(output["preview"]["body"]["result"]["modified"], 7)
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE])
        self.assertEqual(self.saved_step["attempts"], 0)
        self.assertFalse(self.lock_path.exists())

        self.fixture.evidence["preview"] = output["preview"]
        self.write_scope()
        output = self.execute()
        self.assertEqual(output["code"], "UTILITY_POSTCHECK_REQUIRED", output)
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE, "/game/save", local.PREVIEW_ROUTE, local.ROUTE])
        self.assertEqual(self.saved_step["attempts"], 1)

    def test_candidate_preview_only_cannot_use_legacy_count_without_impact(self):
        self.use_native_utility(bridge_version=local.admission.PREVIEW_IMPACT_BRIDGE_VERSION)
        result = self.game.preview_body["result"]
        result.pop("roadReplaceImpact")
        result["modified"] = 1
        output = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        self.assertEqual(output["code"], "LOCAL_PREVIEW_INVALID", output)
        self.assertIn("roadReplaceImpact", output["reason"])
        self.assertEqual(output["diagnostic"]["native_counts"]["modified"], 1)
        self.assertIn("roadReplaceImpact_missing", output["diagnostic"]["issues"])
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE])
        self.assertEqual(self.saved_step["attempts"], 0)
        self.assertFalse(self.lock_path.exists())

    def test_candidate_fresh_formal_preview_rejects_additional_junction_impact(self):
        self.use_native_utility(bridge_version=local.admission.PREVIEW_IMPACT_BRIDGE_VERSION)
        entries = self.game.preview_body["result"]["roadReplaceImpact"]["entries"]
        entries[-1].update(classification="EXTERNAL", reason="outside_target_road", tempType="JUNCTION_CONTROL")
        output = self.execute()
        self.assertEqual(output["code"], "LOCAL_PREVIEW_INVALID", output)
        self.assertIn("EXTERNAL", output["reason"])
        diagnostic = output["diagnostic"]
        self.assertEqual(diagnostic["stage"], "preview_rejected")
        self.assertIs(diagnostic["projection_complete"], True)
        self.assertEqual(diagnostic["native_impact"]["entries"][-1], entries[-1])
        self.assertEqual(self.sent_routes, ["/game/save", local.PREVIEW_ROUTE])
        self.assertEqual(self.saved_step["state"], "pending")
        self.assertEqual(self.saved_step["attempts"], 0)

    def test_candidate_native_truncation_projection_is_bounded_and_never_admissible(self):
        self.use_native_utility(bridge_version=local.admission.PREVIEW_IMPACT_BRIDGE_VERSION)
        body = self.game.preview_body
        impact = body["result"]["roadReplaceImpact"]
        max_entries = local.admission.MAX_PREVIEW_IMPACT_ENTRIES
        row = impact["entries"][-1]
        excluded = "private-lock-token-value"
        row.update(lockToken=excluded)
        body["diagnosticSecret"] = excluded
        rows = impact["entries"][:]
        # Match how .10 reports a capped native query even when no read error was recorded.
        impact.update(complete=False, truncated=True, additionalCount=max_entries + 5,
                      entries=rows + [row] * (max_entries - len(rows)))
        output = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        self.assertEqual(output["code"], "LOCAL_PREVIEW_INVALID", output)
        diagnostic = output["diagnostic"]
        self.assertEqual(diagnostic["kind"], "local_traffic_preview_diagnostic")
        self.assertIs(diagnostic["usable_for_admission"], False)
        self.assertEqual(diagnostic["http_status"], 200)
        self.assertEqual(diagnostic["wo_id"], self.fixture.order["wo_id"])
        self.assertEqual(diagnostic["expected_frame"], self.fixture.evidence["session"]["frame"])
        self.assertEqual(diagnostic["expected_session_guid"], self.fixture.evidence["session"]["session_guid"])
        self.assertEqual(diagnostic["identity"], self.fixture.evidence["identity"])
        self.assertEqual(diagnostic["received_entries"], max_entries)
        self.assertFalse(diagnostic["diagnostic_entries_truncated"])
        self.assertIs(diagnostic["projection_complete"], True)
        reported = diagnostic["native_impact"]
        self.assertEqual(reported["coverage"], "ECS_TEMP_QUERY")
        self.assertEqual(reported["modifiedCount"], 7)
        self.assertEqual(reported["additionalCount"], max_entries + 5)
        self.assertFalse(reported["complete"])
        self.assertTrue(reported["truncated"])
        self.assertIsNone(reported["reason"])
        self.assertNotIn(excluded, json.dumps(output))
        self.assertNotIn("preview", output)
        with self.assertRaises(local.admission.Denied):
            local.admission.admit(self.fixture.order, self.fixture.tia, {**self.fixture.evidence, "preview": diagnostic})
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE])
        self.assertEqual(self.saved_step["attempts"], 0)
        self.assertFalse(self.lock_path.exists())

        # Distinguish an unexpectedly long bridge response from the native flags it actually reported.
        impact["entries"].append(row)
        impact.update(complete=True, truncated=False)
        repeated = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        projected = repeated["diagnostic"]
        self.assertEqual(repeated["code"], "LOCAL_PREVIEW_INVALID", repeated)
        self.assertTrue(projected["diagnostic_entries_truncated"])
        self.assertIs(projected["projection_complete"], False)
        self.assertEqual(projected["received_entries"], max_entries + 1)
        self.assertEqual(len(projected["native_impact"]["entries"]), max_entries)
        self.assertFalse(projected["native_impact"]["truncated"])
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE, local.PREVIEW_ROUTE])

    def test_candidate_projection_reports_malformed_and_missing_row_fields_at_original_positions(self):
        self.use_native_utility(bridge_version=local.admission.PREVIEW_IMPACT_BRIDGE_VERSION)
        entries = self.game.preview_body["result"]["roadReplaceImpact"]["entries"]
        entries[1] = None
        entries[2].pop("classification")
        entries[3].pop("reason")
        entries[4].update(tempFlags=True, countsAsModified=1)
        entries[5]["tempLane"].pop("ownerBufferMatches")
        output = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        self.assertEqual(output["code"], "LOCAL_PREVIEW_INVALID", output)
        diagnostic = output["diagnostic"]
        self.assertIs(diagnostic["projection_complete"], False)
        self.assertTrue(diagnostic["native_impact"]["complete"])
        self.assertIsNone(diagnostic["native_impact"]["entries"][1])
        self.assertEqual(diagnostic["native_impact"]["entries"][0], entries[0])
        self.assertEqual(diagnostic["received_entries"], len(entries))
        self.assertFalse(diagnostic["diagnostic_entries_truncated"])
        self.assertEqual(diagnostic["issues"], [
            "roadReplaceImpact.entries[1]_not_object",
            "roadReplaceImpact.entries[2].classification_missing",
            "roadReplaceImpact.entries[3].reason_missing",
            "roadReplaceImpact.entries[4].countsAsModified_invalid_type",
            "roadReplaceImpact.entries[4].tempFlags_invalid_type",
            "roadReplaceImpact.entries[5].tempLane.ownerBufferMatches_missing",
        ])
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE])
        self.assertEqual(self.saved_step["attempts"], 0)
        self.assertFalse(self.lock_path.exists())

    def test_candidate_projection_and_outer_reason_omit_untrusted_labels(self):
        self.use_native_utility(bridge_version=local.admission.PREVIEW_IMPACT_BRIDGE_VERSION)
        row = self.game.preview_body["result"]["roadReplaceImpact"]["entries"][1]
        untrusted = "TEST_VALUE_NOT_ALLOWED_IN_OUTPUT"
        for classification, reason in ((untrusted, "outside_target_road"), ("EXTERNAL", untrusted)):
            with self.subTest(field="classification" if classification == untrusted else "reason"):
                row.update(classification=classification, reason=reason)
                output = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
                self.assertEqual(output["code"], "LOCAL_PREVIEW_INVALID", output)
                diagnostic = output["diagnostic"]
                self.assertIs(diagnostic["projection_complete"], False)
                self.assertTrue(diagnostic["native_impact"]["complete"])
                field = "classification" if classification == untrusted else "reason"
                self.assertNotIn(field, diagnostic["native_impact"]["entries"][1])
                self.assertEqual(diagnostic["issues"], [f"roadReplaceImpact.entries[1].{field}_unknown_label"])
                self.assertIn("字段位置见诊断", output["reason"])
                self.assertNotIn(untrusted, json.dumps(output))
                self.assertFalse(self.lock_path.exists())
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE, local.PREVIEW_ROUTE])
        self.assertEqual(self.saved_step["attempts"], 0)

    def test_candidate_native_read_failure_is_retained_without_inferred_truncation(self):
        self.use_native_utility(bridge_version=local.admission.PREVIEW_IMPACT_BRIDGE_VERSION)
        impact = self.game.preview_body["result"]["roadReplaceImpact"]
        impact.update(complete=False, truncated=False, reason="native_read_unavailable", entries=[])
        output = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        self.assertEqual(output["code"], "LOCAL_PREVIEW_INVALID", output)
        diagnostic = output["diagnostic"]
        self.assertEqual(diagnostic["stage"], "preview_rejected")
        self.assertEqual(diagnostic["native_impact"]["reason"], "native_read_unavailable")
        self.assertFalse(diagnostic["native_impact"]["truncated"])
        self.assertIn("roadReplaceImpact_native_incomplete", diagnostic["issues"])
        self.assertNotIn("roadReplaceImpact_native_truncated", diagnostic["issues"])
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE])
        self.assertFalse(self.lock_path.exists())

    def test_legacy_count_rejection_retains_original_reason_and_no_invented_detail(self):
        self.use_native_utility()
        self.game.preview_body["result"]["modified"] = 7
        output = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        self.assertEqual(output["code"], "LOCAL_PREVIEW_INVALID", output)
        self.assertEqual(output["reason"], "原位换型不得预报新增对象或修改多于一个独立实体")
        diagnostic = output["diagnostic"]
        self.assertEqual(diagnostic["stage"], "preview_rejected")
        self.assertEqual(diagnostic["native_counts"]["modified"], 7)
        self.assertNotIn("native_impact", diagnostic)
        self.assertIn("roadReplaceImpact_missing", diagnostic["issues"])
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE])
        self.assertFalse(self.lock_path.exists())

    def test_preview_readback_error_keeps_its_code_and_single_raw_response(self):
        self.use_native_utility(bridge_version=local.admission.PREVIEW_IMPACT_BRIDGE_VERSION)
        self.game.after_preview = lambda: self.game.read_status.update({"/city/facts": 503})
        output = self.execute()
        self.assertEqual(output["code"], "BRIDGE_READ_FAILED", output)
        self.assertEqual(output["reason"]["status"], 503)
        diagnostic = output["diagnostic"]
        self.assertEqual(diagnostic["stage"], "post_preview_readback_failed")
        self.assertEqual(diagnostic["http_status"], 200)
        self.assertEqual(diagnostic["native_impact"]["entries"], self.game.preview_body["result"]["roadReplaceImpact"]["entries"])
        self.assertEqual(self.sent_routes, ["/game/save", local.PREVIEW_ROUTE])
        self.assertEqual(self.saved_step["attempts"], 0)

    def test_preview_http_error_only_returns_bounded_diagnostic(self):
        self.game.preview_status = 422
        self.game.preview_body = {"error": "private-lock-token-value", "lockToken": "private-lock-token-value"}
        output = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        self.assertEqual(output["code"], "LOCAL_PREVIEW_FAILED", output)
        self.assertEqual(output["diagnostic"]["stage"], "preview_http_failed")
        self.assertEqual(output["diagnostic"]["http_status"], 422)
        self.assertIn("result_missing", output["diagnostic"]["issues"])
        self.assertNotIn("private-lock-token-value", json.dumps(output))
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE])
        self.assertFalse(self.lock_path.exists())

    def test_native_exact_length_passes_control_polygon_roundoff_and_leaves_postcheck_unknown(self):
        original_site = self.game.site

        def slight_roundoff(*, after):
            scene = original_site(after=after)
            scene.controls[0][4 if after else 1] += 0.00005
            return scene

        self.game.site = slight_roundoff
        self.game.scene = self.game.site(after=False)
        self.game.edits = 2
        self.fixture.evidence["edits_since_checkpoint"] = self.game.edits
        self.fixture.evidence["preview"]["edits_since_checkpoint"] = self.game.edits
        for item in self.fixture.evidence["continuity"].values():
            item["scope"]["edits_since_checkpoint"] = self.game.edits
        observation = self.use_native_utility()
        self.assertGreater(observation["observed_road"]["length_upper_bound_m"], 100)
        output = self.execute()
        self.assertEqual(output["code"], "UTILITY_POSTCHECK_REQUIRED", output)
        self.assertEqual(self.sent_routes, ["/game/save", local.PREVIEW_ROUTE, local.ROUTE])
        self.assertEqual(self.saved_step["state"], "unknown")
        self.assertEqual(self.saved_step["attempts"], 1)
        self.assertTrue(self.execute(verify_only=True)["utility_postcheck_required"])
        self.assertEqual(self.sent_routes.count(local.ROUTE), 1)
        self.assertNotIn("/city/road-utility-evidence", [path for path, _ in self.game.gets])

    def test_stale_native_identity_and_long_engine_preview_prevent_formal_send(self):
        self.use_native_utility()
        self.game.loaded_frame += 1
        self.assertEqual(self.execute()["code"], "LOCAL_UTILITY_OBSERVATION_CHANGED")
        self.assertEqual(self.sent_routes, [])
        self.game.loaded_frame -= 1
        self.game.preview_body["roadUtilityStructure"]["target"]["nativeCurveLengthM"] = 100.0000001
        self.assertEqual(self.execute()["code"], "LOCAL_PREVIEW_UTILITY_UNVERIFIED")
        self.assertEqual(self.sent_routes, ["/game/save", local.PREVIEW_ROUTE])
        self.assertEqual(self.saved_step["state"], "pending")

    def test_fresh_preview_target_prefab_must_match_formal_receipt(self):
        self.use_native_utility()
        structure = self.game.preview_body["roadUtilityStructure"]
        structure["targetPrefab"] = structure["target"]["prefab"] = evidence_fixture.entity(702)
        self.assertEqual(self.execute()["code"], "LOCAL_PREVIEW_ASSET_CHANGED")
        self.assertEqual(self.sent_routes, ["/game/save", local.PREVIEW_ROUTE])
        self.assertEqual(self.saved_step["attempts"], 0)

    def test_real_guard_baseline_preview_send_and_readback_then_manual_utility_check(self):
        output = self.execute()
        self.assertEqual(output["code"], "UTILITY_POSTCHECK_REQUIRED", output)
        self.assertEqual(self.sent_routes, ["/game/save", local.PREVIEW_ROUTE, local.ROUTE])
        step, = self.game.capture_send["steps"]
        self.assertEqual(step["state"], "sent")
        self.assertEqual(step["attempts"], 1)
        self.assertEqual(self.saved_step["state"], "unknown")
        trace = self.saved_step["result"]
        self.assertEqual(local.trace_digest(trace), trace["trace_sha256"])
        self.assertEqual(trace["local_traffic"]["after"]["observed_road"]["lanes_forward"], 3)
        self.assertEqual(self.execute()["code"], "LOCAL_ORDER_ALREADY_USED")
        self.assertTrue(self.execute(verify_only=True)["utility_postcheck_required"])
        self.assertEqual(self.sent_routes, ["/game/save", local.PREVIEW_ROUTE, local.ROUTE])

    def test_preview_only_returns_raw_request_envelope(self):
        self.fixture.evidence.pop("preview")
        evidence_fixture.write(self.evidence_file, self.fixture.evidence)
        output = local.run(self.fixture.wo, None, self.tia_file, self.evidence_file, preview_only=True, transport=self.game)
        self.assertTrue(output["ok"], output)
        self.assertEqual(output["preview"]["body"], self.game.preview_body)
        self.assertEqual(output["preview"]["params"], local.admission.replacement_params(self.game.target))
        self.assertEqual(self.sent_routes, [local.PREVIEW_ROUTE])
        self.assertFalse(self.lock_path.exists())
        self.assertEqual(self.saved_step["state"], "pending")

    def test_collateral_or_new_stop_line_after_preview_blocks_formal_request(self):
        self.game.preview_body["result"].update(deleted=[evidence_fixture.entity(99)], deletedCount=1)
        self.assertEqual(self.execute()["code"], "LOCAL_PREVIEW_INVALID")
        self.game.preview_body = evidence_fixture.preview_body()
        self.game.after_preview = lambda: self.game.scene.facts["sections"]["water"]["data"].update(buildingsWithoutWater=1)
        self.assertEqual(self.execute()["code"], "LOCAL_STOP_LINE")
        self.assertNotIn(local.ROUTE, self.sent_routes)
        self.assertEqual(self.saved_step["state"], "pending")

    def test_lost_reply_still_reconciles_site_without_posting_again(self):
        self.game.drop_reply = True
        output = self.execute()
        self.assertEqual(output["code"], "UTILITY_POSTCHECK_REQUIRED", output)
        trace = self.saved_step["result"]["local_traffic"]
        self.assertEqual(trace["after"]["response_status"], "NO_ACKNOWLEDGEMENT_SITE_CONFIRMED")
        self.assertEqual(self.sent_routes.count(local.ROUTE), 1)
        self.assertTrue(self.execute(verify_only=True)["ok"])
        self.assertEqual(self.sent_routes.count(local.ROUTE), 1)

    def test_stop_line_after_send_and_wrong_mode(self):
        self.mode("finite")
        self.assertEqual(self.execute()["code"], "LOCAL_MODE_DENIED")
        self.assertEqual(self.sent_routes, [])
        self.mode("unlimited")
        self.game.after_replace = lambda: self.game.scene.vehicles["deadlocks"].update(count=1)
        output = self.execute()
        self.assertEqual(output["code"], "LOCAL_STOP_LINE", output)
        self.assertIs(output["paused"], True)
        self.assertEqual(self.saved_step["state"], "unknown")
        self.assertNotIn("/sim/run", self.sent_routes)

    def test_target_lanes_cannot_reduce_opposing_direction(self):
        for junction in self.game.scene.nodes:
            arm = next(arm for arm in junction["approaches"] if arm["road"] == self.game.target["road"])
            arm["lanesOut" if arm["end"] == "start" else "lanesIn"] = 3
        self.assertEqual(self.execute()["code"], "LOCAL_LANE_DIRECTION_CHANGED")
        self.assertNotIn(local.ROUTE, self.sent_routes)
        self.assertEqual(self.saved_step["state"], "pending")

    def test_same_frame_load_generation_drift_blocks_send(self):
        def change_load():
            self.game.generation += 1

        self.game.after_preview = change_load
        self.assertEqual(self.execute()["code"], "LOCAL_SESSION_CHANGED")
        self.assertEqual(self.sent_routes, ["/game/save", local.PREVIEW_ROUTE])

    def test_failed_baseline_never_previews_or_replaces(self):
        self.game.save_error = True
        self.assertEqual(self.execute()["code"], "LOCAL_BASELINE_FAILED")
        self.assertEqual(self.sent_routes, ["/game/save"])

    def test_reported_hundred_metres_does_not_admit_a_longer_curve(self):
        self.game.scene.controls[0][2] += 1
        self.assertEqual(self.execute()["code"], "LOCAL_LENGTH_UNVERIFIED")
        self.assertEqual(self.sent_routes, [])

    def test_known_prefab_does_not_require_existing_city_samples_but_must_be_right_hand_traffic(self):
        self.game.left_hand_traffic = True
        self.assertEqual(self.execute()["code"], "LOCAL_ASSET_LANES_UNKNOWN")
        self.game.left_hand_traffic = False
        self.assertEqual(self.execute()["code"], "UTILITY_POSTCHECK_REQUIRED")
        self.assertFalse(any(params.get("sections") == "roadTypes" for _, params in self.game.gets))

    def test_acknowledgement_cannot_override_extra_edits(self):
        def extra_edit():
            self.game.edits += 1

        self.game.after_replace = extra_edit
        self.assertEqual(self.execute()["code"], "LOCAL_RESPONSE_UNCONFIRMED")
        self.assertEqual(self.saved_step["state"], "unknown")
        self.assertEqual(self.sent_routes.count(local.ROUTE), 1)


if __name__ == "__main__":
    unittest.main()
