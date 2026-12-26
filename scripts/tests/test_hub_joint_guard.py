"""Exercise the hub preview boundary using temporary locks and a fake bridge."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard as bg  # noqa: E402
import play_session  # noqa: E402
import work_order_lock as wo  # noqa: E402


PREVIEW = "/build/preview/hub-joint"
IDENTITY = {"save_id": "city", "run_id": "sample", "wo_id": "hub-preview", "synthetic": False, "revision": 2}
BODY = {"mode": "probe", "expected": {"sessionGuid": "native", "loadGeneration": 1,
                                       "frameIndex": 2, "editsSinceCheckpoint": 0}}


class HubJointGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lock_path = Path(folder.name) / "work-order.lock"
        self.transport = Mock(return_value={"status": 200, "body": "{}"})

    def lock(self, **extra) -> wo.WorkOrderLock:
        return wo.WorkOrderLock(owner="builder-ops", lock_path=self.lock_path, **(IDENTITY | extra))

    def send(self, token: str | None, *, method: str = "POST", path: str = PREVIEW, **extra) -> dict:
        options = {"role": "builder-ops", "lock_token": token, "lock_path": self.lock_path, "environ": {},
                   "transport": self.transport, "hub_joint_preview": True, "hub_joint_identity": IDENTITY, "body": BODY}
        return bg.guarded_request(method, path, **(options | extra))

    def denied(self, code: str, token: str | None, **extra) -> None:
        with self.assertRaises(bg.BridgeGuardError) as caught:
            self.send(token, **extra)
        self.assertEqual(caught.exception.code, code)
        self.transport.assert_not_called()

    def test_only_the_exact_dedicated_post_goes_over_the_fake_transport(self):
        self.assertNotIn(PREVIEW, bg.PREVIEW_POST_PATHS)
        self.assertNotIn(PREVIEW, bg.MUTATING_POST_PATHS)
        with self.lock() as lock:
            self.denied("BRIDGE_HUB_JOINT_RUNNER_REQUIRED", lock.token,
                        hub_joint_preview=False, hub_joint_identity=None)
            for path in (PREVIEW + "?", PREVIEW + "?dryRun=true", PREVIEW + "/", "/build/hub-joint", "/build/road"):
                with self.subTest(path=path):
                    self.denied("BRIDGE_PATH_DENIED", lock.token, path=path)
            self.denied("BRIDGE_METHOD_DENIED", lock.token, method="GET")
            self.denied("BRIDGE_ROLE_DENIED", lock.token, role="snapshot-analyst")
            self.denied("BRIDGE_BODY_INVALID", lock.token, body=json.dumps(BODY))
            result = self.send(lock.token)
        request = self.transport.call_args.kwargs
        self.assertEqual((request["method"], result["status"]), ("POST", 200))
        self.assertEqual(request["url"], bg.DEFAULT_BRIDGE_URL + PREVIEW)
        self.assertEqual(request["headers"]["Content-Type"], "application/json")
        self.assertEqual(json.loads(request["body"]), BODY)
        self.transport.assert_called_once()

    def test_generic_manual_guard_cannot_enable_the_dedicated_route(self):
        with patch.dict("os.environ", clear=True), patch("sys.stderr", io.StringIO()) as stderr:
            with patch.object(bg, "_urllib_transport") as wire:
                status = bg.main(["--role", "builder-ops", "--method", "POST", "--path", PREVIEW, "--execute"])
            wire.assert_not_called()
        self.assertNotEqual(status, 0)
        self.assertIn("BRIDGE_HUB_JOINT_RUNNER_REQUIRED", stderr.getvalue())

    def test_requires_matching_builder_identity_and_the_running_lock(self):
        self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", None)
        self.denied("BRIDGE_LOCK_NOT_HELD", "stale")
        with self.lock() as lock:
            self.denied("BRIDGE_LOCK_TOKEN_MISMATCH", "wrong-token")
            for identity in (None, {}, IDENTITY | {"revision": 2.0}, IDENTITY | {"synthetic": 0},
                             IDENTITY | {"run_id": "other"}, IDENTITY | {"save_id": "other"},
                             IDENTITY | {"wo_id": "other"}, IDENTITY | {"owner": "builder-ops"}):
                with self.subTest(identity=identity):
                    self.denied("BRIDGE_HUB_JOINT_IDENTITY", lock.token, hub_joint_identity=identity)
            with patch.object(bg, "_urllib_transport") as wire:
                self.denied("BRIDGE_LOCK_INVALID", lock.token, transport=None)
            wire.assert_not_called()
        with self.lock(synthetic=True) as lock:
            self.denied("BRIDGE_LOCK_SYNTHETIC", lock.token, hub_joint_identity=IDENTITY | {"synthetic": True})
        scope = {"roads": "7:2", "prefab": "Road", "invert": False}
        with self.lock(local_traffic_fix=scope) as lock:
            self.denied("BRIDGE_LOCAL_TRAFFIC_SCOPE", lock.token)

    def test_unsettled_rollback_and_old_timeline_block_preview_before_transport(self):
        ledger = wo.ledger_path(self.lock_path)
        ledger.parent.mkdir()
        with self.lock() as lock:
            self.denied("BRIDGE_ROLLBACK_ONLY", lock.token, rollback=True)
            for city, pending in (({}, {"kind": "restore", "slot": "pre_wo_slot_1"}),
                                  ({"city|false": {"revision_floor": 3}}, None)):
                ledger.write_text(json.dumps({"cities": city, "pending": pending, "slots": {}, "history": []}),
                                  encoding="utf-8")
                self.denied("BRIDGE_ROLLBACK_BLOCKED", lock.token)

    def test_session_classifier_counts_actual_hub_game_commands(self):
        for subcommand in ("probe", "joint"):
            with self.subTest(subcommand=subcommand):
                self.assertTrue(play_session.runs_live_script(f"python scripts/hub_joint_preview.py {subcommand}"))
        self.assertFalse(play_session.runs_live_script("python scripts/hub_joint_preview.py joint --help"))
        self.assertFalse(play_session.runs_live_script("Get-Content scripts/hub_joint_preview.py"))
        self.assertFalse(play_session.runs_live_script("python scripts/hub_joint_preview.py check --input joint"))


if __name__ == "__main__":
    unittest.main()
