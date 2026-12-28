"""Offline contracts for the Next observation CLI and role routing."""
from __future__ import annotations

import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from scripts import bridge_guard, next_feed, play_session, sync_agents


SCENE = "a" * 32 + ".4"
FEED = "b" * 32


def entity(index=12, version=3, status="present"):
    return {"entity": {"index": index, "version": version}, "status": status}


def baseline():
    return {"schema": 1, "status": "BASELINE", "scene": SCENE, "feed": FEED, "after": 0,
            "sampleFrame": 100, "loadGeneration": 4, "leaseSeconds": 120, "rows": [entity()]}


def delta(sequence=1, frame=112, head=1, **overrides):
    page = {"schema": 1, "status": "DELTA", "scene": SCENE, "feed": FEED, "after": sequence, "head": head,
            "loadGeneration": 4, "sampleFrame": 120, "more": sequence < head,
            "batches": [{"sequence": sequence, "frame": frame, "rows": [entity(status="deleted")]}]}
    return page | overrides


def cli(argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = next_feed.main(argv)
    return code, json.loads(out.getvalue())


class NextFeedTests(unittest.TestCase):
    def test_snapshot_and_baseline_use_only_guarded_get(self):
        snapshot = {"schema": 1, "status": "SNAPSHOT", "scene": SCENE,
                    "frame": 100, "loadGeneration": 4, "rows": [entity()]}
        for name, route, payload in (("entities", "/next/entities", snapshot), ("baseline", "/next/changes", baseline())):
            with self.subTest(name=name), patch.object(bridge_guard, "_urllib_transport") as transport:
                transport.return_value = {"status": 200, "body": json.dumps(payload)}
                self.assertEqual(cli([name, "--live", "--ids", "12:3", "--scene", SCENE]), (0, payload))
                call = transport.call_args.kwargs
                self.assertEqual(call["method"], "GET")
                self.assertIsNone(call["body"])
                target = urlsplit(call["url"])
                self.assertEqual(target.path, route)
                self.assertEqual(parse_qs(target.query), {"scene": [SCENE], "ids": ["12:3"]})

    def test_catalog_preserves_truncation_and_uses_only_get(self):
        row = {"entity": {"index": 12, "version": 3}, "kind": "surface", "name": "Road & Stone",
               "type": "SurfacePrefab", "locked": False, "geometrySize": None, "existingPlacementRoute": None}
        payload = {"schema": 1, "status": "CATALOG", "scene": SCENE, "frame": 100, "loadGeneration": 4,
                   "kind": "surface", "matches": 3, "truncated": True, "rows": [row], "stalenessWarning": None}
        with patch.object(bridge_guard, "_urllib_transport", return_value={"status": 200, "body": json.dumps(payload)}) as transport:
            self.assertEqual(cli(["design", "--live", "--kind", "surface", "--query", "Road & Stone", "--limit", "1"]), (0, payload))
        request = transport.call_args.kwargs
        self.assertEqual((request["method"], request["body"]), ("GET", None))
        path = urlsplit(request["url"])
        self.assertEqual(path.path, "/next/design-prefabs")
        self.assertEqual(parse_qs(path.query), {"kind": ["surface"], "query": ["Road & Stone"], "limit": ["1"]})

    def test_catalog_preserves_a_bounded_scan_even_when_all_observed_matches_fit(self):
        row = {"entity": {"index": 12, "version": 3}, "kind": "tree"}
        payload = {"schema": 1, "status": "CATALOG", "scene": SCENE, "frame": 100, "loadGeneration": 4,
                   "kind": "tree", "matches": 1, "complete": False, "truncated": True,
                   "examined": 16384, "incompleteReason": "scan_budget", "rows": [row]}
        with patch.object(bridge_guard, "_urllib_transport") as transport:
            transport.return_value = {"status": 200, "body": json.dumps(payload)}
            args = ["design", "--live", "--kind", "tree", "--query", "Spruce"]
            self.assertEqual(cli(args), (0, payload))
            for changed in ({"truncated": False}, {"examined": 0}, {"incompleteReason": None}):
                transport.return_value["body"] = json.dumps(payload | changed)
                self.assertEqual(cli(args)[1]["status"], "INVALID_EVIDENCE")

    def test_http_conflicts_and_exact_old_bridge_downgrade(self):
        args = ["entities", "--live", "--ids", "12:3"]
        for status in ("SCENE_CHANGED", "FEED_EXPIRED", "OVERFLOW"):
            with self.subTest(status=status), patch.object(bridge_guard, "_urllib_transport") as transport:
                body = {"schema": 1, "status": status, "scene": SCENE, "resyncRequired": True}
                transport.return_value = {"status": 409, "body": json.dumps(body)}
                self.assertEqual(cli(args), (3, body))
                transport.assert_called_once()
        for status, error, expected in (
            (404, "unknown endpoint: /next/entities; available: /ping /state", "EXTENSION_UNAVAILABLE"),
            (404, "no city loaded", "HTTP_ERROR"),
            (409, "scene mismatch", "HTTP_ERROR"),
            (403, "forbidden", "HTTP_ERROR"),
        ):
            with self.subTest(status=status, expected=expected), patch.object(bridge_guard, "_urllib_transport") as transport:
                transport.return_value = {"status": status, "body": json.dumps({"error": error})}
                code, body = cli(args)
                self.assertNotEqual(code, 0)
                self.assertEqual(body["status"], expected)

    def test_poll_binds_baseline_feed_scene_and_version(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bridge_guard, "_urllib_transport") as transport:
            path = Path(tmp) / "baseline.json"
            path.write_text(json.dumps(baseline()), encoding="utf-8")
            page = delta()
            transport.return_value = {"status": 200, "body": json.dumps(page)}
            args = ["poll", "--live", "--baseline", str(path), "--after", "0", "--limit", "1"]
            self.assertEqual(cli(args), (0, page))
            target = urlsplit(transport.call_args.kwargs["url"])
            self.assertEqual(target.path, "/next/changes")
            self.assertEqual(parse_qs(target.query), {"scene": [SCENE], "feed": [FEED], "after": ["0"], "limit": ["1"]})
            page["batches"][0]["rows"][0] = entity(version=4)
            transport.return_value = {"status": 200, "body": json.dumps(page)}
            self.assertEqual(cli(args)[1]["status"], "INVALID_EVIDENCE")

    def test_invalid_or_unconfirmed_live_cli_sends_nothing(self):
        invalid = ("12", "0:1", "1:0", "2:1,02:1", "9:2147483648", ",".join(f"{i}:1" for i in range(1, 66)))
        with patch.object(bridge_guard, "_urllib_transport") as transport:
            for ids in invalid:
                with self.subTest(ids=ids):
                    self.assertEqual(cli(["baseline", "--live", "--ids", ids])[1]["status"], "INVALID_EVIDENCE")
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                next_feed.main(["baseline", "--ids", "12:3"])
            transport.assert_not_called()

    def test_offline_replay_does_not_use_transport_or_mislabel_partial_pages(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bridge_guard, "_urllib_transport") as transport:
            files = [Path(tmp) / f"{name}.json" for name in ("base", "first", "second")]
            first, second = delta(head=2), delta(sequence=2, frame=119, head=2)
            second["batches"][0]["rows"][0] = entity(status="missing")
            for file, response in zip(files, (baseline(), first, second)):
                file.write_text(json.dumps(response), encoding="utf-8")
            code, partial = cli(["replay", *map(str, files[:2])])
            self.assertEqual((code, partial["status"], partial["after"], partial["materializedFrame"], partial["more"]),
                             (0, "REPLAY", 1, 112, True))
            code, complete = cli(["replay", *map(str, files)])
            self.assertEqual((code, complete["after"], complete["materializedFrame"], complete["more"], complete["rows"]),
                             (0, 2, 120, False, [entity(status="missing")]))
            transport.assert_not_called()

    def test_replay_rejects_gaps_scene_load_resets_bad_rows_and_out_of_order(self):
        for page in (
            delta(sequence=2, head=2),
            delta(scene="c" * 32 + ".4"),
            delta(loadGeneration=5),
            delta(feed="c" * 32),
            delta(frame=121),
            delta(batches=[]),
            delta(batches=[{"sequence": 1, "frame": 103, "rows": [entity(version=4)]}]),
            {"schema": 1, "status": "OVERFLOW", "resyncRequired": True, "scene": SCENE},
        ):
            with self.subTest(page=page), self.assertRaises(next_feed.ObservationError):
                next_feed.replay(baseline(), [page])
        with self.assertRaises(next_feed.ObservationError):
            next_feed.replay(baseline(), [delta(head=2), delta(sequence=2, head=2, frame=110)])
        with self.assertRaises(next_feed.ObservationError):
            next_feed.replay(baseline(), [delta(head=2), delta(sequence=2, head=2, sampleFrame=115)])


class NextRoleTests(unittest.TestCase):
    def test_next_routes_allow_snapshot_analyst_get_only(self):
        for path in ("/next/entities", "/next/changes", "/next/design-prefabs"):
            self.assertEqual(bridge_guard.authorize_request("GET", path, role="snapshot-analyst")["route"], path)
            for role in ("carto-visual-inspector", "builder-ops", "road-network-agent"):
                with self.subTest(path=path, role=role), self.assertRaises(bridge_guard.BridgeAuthError):
                    bridge_guard.authorize_request("GET", path, role=role, lock_token="irrelevant")
            for role in ("snapshot-analyst", "builder-ops"):
                with self.assertRaises(bridge_guard.BridgeGuardError):
                    bridge_guard.authorize_request("POST", path, role=role)
        self.assertTrue(bridge_guard.authorize_request("GET", "/ping", role="carto-visual-inspector")["allowed"])

    def test_generic_guard_cli_cannot_execute_next_route_with_declared_role(self):
        with patch.object(bridge_guard, "_urllib_transport") as transport, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = bridge_guard.main(["--method", "GET", "--path", "/next/entities?ids=12%3A3",
                                      "--role", "snapshot-analyst", "--execute"])
        self.assertNotEqual(code, 0)
        transport.assert_not_called()

    def test_hook_locks_snapshot_analyst_live_and_refuses_other_roles(self):
        commands = ['python scripts/next_feed.py entities --live --ids 12:3',
                    'py -m scripts.next_feed baseline --ids 12:3 --live']
        for command in commands:
            self.assertIn(play_session.NEXT_FEED_ENTRY, play_session.live_scripts({"command": command}))
            for role in ("", "builder-ops", "carto-visual-inspector", "road-network-agent"):
                payload = {"tool_name": "Bash", "tool_input": {"command": command}, "agent_type": role}
                result = sync_agents.evaluate_claude_hook(payload, codex=True)
                self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
        payload = {"tool_name": "Bash", "tool_input": {"command": commands[0]},
                   "agent_type": "snapshot-analyst", "session_id": "test-next-live"}
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            self.assertIsNone(sync_agents.evaluate_claude_hook(payload, play_state=state, codex=True))
            self.assertTrue(play_session.locked("test-next-live", state))
        self.assertFalse(play_session.runs_live_script("python scripts/next_feed.py replay baseline.json delta.json"))
        self.assertFalse(play_session.runs_live_script("python scripts/next_feed.py design --help"))

    def test_native_exec_hook_alias_and_top_level_cwd_include_only_the_next_reader(self):
        root = play_session.ROOT
        variants = [
            {"tool_name": "exec_command", "cwd": str(root),
             "tool_input": {"cmd": "python scripts/next_feed.py entities --live --ids 12:3"}},
            {"tool_name": "functions.exec_command", "cwd": str(root),
             "tool_input": {"command": "python -m scripts.next_feed entities --live --ids 12:3"}},
            {"tool_name": "functions__exec_command", "cwd": str(root / "scripts"),
             "tool_input": {"cmd": "python next_feed.py entities --live --ids 12:3"}},
            {"tool_name": "Bash", "cwd": str(root / "scripts"),
             "tool_input": {"command": "python NEXT_FEED.py entities --live --ids 12:3"}},
            {"tool_name": "Bash", "cwd": str(root),
             "tool_input": {"command": r"python scripts\NEXT_FEED.py entities --live --ids 12:3"}},
        ]
        matcher = sync_agents._codex_hook_config()["hooks"]["PreToolUse"][0]["matcher"]
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            for index, variant in enumerate(variants):
                with self.subTest(tool=variant):
                    self.assertIsNotNone(re.fullmatch(matcher, variant["tool_name"]))
                    for role in ("", "carto-visual-inspector", "builder-ops"):
                        refused = sync_agents.evaluate_claude_hook(
                            variant | {"agent_type": role, "session_id": f"denied{index}"},
                            codex=True, play_state=state)
                        self.assertEqual(refused["hookSpecificOutput"]["permissionDecision"], "deny")
                    self.assertFalse(play_session.locked(f"denied{index}", state))
                    accepted = sync_agents.evaluate_claude_hook(
                        variant | {"agent_type": "snapshot-analyst", "session_id": f"allowed{index}"},
                        codex=True, play_state=state)
                    self.assertIsNone(accepted)
                    self.assertTrue(play_session.locked(f"allowed{index}", state))

            for index, cmd in enumerate((
                "python next_feed.py replay baseline.json delta.json",
                "python next_feed.py replay -- baseline.json --live",
                "python next_feed.py entities --help",
                "python next_feed.py entities --li --ids 12:3",
                "rg next_feed.py --live",
                "python build_campaign.py run",
            )):
                payload = {"tool_name": "exec_command", "tool_input": {"cmd": cmd},
                           "cwd": str(root / "scripts"), "agent_type": "carto-visual-inspector",
                           "session_id": f"unchanged{index}"}
                self.assertIsNone(sync_agents.evaluate_claude_hook(payload, codex=True, play_state=state))
                self.assertFalse(play_session.locked(payload["session_id"], state))

    def test_opencode_rules_apply_next_deny_after_other_seats_shell_allow(self):
        for role in ("builder-ops", "carto-visual-inspector", "snapshot-analyst"):
            rules = sync_agents._opencode_rules_for(role, {"tools": ["Bash"]})
            if role == "snapshot-analyst":
                self.assertNotIn(sync_agents.NEXT_FEED_DENY_RULES[0], rules)
            else:
                self.assertGreater(rules.index(sync_agents.NEXT_FEED_DENY_RULES[0]), rules.index(
                    {"action": "shell", "resource": "*", "effect": "allow"}))
        self.assertIn(sync_agents.NEXT_FEED_DENY_RULES[0], sync_agents.CS2_TOP_DENY_RULES)


if __name__ == "__main__":
    unittest.main()
