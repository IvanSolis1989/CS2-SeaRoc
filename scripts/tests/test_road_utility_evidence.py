import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

from test_local_traffic_observe import IDENTITY, FakeScene, entity

import bridge_guard
import local_traffic_observe
import road_utility_evidence
from capture_snapshot import Collector


PATH = bridge_guard.ROAD_UTILITY_EVIDENCE
SESSION_GUID = "11111111-1111-1111-1111-111111111111"
INSTIGATOR_GUID = "22222222-2222-2222-2222-222222222222"


def _connected_network(name):
    electricity = name == "electricity"
    first = 101 if electricity else 201
    nodes = [entity(first + i) for i in range(3)]
    edges = [
        {"entity": entity(first + 10 + i), "startFlowNode": nodes[i], "endFlowNode": nodes[i + 1],
         "capacity": 20, "flow": 10, "flags": 3 if electricity else 0, "nativeDirection": "Both",
         "systemSink": False, "disconnected": False, "adverse": False}
        for i in range(2)
    ]
    starts = (edges[:1], edges, edges[1:])
    return {
        "status": "CONNECTED", "reason": None, "roadDirection": "Both",
        "source": ("ElectricityNodeConnection/ConnectedFlowEdge/ElectricityFlowEdge" if electricity
                   else "WaterPipeNodeConnection/ConnectedFlowEdge/WaterPipeEdge"),
        **{key: {"flowNode": node, "incidentCount": len(incident), "complete": True,
                 "reason": None, "incidentEdges": incident}
           for key, node, incident in zip(("start", "middle", "end"), nodes, starts)},
        **{key: {"status": "CONNECTED", "reason": None, "roadDirection": "Both", "edge": edge}
           for key, edge in zip(("startHalf", "endHalf"), edges)},
    }


def native_readback(observation, *, connected=False):
    """Synthetic payload in the locked candidate schema, bound to the provided observable road."""
    scene, road = observation["scene_before"], observation["observed_road"]
    impact_bridge = observation["bridge_version"] in road_utility_evidence.PREVIEW_IMPACT_BRIDGE_VERSIONS
    attachments = {}
    for kind, reason in (("roadPhysicalTaps", "PHYSICAL_TAP_BUFFER_ABSENT"), ("roadBuildings", "ROAD_BUILDING_BUFFER_ABSENT")):
        attachments[kind] = ({"complete": True, "reason": None, "count": 0, "items": []} if impact_bridge
                             else {"complete": False, "reason": reason, "count": None, "items": None})
    return {
        "schemaVersion": 1, "bridgeVersion": observation["bridge_version"],
        "gameVersion": observation["game_version"], "frameIndex": scene["frame"], **scene["identity"],
        "scope": "CURRENT_ROAD_ONLY", "sameFrame": True, "simulationPaused": True,
        "road": {"entity": road["road"], "prefab": road["prefab"], "prefabEntity": entity(42),
                 "nativeCurveLengthM": 100.0,
                 **{end: {"entity": road[end + "_node"], "position": road[end]} for end in ("start", "end")}},
        "networks": {name: _connected_network(name) if connected else
                     {"status": "UNOBSERVABLE", "reason": "MIDDLE_FLOW_NODE_MISSING"}
                     for name in road_utility_evidence.NETWORKS},
        "attachments": {
            "startPhysicalEdges": {"complete": False, "reason": "PHYSICAL_EDGE_BUFFER_MISSING", "count": None, "items": None},
            "endPhysicalEdges": {"complete": False, "reason": "PHYSICAL_EDGE_BUFFER_MISSING", "count": None, "items": None},
            **attachments,
        },
        "solverFreshness": {"status": "UNOBSERVABLE", "reason": "PER_EDGE_SOLVE_FRAME_NOT_AVAILABLE"},
        "preservation": {"status": "UNOBSERVABLE", "reason": "FUTURE_FLOW_GRAPH_NOT_OBSERVED"},
    }


