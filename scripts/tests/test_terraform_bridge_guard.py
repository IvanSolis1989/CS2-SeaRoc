import io
import json
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_guard as bg  # noqa: E402
from work_order_lock import WorkOrderLock  # noqa: E402


class TerraformBridgeGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lock_path = Path(temp.name) / "work-order.lock"
        self.body = {"points": [[0, 0, 10]], "dry_run": True}

    def lock(self, synthetic=False):
        return WorkOrderLock(owner="builder-ops", save_id="test-save", run_id="test-run",
                             wo_id="test-order", synthetic=synthetic, revision=2, lock_path=self.lock_path)

    def authorize(self, token, **changes):
        args = dict(method="POST", path="/build/terraform", role="builder-ops", lock_token=token,
                    lock_path=self.lock_path, environ={}, terraform_candidate=True)
        args.update(changes)
        return bg.authorize_request(**args)

    def cli(self, token, *options):
        data = json.dumps({"lock_token": token, "body": self.body}).encode("utf-8")
        stdout = io.StringIO()
        with io.TextIOWrapper(io.BytesIO(data), encoding="utf-8") as stdin:
            with (patch.object(bg.sys, "stdin", stdin), patch.object(bg, "DEFAULT_LOCK_PATH", self.lock_path),
                  patch.dict(bg.os.environ, {"CS2_BRIDGE_URL": bg.DEFAULT_BRIDGE_URL}), redirect_stdout(stdout)):
                code = bg.main(["--role", "builder-ops", "--method", "POST", "--path", "/build/terraform",
                                "--terraform-candidate", *options])
        output = stdout.getvalue()
        self.assertEqual(len(output.splitlines()), 1)
        self.assertNotIn(token, output)
        return code, json.loads(output)

    def test_candidate_route_requires_explicit_opt_in_and_exact_post(self):
        with self.lock() as lock:
            with self.assertRaisesRegex(bg.BridgePathError, "mutating POST whitelist"):
                self.authorize(lock.token, terraform_candidate=False)
            for method, path in (("GET", "/build/terraform"), ("POST", "/build/terraform?dry_run=true"),
                                 ("POST", "/build/road")):
                with self.subTest(method=method, path=path):
                    with self.assertRaises(bg.BridgePathError):
                        self.authorize(lock.token, method=method, path=path)

    def test_only_formal_builder_lock_can_authorize(self):
        with self.assertRaises(bg.BridgeLockError) as missing:
            self.authorize("absent-lock")
        self.assertEqual(missing.exception.code, "BRIDGE_LOCK_NOT_HELD")
        with self.lock() as lock:
            for role in ("snapshot-analyst", "carto-visual-inspector", "main"):
                with self.subTest(role=role):
                    with self.assertRaises(bg.BridgeAuthError) as denied:
                        self.authorize(lock.token, role=role)
                    self.assertEqual(denied.exception.code, "BRIDGE_ROLE_DENIED")
            with self.assertRaises(bg.BridgeLockError) as bad_token:
                self.authorize("incorrect")
            self.assertEqual(bad_token.exception.code, "BRIDGE_LOCK_TOKEN_MISMATCH")
            with self.assertRaises(bg.BridgeLockError) as no_token:
                self.authorize(None)
            self.assertEqual(no_token.exception.code, "BRIDGE_LOCK_TOKEN_REQUIRED")
            wrong_owner = self.lock_path.with_name("wrong-owner.lock")
            invalid = json.loads(self.lock_path.read_text(encoding="utf-8"))
            wrong_owner.write_text(json.dumps({**invalid, "owner": "snapshot-analyst"}), encoding="utf-8")
            with self.assertRaises(bg.BridgeLockError) as bad_owner:
                self.authorize(lock.token, lock_path=wrong_owner)
            self.assertEqual(bad_owner.exception.code, "BRIDGE_LOCK_INVALID")
        self.assertFalse(self.lock_path.exists())
        with self.lock(synthetic=True) as lock:
            with self.assertRaises(bg.BridgeLockError) as synthetic:
                self.authorize(lock.token)
            self.assertEqual(synthetic.exception.code, "BRIDGE_LOCK_SYNTHETIC")

    def test_transport_gets_only_bridge_token_and_operation_body(self):
        sender = Mock(return_value={"status": 200, "body": "{}"})
        with self.lock() as lock:
            result = bg.guarded_request("POST", "/build/terraform", role="builder-ops", lock_token=lock.token,
                                        lock_path=self.lock_path, environ={"CS2MCP_TOKEN": "fake-bridge-token"},
                                        body=self.body, terraform_candidate=True, transport=sender)
            self.assertNotIn(lock.token, json.dumps(result))
        sender.assert_called_once()
        request = sender.call_args.kwargs
        self.assertEqual(request["url"], "http://127.0.0.1:8642/build/terraform")
        self.assertEqual(request["method"], "POST")
        self.assertEqual(request["headers"]["X-CS2MCP-Token"], "fake-bridge-token")
        self.assertEqual(json.loads(request["body"]), self.body)

    def test_cli_validate_only_and_local_denials_do_not_open_transport(self):
        with patch.object(bg.urllib.request, "build_opener") as opener:
            code, denial = self.cli("absent-lock", "--execute")
            self.assertNotEqual(code, 0)
            self.assertEqual(denial["error"], "BRIDGE_LOCK_NOT_HELD")
            self.assertIs(denial["request_sent"], False)
            self.assertIsNone(denial["http_status"])
            with self.lock() as lock:
                code, authorization = self.cli(lock.token)
                self.assertEqual(code, 0)
                self.assertFalse(authorization["executed"])
                self.assertEqual(authorization["lock"]["wo_id"], "test-order")
                code, denial = self.cli(lock.token, "--lock-token", "blocked-option", "--execute")
                self.assertNotEqual(code, 0)
                self.assertIs(denial["request_sent"], False)
            opener.assert_not_called()

    def test_cli_preserves_bridge_error_status_and_receipt_without_retry(self):
        with self.lock() as lock:
            for status in (409, 500, 503):
                with self.subTest(status=status):
                    receipt = json.dumps({"error": "partial", "applied": 1, "expected": 2})
                    response = urllib.error.HTTPError("http://127.0.0.1:8642/build/terraform", status, "fixture",
                                                      hdrs=None, fp=io.BytesIO(receipt.encode("utf-8")))
                    with patch.object(bg.urllib.request, "build_opener") as build_opener:
                        open_request = build_opener.return_value.open
                        open_request.side_effect = response
                        code, output = self.cli(lock.token, "--execute")
                        open_request.assert_called_once()
                    self.assertEqual(code, 0)
                    self.assertEqual(output, {"http_status": status, "body": receipt, "request_sent": True})

    def test_cli_transport_timeout_preserves_unknown_send_state(self):
        with self.lock() as lock, patch.object(bg.urllib.request, "build_opener") as build_opener:
            open_request = build_opener.return_value.open
            open_request.side_effect = TimeoutError
            code, output = self.cli(lock.token, "--execute")
        open_request.assert_called_once()
        self.assertNotEqual(code, 0)
        self.assertEqual(output["error"], "BRIDGE_TIMEOUT")
        self.assertIsNone(output["http_status"])
        self.assertIsNone(output["request_sent"])


if __name__ == "__main__":
    unittest.main()
