"""Scoped road replacement guard, using temporary locks and no game connection."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard as bg  # noqa: E402
import work_order_lock as wol  # noqa: E402

SCOPE = {"roads": "102451:1", "prefab": "Medium Road Asymmetric", "invert": False}
QUERY = urlencode({**SCOPE, "invert": "false"})
REPLACE = "/build/road/replace"
PREVIEW = "/build/preview/road/replace"


class LocalTrafficGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "work-order.lock"

    def lock(self, scope=SCOPE, *, synthetic=False) -> wol.WorkOrderLock:
        return wol.WorkOrderLock(save_id="city", run_id="capture", wo_id="north-port", synthetic=synthetic,
                                 revision=112, lock_path=self.path, local_traffic_fix=scope)

    def auth(self, method, target, lock, **options):
        return bg.authorize_request(method, target, role="builder-ops", lock_token=lock.token,
                                    lock_path=self.path, environ={}, **options)

    def test_allowed_queries_and_baseline(self):
        with self.lock() as lock:
            self.assertEqual(wol.read_lock(self.path)["local_traffic_fix"], SCOPE)
            entry = self.auth("GET", "/state", lock)
            self.assertEqual(entry["lock"]["local_traffic_fix"], SCOPE)
            self.assertNotIn("token", entry["lock"])
            for target in (f"{PREVIEW}?{QUERY}", f"{REPLACE}?{QUERY}"):
                self.assertTrue(self.auth("POST", target, lock, local_traffic_execution=True)["allowed"])
            self.assertTrue(self.auth("POST", "/sim/control?paused=true", lock)["allowed"])
            for n in range(1, 6):
                target = f"/game/save?name=pre_wo_slot_{n}"
                with self.subTest(target=target):
                    self.assertTrue(self.auth("POST", target, lock, rollback=True)["allowed"])
                    with self.assertRaises(bg.BridgeLockError):
                        self.auth("POST", target, lock)
        self.assertFalse(self.path.exists())

    def test_exact_local_replacement_can_prove_its_definition_baseline(self):
        digest = "a" * 64
        url = f"{REPLACE}?{QUERY}&approvedDefinitionBaseline={digest}"
        options = {"local_traffic_execution": True, "local_traffic_definition_baseline": digest}
        with self.lock() as lock:
            self.assertTrue(self.auth("POST", url, lock, **options)["allowed"])
            for target in (url.replace(REPLACE, PREVIEW), url.replace(digest, "b" * 64),
                           url.replace("invert=false", "invert=true"), url + "&force=true"):
                with self.subTest(target=target), self.assertRaises(bg.BridgeLockError):
                    self.auth("POST", target, lock, **options)
            with self.assertRaises(bg.BridgeLockError):
                self.auth("POST", url, lock, local_traffic_execution=True)
            with self.assertRaises(bg.BridgeLockError):
                self.auth("POST", url, lock, local_traffic_definition_baseline=digest)
        with self.lock(None) as lock, self.assertRaises(bg.BridgeLockError):
            self.auth("POST", url, lock, **options)

    def test_generic_bridge_does_not_send_scoped_preview_or_replacement(self):
        with self.lock() as lock, patch.object(bg, "DEFAULT_LOCK_PATH", self.path), patch.object(bg, "_urllib_transport") as send:
            for target in (f"{PREVIEW}?{QUERY}", f"{REPLACE}?{QUERY}"):
                with self.subTest(target=target):
                    with self.assertRaises(bg.BridgeLockError) as exc:
                        self.auth("POST", target, lock)
                    self.assertEqual(exc.exception.code, "BRIDGE_LOCAL_TRAFFIC_EXECUTION_REQUIRED")
                    with self.assertRaises(bg.BridgeLockError):
                        bg.guarded_request("POST", target, role="builder-ops", lock_token=lock.token, environ={}, transport=send)
                    for mode in ([], ["--execute"]):
                        with redirect_stderr(io.StringIO()) as stderr:
                            status = bg.main(["--role", "builder-ops", "--method", "POST", "--path", target,
                                              "--lock-token", lock.token, *mode])
                        self.assertNotEqual(status, 0)
                        self.assertIn("BRIDGE_LOCAL_TRAFFIC_EXECUTION_REQUIRED", stderr.getvalue())
            send.assert_not_called()

    def test_closed_to_other_commands_even_under_a_healthy_full_audit(self):
        summary = self.path.with_name("audit_summary.json")
        summary.write_text(json.dumps({"save_id": "city", "run_id": "capture", "synthetic": False,
                                       "revision": 112, "profile": "full", "build_allowed": True}), encoding="utf-8")
        denied = ("/build/zone?zone=EU", "/build/preview/zone?zone=EU", "/build/zone?zone=None",
                  "/build/demolish?ids=102451%3A1", "/build/grid", "/build/junction", "/build/net/replace",
                  "/ui/popups/dismiss", "/sim/run?hours=1", "/sim/control?paused=false", "/sim/control?speed=1",
                  "/sim/control?paused=true&speed=1", "/sim/control?pause=true", "/game/save?name=mine")
        with self.lock() as lock:
            for target in denied:
                with self.subTest(target=target), self.assertRaises(bg.BridgeLockError) as exc:
                    self.auth("POST", target, lock, audit_summary=summary)
                self.assertEqual(exc.exception.code, "BRIDGE_LOCAL_TRAFFIC_SCOPE")
            for target in ("/game/load?slot=pre_wo_slot_1", "/game/save?name=pre_restore_hold",
                           "/game/save?name=pre_wo_slot_6", "/game/save?Name=pre_wo_slot_1",
                           "/game/save?name=pre_wo_slot_1&name=other", "/game/save?name=pre_wo_slot_1&force=true"):
                with self.subTest(target=target), self.assertRaises(bg.BridgeLockError):
                    self.auth("POST", target, lock, rollback=True)
            with self.assertRaises(bg.BridgeLockError):
                self.auth("POST", f"{REPLACE}?{QUERY}", lock, rollback=True, local_traffic_execution=True)
            with self.assertRaises(bg.BridgeLockError):
                self.auth("POST", "/build/terraform", lock, terraform_candidate=True)
            with self.assertRaises(bg.BridgeMethodError):
                self.auth("GET", f"{REPLACE}?{QUERY}", lock)
        with self.lock(None) as lock:
            self.assertNotIn("local_traffic_fix", wol.read_lock(self.path))
            self.assertTrue(self.auth("POST", "/build/zone?zone=EU", lock, audit_summary=summary)["allowed"])
            self.assertTrue(self.auth("POST", f"{REPLACE}?{QUERY}", lock)["allowed"])
            with self.assertRaises(bg.BridgeLockError):
                self.auth("POST", f"{REPLACE}?{QUERY}", lock, local_traffic_execution=True)

    def test_scope_cannot_be_widened_by_query_or_body(self):
        bad = (QUERY.replace("102451", "102452"), QUERY.replace("451%3A1", "451%3A2"),
               QUERY.replace("451%3A1", "451%3A1%2C102452%3A1"), QUERY.replace("Asymmetric", "Other"),
               QUERY.replace("invert=false", "invert=true"), QUERY.replace("invert=false", "invert=False"),
               QUERY.replace("invert=false", "invert=0"), QUERY.removesuffix("&invert=false"),
               QUERY.replace("roads=", "Roads="), QUERY.replace("invert=false", "roads=102451%3A1"),
               QUERY + "&roads=102452%3A1", QUERY + "&force=true", QUERY + "&allowDemolish=true",
               QUERY + "&dryRun=true", QUERY + "&", QUERY.replace("Asymmetric", "%FF"))
        with self.lock() as lock:
            for route in (PREVIEW, REPLACE):
                for query in bad:
                    with self.subTest(route=route, query=query), self.assertRaises(bg.BridgeLockError):
                        self.auth("POST", f"{route}?{query}", lock, local_traffic_execution=True)
                for body in ({}, {"roads": "102452:1"}, b"", ""):
                    with self.subTest(route=route, body=body), self.assertRaises(bg.BridgeRequestError):
                        self.auth("POST", f"{route}?{QUERY}", lock, body=body, local_traffic_execution=True)

    def test_malformed_stored_scope_does_not_fall_back_to_an_ordinary_lock(self):
        malformed = ({**SCOPE, "invert": "false"}, {**SCOPE, "roads": "102451:1,102452:1"},
                     {**SCOPE, "roads": "2147483648:1"}, {**SCOPE, "roads": "102451:0"},
                     {**SCOPE, "prefab": ""}, {**SCOPE, "prefab": "Road&force=true"}, {**SCOPE, "force": False}, {})
        for scope in malformed:
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                self.lock(scope).acquire()
            self.assertFalse(self.path.exists())
        lock = self.lock()
        record = lock.acquire()
        try:
            self.path.write_text(json.dumps({**record, "local_traffic_fix": None}), encoding="utf-8")
            with self.assertRaises(bg.BridgeLockError) as exc:
                self.auth("POST", "/build/demolish", lock)
            self.assertEqual(exc.exception.code, "BRIDGE_LOCK_INVALID")
        finally:
            self.path.write_text(json.dumps(record), encoding="utf-8")
            lock.release()

    def test_rollback_pending_still_blocks_local_replacement(self):
        with self.lock() as lock:
            ledger = wol.ledger_path(self.path)
            ledger.parent.mkdir(exist_ok=True)
            ledger.write_text(json.dumps({"cities": {}, "slots": {}, "history": [],
                                          "pending": {"kind": "restore", "slot": "pre_wo_slot_1"}}), encoding="utf-8")
            for target, local_execution in ((f"{REPLACE}?{QUERY}", True), (f"{PREVIEW}?{QUERY}", True),
                                            ("/sim/control?paused=true", False)):
                with self.subTest(target=target), self.assertRaises(bg.BridgeLockError) as exc:
                    self.auth("POST", target, lock, local_traffic_execution=local_execution)
                self.assertEqual(exc.exception.code, "BRIDGE_ROLLBACK_BLOCKED")
            self.assertTrue(self.auth("GET", "/state", lock)["allowed"])

    def test_transport_failure_does_not_allow_resending(self):
        with self.lock(synthetic=True) as lock:
            send = dict(role="builder-ops", lock_token=lock.token, lock_path=self.path, environ={}, local_traffic_execution=True)
            with patch.object(bg, "_urllib_transport") as real:
                with self.assertRaises(bg.BridgeLockError) as exc:
                    bg.guarded_request("POST", f"{REPLACE}?{QUERY}", **send)
                self.assertEqual(exc.exception.code, "BRIDGE_LOCK_SYNTHETIC")
                real.assert_not_called()
            preview = Mock(return_value={"status": 200})
            bg.guarded_request("POST", f"{PREVIEW}?{QUERY}", transport=preview, **send)
            preview.assert_called_once()
            lost_reply = Mock(side_effect=bg.BridgeTransportError("BRIDGE_IO_ERROR", "reply lost"))
            with self.assertRaises(bg.BridgeTransportError):
                bg.guarded_request("POST", f"{REPLACE}?{QUERY}", transport=lost_reply, **send)
            lost_reply.assert_called_once()
            never = Mock()
            with self.assertRaises(bg.BridgeLockError) as exc:
                bg.guarded_request("POST", f"{REPLACE}?{QUERY}", transport=never, **send)
            self.assertEqual(exc.exception.code, "BRIDGE_LOCAL_TRAFFIC_ALREADY_ATTEMPTED")
            never.assert_not_called()
            self.assertTrue(self.auth("GET", "/state", lock)["allowed"])
        self.assertFalse(self.path.exists())
        self.assertEqual(list(wol.ledger_path(self.path).parent.glob("*.attempt")), [])

    def test_concurrent_replacement_attempts_under_same_lock_send_once(self):
        with self.lock() as lock:
            start = Barrier(2)
            transport = Mock(return_value={"status": 200})

            def send():
                start.wait(timeout=5)
                try:
                    bg.guarded_request("POST", f"{REPLACE}?{QUERY}", role="builder-ops", lock_token=lock.token,
                                       lock_path=self.path, environ={}, transport=transport, local_traffic_execution=True)
                    return "sent"
                except bg.BridgeLockError as exc:
                    return exc.code

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertCountEqual(pool.map(lambda _: send(), range(2)), ["sent", "BRIDGE_LOCAL_TRAFFIC_ALREADY_ATTEMPTED"])
            transport.assert_called_once()


if __name__ == "__main__":
    unittest.main()