def _site(*, after=False, post_entity=None):
    scene = FakeScene(after=after)
    scene.state["session"].update(sessionGuid=SESSION_GUID, instigatorGuid=INSTIGATOR_GUID)
    scene.facts["bridgeVersion"] = road_utility_evidence.BRIDGE_VERSION
    old = scene.roads[0]
    if after:
        scene.target.update(start=old["end"], end=old["start"])
    if post_entity is not None:
        old["road"] = post_entity
        for node in scene.nodes:
            for arm in node["approaches"]:
                if arm["road"] == entity(20):
                    arm["road"] = post_entity
    return scene


class RoadUtilityRouteTests(unittest.TestCase):
    def test_sealed_route_allows_only_snapshot_get_of_one_entity(self):
        url = PATH + "?version=2&index=2147483647"
        recorded = []

        def transport(**request):
            recorded.append(request)
            return {"status": 200, "body": b"{}"}

        outcome = bridge_guard.guarded_request("GET", url, role="snapshot-analyst", transport=transport)
        self.assertEqual(outcome["authorization"]["route"], PATH)
        self.assertEqual(recorded[0]["method"], "GET")
        self.assertTrue(recorded[0]["url"].endswith(url))
        for role in ("builder-ops", "carto-visual-inspector", "main"):
            with self.subTest(role=role), mock.patch.object(bridge_guard, "validate_work_order_lock") as validate:
                with self.assertRaises(bridge_guard.BridgeAuthError):
                    bridge_guard.guarded_request("GET", url, role=role, lock_token="active", transport=transport)
                validate.assert_not_called()
        with self.assertRaises(bridge_guard.BridgeMethodError):
            bridge_guard.guarded_request("POST", url, role="snapshot-analyst", transport=transport)
        self.assertEqual(len(recorded), 1)

    def test_rejects_missing_duplicate_encoded_and_out_of_range_parameters(self):
        for query in ("", "index=1", "index=1&version=0", "index=-1&version=1", "index=+1&version=1",
                      "index=1&version=2147483648", "index=1&version=1&extra=1", "index=1&index=2",
                      "index=%31&version=1", "index=1&ver%73ion=1", "index=1&version=1&", "index=1=2&version=1"):
            with self.subTest(query=query), self.assertRaises(bridge_guard.BridgeRequestError):
                bridge_guard.authorize_request("GET", PATH + "?" + query, role="snapshot-analyst")


