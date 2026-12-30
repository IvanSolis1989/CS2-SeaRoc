"""Offline Traffic observation and execution authorization."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from scripts import bridge_guard, next_feed, play_session, sync_agents
from scripts.work_order_lock import WorkOrderLock


SCENE = "a" * 32 + ".7"
NODE = "17:2"
CONTROLS = ("lanes", "signals")


class TrafficGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock_path = Path(tmp.name) / "work-order.lock"

    def lock(self, *, revision=4, synthetic=False):
        return WorkOrderLock(owner="builder-ops", save_id="city", run_id="run", wo_id="order",
                             synthetic=synthetic, revision=revision, lock_path=self.lock_path)

    def authorize(self, method, path, token=None, *, role="builder-ops", **kwargs):
        return bridge_guard.authorize_request(method, path, role=role, lock_token=token,
                                              lock_path=self.lock_path, environ={}, **kwargs)

    def denied(self, code, method, path, token=None, **kwargs):
        with self.assertRaises(bridge_guard.BridgeGuardError) as caught:
            self.authorize(method, path, token, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_observation_is_snapshot_or_formal_locked_builder_only(self):
        with self.lock() as lock:
            for control in CONTROLS:
                with self.subTest(control=control):
                    route = f"/next/traffic/{control}"
                    target = f"{route}?node=17%3A2"
                    self.assertEqual(self.authorize("GET", target, role="snapshot-analyst")["route"], route)
                    self.assertTrue(self.authorize("GET", target, lock.token)["allowed"])
                    self.denied("BRIDGE_ROLE_DENIED", "GET", target)
                    self.denied("BRIDGE_LOCK_TOKEN_MISMATCH", "GET", target, "other")
                    self.denied("BRIDGE_ROLE_DENIED", "GET", target, lock.token, role="carto-visual-inspector")
                    self.denied("BRIDGE_ROLE_DENIED", "GET", target, lock.token, role="traffic-control-agent")
                    self.denied("BRIDGE_PATH_DENIED", "POST", target, lock.token)
            self.denied("BRIDGE_ROLE_DENIED", "GET", "/next/entities?ids=17%3A2", lock.token)
        with self.lock(synthetic=True) as lock:
            self.denied("BRIDGE_LOCK_SYNTHETIC", "GET", "/next/traffic/signals", lock.token)

    def test_preview_keeps_existing_role_and_lock_without_new_gate(self):
        with self.lock() as lock:
            for control in CONTROLS:
                route = f"/build/preview/traffic/{control}"
                self.assertTrue(self.authorize("POST", route, lock.token)["allowed"])
                self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", "POST", route)
                self.denied("BRIDGE_ROLE_DENIED", "POST", route, lock.token, role="snapshot-analyst")
                self.denied("BRIDGE_METHOD_DENIED", "GET", route, lock.token)

    def test_apply_only_sends_the_selected_fixed_step_through_injected_transport(self):
        for control in CONTROLS:
            with self.subTest(control=control), self.lock() as lock:
                route = f"/build/traffic/{control}"
                params = {"node": NODE, "changes": {"example": [True, 2]}}
                steps = [{"op_id": "approved", "route": route, "expect": {"kind": "traffic_control"},
                          "params": params}]
                record = bridge_guard.validate_work_order_lock(lock.token, lock_path=self.lock_path)
                scope = bridge_guard._plan_traffic_scope(record, steps, frozenset({"approved"}), lock.token)
                request = bridge_guard._PlanTrafficRequest(scope, "approved")
                body = {**params, "scene": SCENE, "previewToken": "original-preview"}
                transport = Mock(return_value={"status": 409, "body": '{"applied":false}'})
                result = bridge_guard.guarded_request(
                    "POST", route, role="builder-ops", lock_path=self.lock_path,
                    lock_token=lock.token, body=body, plan_traffic=request, transport=transport)
                self.assertEqual(result["status"], 409)
                transport.assert_called_once()
                self.assertEqual(json.loads(transport.call_args.kwargs["body"]), body)

                cases = [
                    (route, body, None),
                    (route, {**body, "node": "17:3"}, request),
                    (route, {**body, "changes": {"example": [1, 2]}}, request),
                    (route, {**body, "previewToken": None}, request),
                    (route, {**body, "dryRun": False}, request),
                    (route, {key: value for key, value in body.items() if key != "scene"}, request),
                    (route + "?unused=1", body, request),
                    ("/build/traffic/" + ("signals" if control == "lanes" else "lanes"), body, request),
                    (route, body, bridge_guard._PlanTrafficRequest(scope, "different")),
                    (route, body, bridge_guard._PlanTrafficRequest(
                        bridge_guard._plan_traffic_scope(record, steps, frozenset({"different"}), lock.token),
                        "approved")),
                    (route, json.dumps(body), request),
                ]
                for path, changed_body, changed_request in cases:
                    self.denied("BRIDGE_BUILD_SCOPE", "POST", path, lock.token,
                                body=changed_body, plan_traffic=changed_request)

            with self.lock(revision=5) as replacement:
                self.denied("BRIDGE_BUILD_SCOPE", "POST", route, replacement.token, body=body, plan_traffic=request)
            with self.lock(synthetic=True) as synthetic:
                self.denied("BRIDGE_LOCK_SYNTHETIC", "POST", route, synthetic.token, body=body, plan_traffic=request)

    def test_undo_and_refresh_are_writes_bound_to_the_selected_step(self):
        params = {"node": NODE, "changes": {"example": 1}}
        routes = [(control, "undo", {"node": NODE, "scene": SCENE, "undoId": "token"}) for control in CONTROLS]
        routes.append(("lanes", "refresh", {"node": NODE, "scene": SCENE}))
        for control, action, body in routes:
            with self.subTest(control=control, action=action), self.lock() as lock:
                base = f"/build/traffic/{control}"
                route = f"{base}/{action}"
                record = bridge_guard.validate_work_order_lock(lock.token, lock_path=self.lock_path)
                steps = [{"op_id": "approved", "route": base, "expect": {"kind": "traffic_control"}, "params": params}]
                scope = bridge_guard._plan_traffic_scope(record, steps, frozenset({"approved"}), lock.token)
                request = bridge_guard._PlanTrafficRequest(scope, "approved")
                self.assertTrue(self.authorize("POST", route, lock.token, body=body, plan_traffic=request)["allowed"])
                self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", "POST", route, body=body, plan_traffic=request)
                self.denied("BRIDGE_ROLE_DENIED", "POST", route, lock.token, role="snapshot-analyst", body=body, plan_traffic=request)
                self.denied("BRIDGE_METHOD_DENIED", "GET", route, lock.token)
                for wrong in (None, {**body, "node": "17:3"}, {**body, "extra": 1}, {**body, "scene": ""},
                              {key: value for key, value in body.items() if key != "scene"}, {**params, "scene": SCENE, "previewToken": "x"}):
                    self.denied("BRIDGE_BUILD_SCOPE", "POST", route, lock.token, body=wrong, plan_traffic=request)
                self.denied("BRIDGE_BUILD_SCOPE", "POST", route, lock.token, body=body)
                other = "/build/traffic/" + ("signals" if control == "lanes" else "lanes") + "/undo"
                self.denied("BRIDGE_BUILD_SCOPE", "POST", other, lock.token, body=body, plan_traffic=request)
        with self.lock() as lock:
            self.denied("BRIDGE_PATH_DENIED", "POST", "/build/traffic/signals/refresh", lock.token)
        for command in ("plan_executor.py traffic-undo --op A", "plan_executor.py traffic-refresh --op A", "rollback_slots.py archive"):
            self.assertTrue(play_session.runs_live_script(f"python -X utf8 scripts/{command}"), command)

    def test_generic_cli_cannot_execute_observation_or_formal_apply(self):
        with self.lock() as lock, patch.object(bridge_guard, "DEFAULT_LOCK_PATH", self.lock_path), \
                patch.object(bridge_guard, "_urllib_transport") as send, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            for control in CONTROLS:
                self.assertNotEqual(bridge_guard.main([
                    "--method", "GET", "--path", f"/next/traffic/{control}?node=17%3A2",
                    "--role", "snapshot-analyst", "--execute"]), 0)
                self.assertNotEqual(bridge_guard.main([
                    "--method", "POST", "--path", f"/build/traffic/{control}", "--role", "builder-ops",
                    "--lock-token", lock.token, "--body", '{"node":"17:2"}', "--execute"]), 0)
        send.assert_not_called()


class TrafficObservationTests(unittest.TestCase):
    def invoke(self, control, body, http_status=200, *, node=NODE, scene=SCENE):
        output = io.StringIO()
        with patch.object(bridge_guard, "guarded_request",
                          return_value={"status": http_status, "body": json.dumps(body)}) as request:
            with redirect_stdout(output):
                result = next_feed.main([control, "--live", "--node", node, "--scene", scene])
        return result, json.loads(output.getvalue()), request

    def test_native_data_and_unsupported_results_keep_scene_and_exact_node(self):
        for control in CONTROLS:
            envelope = {"schema": 1, "kind": control, "node": NODE, "scene": SCENE, "status": "OK",
                        "loadGeneration": 7, "frame": 200, "data": {"complete": False}}
            code, result, request = self.invoke(control, envelope, node="017:002")
            self.assertEqual((code, result), (0, envelope))
            method, target = request.call_args.args
            self.assertEqual((method, urlsplit(target).path), ("GET", f"/next/traffic/{control}"))
            self.assertEqual(parse_qs(urlsplit(target).query), {"node": [NODE], "scene": [SCENE]})
            self.assertEqual(request.call_args.kwargs["role"], "snapshot-analyst")
            for status, http in (("MOD_UNAVAILABLE", 503), ("API_UNSUPPORTED", 409)):
                code, result, _ = self.invoke(control, {**envelope, "status": status, "data": None}, http)
                self.assertEqual((code, result["status"], result["httpStatus"]), (1, status, http))
            for mismatch in ({"scene": "b" * 32 + ".1"}, {"node": "17:3"}, {"kind": "other"},
                             {"status": "OK", "data": None}, {"frame": True}):
                code, result, _ = self.invoke(control, {**envelope, **mismatch})
                self.assertEqual((code, result["status"]), (1, "INVALID_EVIDENCE"))
            code, result, request = self.invoke(control, envelope, node=f"{NODE},18:2")
            self.assertEqual((code, result["status"]), (1, "INVALID_EVIDENCE"))
            request.assert_not_called()

    def test_new_commands_follow_existing_next_hooks_and_opencode_rules(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)
            for control in CONTROLS:
                command = f"py -m scripts.next_feed {control} --node {NODE} --live"
                self.assertIn(play_session.NEXT_FEED_ENTRY, play_session.live_scripts({"command": command}))
                payload = {"tool_name": "exec_command", "cwd": str(play_session.ROOT),
                           "tool_input": {"cmd": command}, "session_id": control}
                for role in ("", "carto-visual-inspector", "builder-ops", "traffic-control-agent"):
                    denied = sync_agents.evaluate_claude_hook(
                        {**payload, "agent_type": role}, codex=True, play_state=state)
                    self.assertEqual(denied["hookSpecificOutput"]["permissionDecision"], "deny")
                    self.assertFalse(play_session.locked(control, state))
                accepted = sync_agents.evaluate_claude_hook(
                    {**payload, "agent_type": "snapshot-analyst"}, codex=True, play_state=state)
                self.assertIsNone(accepted)
                self.assertTrue(play_session.locked(control, state))
                self.assertFalse(play_session.runs_live_script(f"python scripts/next_feed.py {control} --help"))
        for role in ("builder-ops", "carto-visual-inspector", "snapshot-analyst"):
            agent = sync_agents.parse_agent(sync_agents.AGENTS_DIR / f"{role}.md")
            rules = sync_agents._opencode_rules_for(role, agent)
            self.assertEqual(any(rule in rules for rule in sync_agents.NEXT_FEED_DENY_RULES),
                             role != "snapshot-analyst")


if __name__ == "__main__":
    unittest.main()