class RoadUtilityObservationTests(unittest.TestCase):
    def _cli(self, site, raw, *args):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "site.json"
            source.write_text(json.dumps({"identity": IDENTITY, "target": site.target, "protected": site.protected}),
                              encoding="utf-8")
            received = []

            def fetch(path, params):
                def transport(**request):
                    url = urlsplit(request["url"])
                    received.append((url.path, url.query))
                    body = raw if url.path == PATH else site.read(url.path, **params)
                    return {"status": 200, "body": json.dumps(body)}

                query = "?" + urlencode(params) if params else ""
                response = bridge_guard.guarded_request("GET", path + query, role="snapshot-analyst", transport=transport)
                return json.loads(response["body"])

            with mock.patch.object(local_traffic_observe, "Collector", return_value=Collector(fetch)), \
                    mock.patch.object(local_traffic_observe, "dump_json") as dump:
                status = local_traffic_observe.main(["--input", str(source), *args])
            return status, dump.call_args.args[0], received

    def test_default_cli_never_reads_utility_endpoint(self):
        status, report, routes = self._cli(_site(), None)
        self.assertEqual(status, 0, report)
        self.assertNotIn("road_utility_observation", report)
        self.assertTrue(all(path != PATH for path, _ in routes))

    def test_cli_reads_native_unknowns_in_one_paused_bracket_without_promoting_proof(self):
        raw = native_readback(_site().observe())
        status, report, routes = self._cli(_site(), raw, "--road-utilities")
        self.assertEqual(status, 0, report)
        self.assertEqual(report["road_utility_observation"], raw)
        self.assertEqual([path for path, _ in routes][-2:], [PATH, "/state"])
        self.assertEqual(road_utility_evidence.validate_readback(raw, report), None)
        self.assertTrue(all(item["status"] == "UNOBSERVABLE_MANUAL_CHECK" for item in report["continuity"].values()))
        self.assertEqual(report["target"]["start"], raw["road"]["start"]["position"])

    def test_cli_accepts_candidate_schema_only_when_native_and_site_versions_match(self):
        earlier = road_utility_evidence.BRIDGE_VERSION
        candidate = road_utility_evidence.PREVIEW_IMPACT_BRIDGE_VERSION
        joint = road_utility_evidence.HUB_JOINT_BRIDGE_VERSION
        diagnostics = road_utility_evidence.HUB_JOINT_DIAGNOSTICS_BRIDGE_VERSION
        scoped = road_utility_evidence.SCOPED_DEFINITIONS_BRIDGE_VERSIONS[-1]
        unsupported = "0.9.0-searoc.11"
        cases = ((candidate, candidate, 0), (candidate, earlier, 1),
                 (earlier, candidate, 1), (joint, joint, 0), (joint, candidate, 1), (candidate, joint, 1),
                 (diagnostics, diagnostics, 0), (joint, diagnostics, 1), (diagnostics, joint, 1),
                 (scoped, scoped, 0), (scoped, diagnostics, 1), (diagnostics, scoped, 1),
                 (unsupported, unsupported, 1), (candidate, [], 1))
        for site_version, raw_version, expected in cases:
            with self.subTest(site_version=site_version, raw_version=raw_version):
                site = _site()
                site.facts["bridgeVersion"] = site_version
                raw = native_readback(_site().observe())
                raw["bridgeVersion"] = raw_version
                status, report, _ = self._cli(site, raw, "--road-utilities")
                self.assertEqual(status, expected, report)
                self.assertEqual(report["road_utility_observation"], raw)
                if expected:
                    self.assertIn("ROAD_UTILITY_READBACK_UNVERIFIED", report["issues"])
                else:
                    self.assertEqual(report["status"], "OBSERVED")
                    self.assertEqual(report["issues"], [])

    def test_after_cli_requests_only_the_actual_new_road_and_preserves_old_target(self):
        raw = native_readback(_site(after=True).observe(after=True), connected=True)
        site = _site(after=True)
        status, report, observed = self._cli(site, raw, "--road-utilities", "--after")
        self.assertEqual(status, 0, report)
        self.assertEqual(report["target"], site.target)
        self.assertEqual(report["observed_road"]["road"], entity(20))
        self.assertEqual([parse_qs(query) for route, query in observed if route == PATH],
                         [{"index": ["20"], "version": ["1"]}])
        self.assertTrue(all(item["preserved"] is None for item in report["continuity"].values()))

    def test_after_cli_accepts_in_place_replacement_or_reuse_of_index_with_new_version(self):
        for version in (1, 2):
            with self.subTest(version=version):
                actual = {"index": 19, "version": version}
                site = _site(after=True, post_entity=actual)
                raw = native_readback(site.observe(after=True))
                status, report, received = self._cli(_site(after=True, post_entity=actual), raw, "--road-utilities", "--after")
                self.assertEqual(status, 0, report["issues"])
                self.assertEqual(report["target"]["road"], entity(19))
                self.assertEqual(report["observed_road"]["road"], actual)
                expected_prior = {"road": actual, "prefab": site.target["prefab"]} if version == 1 else None
                self.assertEqual(report["old_entity"], expected_prior)
                self.assertEqual([parse_qs(query) for route, query in received if route == PATH],
                                 [{"index": ["19"], "version": [str(version)]}])

    def test_after_cli_does_not_collect_when_two_new_roads_match(self):
        site = _site(after=True, post_entity=entity(19))
        site.roads.append({**site.roads[0], "road": entity(20)})
        site.controls.append(site.controls[0])
        status, report, received = self._cli(site, None, "--road-utilities", "--after")
        self.assertEqual(status, 1)
        self.assertIn("ROAD_OR_JUNCTION_COVERAGE_UNVERIFIED", report["issues"])
        self.assertTrue(all(path != PATH for path, _ in received))

    def test_after_rejects_inconsistent_old_entity_prefab_version_order_or_shape(self):
        original = _site(after=True, post_entity=entity(19)).observe(after=True)
        prior = original["old_entity"]
        for change in (None, {"road": entity(19), "prefab": original["target"]["from_prefab"]},
                       {**prior, "road": {"index": 19, "version": 2}}, {**prior, "road": entity(20)}):
            with self.subTest(old_entity=change), self.assertRaises(ValueError):
                road_utility_evidence.validate_target_binding({**original, "old_entity": change})
        actual = original["observed_road"]
        for change in (
            {"prefab": original["target"]["from_prefab"]},
            {"start": actual["end"], "end": actual["start"]},
            {"native_path": actual["native_path"][::-1]},
            {"controls": actual["controls"][:3]},
        ):
            with self.subTest(actual=change), self.assertRaises(ValueError):
                road_utility_evidence.validate_target_binding({**original, "observed_road": {**actual, **change}})
        rebuilt = _site(after=True).observe(after=True)
        with self.assertRaises(ValueError):
            road_utility_evidence.validate_target_binding({**rebuilt, "old_entity": prior})

    def test_missing_3d_original_endpoint_prevents_after_read(self):
        site = _site(after=True)
        del site.target["end"]
        status, report, observed = self._cli(site, None, "--road-utilities", "--after")
        self.assertEqual(status, 1, report)
        self.assertIn("ROAD_UTILITY_READ_FAILED", report["issues"])
        self.assertTrue(all(path != PATH for path, _ in observed))

    def test_existing_stop_line_prevents_native_read(self):
        site = _site()
        site.vehicles["deadlocks"]["count"] = 1
        status, report, routes = self._cli(site, None, "--road-utilities")
        self.assertEqual(status, 1)
        self.assertEqual(report["status"], "STOP_LINE")
        self.assertTrue(all(path != PATH for path, _ in routes))

    def test_native_frame_or_outer_frame_mismatch_remains_unverified(self):
        raw = native_readback(_site().observe())
        changed = {**raw, "frameIndex": 999}
        status, report, _ = self._cli(_site(), changed, "--road-utilities")
        self.assertEqual(status, 1)
        self.assertIn("ROAD_UTILITY_READBACK_UNVERIFIED", report["issues"])
        self.assertEqual(report["road_utility_observation"], changed)
        site = _site()
        site.frames[-1] += 1
        status, report, _ = self._cli(site, raw, "--road-utilities")
        self.assertEqual(status, 1)
        self.assertIn("FRAME_OR_SESSION_CHANGED", report["issues"])

    def test_validator_rejects_identity_position_and_unsupported_proof_edits(self):
        report = _site().observe()
        raw = native_readback(report, connected=True)
        road_utility_evidence.validate_readback(raw, report)
        edits = (
            (("schemaVersion",), True), (("scope",), "CITY"),
            (("bridgeVersion",), "0.9.0-searoc.8"), (("gameVersion",), "different"),
            (("simulationPaused",), False), (("sameFrame",), 1), (("sessionGuid",), INSTIGATOR_GUID),
            (("loadGeneration",), 999), (("loadedFrameIndex",), True),
            (("instigatorGuid",), None), (("editsSinceCheckpoint",), 1),
            (("road", "entity", "version"), 2), (("road", "prefab"), "other"),
            (("road", "prefabEntity"), None), (("road", "nativeCurveLengthM"), float("nan")),
            (("road", "nativeCurveLengthM"), 99.4), (("road", "start", "entity", "index"), 111),
            (("road", "end", "position", "y"), 100),
            (("networks", "electricity", "status"), "ALLOW"), (("preservation", "status"), "CONNECTED"),
        )
        for keys, value in edits:
            # Keep each edited diagnostic independent of the valid baseline.
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                edited = copy.deepcopy(raw)
                record = edited
                for k in keys[:-1]:
                    record = record[k]
                record[keys[-1]] = value
                road_utility_evidence.validate_readback(edited, report)


if __name__ == "__main__":
    unittest.main()
