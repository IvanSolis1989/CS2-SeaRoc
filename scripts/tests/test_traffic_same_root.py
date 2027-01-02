"""Same-root traffic rollback and physical-name guard coverage with injected native I/O."""
from __future__ import annotations

import contextlib
import io
import json
import runpy
import sys
import uuid
from pathlib import Path
from unittest.mock import patch
import test_rollback_slots as base

import bridge_guard
import rollback_slots
import traffic_execute
import work_order_lock as locks


TEST_SLOT = locks.TRAFFIC_BASELINE_SLOTS[0]
SAME_ROOT = traffic_execute.SAME_ROOT_ISOLATION
TEST_PROFILE = traffic_execute.ISOLATED_PROFILE
CANARY = "11111111-2222-3333-4444-555555555555"
CITY = "12345678-2222-3333-4444-555555555555"
FORMAL = "11111111-2222-3333-4444-666666666666"
RECOVERY = "11111111-2222-3333-4444-777777777777"


class SameRootGame(base.FakeGame):
    def __init__(self):
        super().__init__()
        self.city_name = "\u7279\u62c9\u666e"
        self.city = CITY
        self.instigator = CANARY
        self.saved_params = []
        self.older_ack = False

    def checkpoint(self, guid, role):
        names = {"test": locks.TRAFFIC_CANARY_SAVE, "formal": "\u7279\u62c9\u666e-\u6b63\u5f0f\u4fdd\u7559",
                 "recovery": "\u7279\u62c9\u666e-\u5907\u7528\u6062\u590d", "test_output": TEST_SLOT}
        return {"name": names[role], "role": role, "sessionGuid": self.city, "checkpointGuid": guid, "cityName": self.city_name}

    def get(self, path):
        result = super().get(path)
        if path == "/state" and result.get("session") is not None:
            role = {CANARY: "test", FORMAL: "formal", RECOVERY: "recovery"}.get(self.instigator, "test_output")
            result["session"].update(trafficIsolationMode=SAME_ROOT, instigatorGuid=uuid.UUID(self.instigator).hex,
                                     trafficRuntimeProfile=TEST_PROFILE if role == "test" else None,
                                     nextTrafficScene=f"same-root.{self.generation}",
                                     trafficSaveCheckpoint=self.checkpoint(self.instigator, role))
        if path == "/game/saves":
            for row in result["saves"]:
                row["checkpointGuid"] = self.files[row["name"]]["guid"]
        return result

    def tick(self):
        super().tick()
        last = self.last_save or {}
        if last.get("status") == "completed" and last.get("name") in self.files and "checkpointGuid" not in last:
            assigned = str(uuid.UUID(int=200 + self.steps))
            self.files[last["name"]]["guid"] = assigned
            last["checkpointGuid"] = assigned
            last["startedAt"] = "2000-01-01T00:00:00Z" if self.older_ack else self.requested_at

    def save(self, params):
        self.saved_params.append(params.copy())
        desired = self.files.get(params["name"])
        if (self.instigator != CANARY or params.get("expectTrafficScene") != f"same-root.{self.generation}"
                or params.get("expectSession") != self.city or params.get("expectLoadGeneration") != str(self.generation)
                or params.get("expectCheckpointGuid") != (desired and desired["guid"])):
            return 409, {"error": "TRAFFIC_SAVE_SCENE_MISMATCH"}
        self.requested_at = rollback_slots._now()
        return super().save(params)

    def load(self, params):
        if (self.instigator != CANARY or params.get("expectTrafficScene") != f"same-root.{self.generation}"
                or params.get("expectLoadGeneration") != str(self.generation)
                or params.get("expectCheckpointGuid") != (self.files.get(params["slot"]) or {}).get("guid")):
            return 409, {"error": "TRAFFIC_RESTORE_SCENE_OR_ASSET_MISMATCH"}
        return super().load(params)


class SameRootRollbackTests(base.RollbackCase):
    def setUp(self):
        super().setUp()
        self.game = SameRootGame()
        self.test_root = locks.traffic_root(self.lock_path)
        snapshots = self.test_root / "snapshot"
        snapshots.mkdir(parents=True)
        (snapshots / "raw_trial.json").write_text(json.dumps({
            "save_id": base.SAVE_ID, "run_id": "run", "revision": 7, "synthetic": False,
            "state": {"cityName": self.game.city_name, "session": {"sessionGuid": self.game.city}},
        }), encoding="utf-8")
        self.order = self.test_root / "order.json"
        self.order.write_text(json.dumps({
            "save_id": base.SAVE_ID, "run_id": "run", "wo_id": "WO-12", "synthetic": False, "revision": 7,
            "steps": [{"route": "/build/traffic/lanes", "expect": {"kind": "traffic_control", "isolated_test": True}}],
            "construction_snapshot": {"traffic_runtime_profile": TEST_PROFILE, "traffic_isolation_mode": SAME_ROOT,
                                      "traffic_scene": "same-root.1",
                                      "scene": [self.game.city, CANARY, self.game.generation, self.game.loaded_frame, 1000]},
        }), encoding="utf-8")

    def scoped(self, command, *args, **kwargs):
        lock = locks.acquire(save_id=base.SAVE_ID, run_id="run", wo_id="WO-12", revision=7, synthetic=False,
                             lock_path=self.lock_path, traffic_test=True)
        try:
            tool = rollback_slots.Rollback(lock["token"], lock_path=self.lock_path, transport=self.game, traffic_test=True)
            return getattr(tool, command)(*args, **kwargs)
        finally:
            locks.release(lock["token"], lock_path=self.lock_path)

    def test_one_lock_and_casefolded_or_extended_traffic_paths_cannot_use_normal_scope(self):
        lock = locks.acquire(save_id=base.SAVE_ID, run_id="run", wo_id="WO-12", revision=7,
                             synthetic=False, lock_path=self.lock_path)
        try:
            with self.assertRaises(locks.LockBusyError):
                locks.acquire(save_id="traffic", run_id="test", wo_id="test", revision=1, synthetic=False,
                              lock_path=self.lock_path, traffic_test=True)
            for target in ("/game/save?name=PRE_TRAFFIC_RESTORE_HOLD.COK.",
                           "/game/save?name=POST-TRAFFIC-R7-F1000-20261228100000000000.cok",
                           "/game/load?slot=PRE_TRAFFIC_SLOT_1.COK.%20"):
                with self.subTest(target=target), self.assertRaises(bridge_guard.BridgePathError):
                    bridge_guard.authorize_request("POST", target, role="builder-ops", lock_token=lock["token"],
                                                   lock_path=self.lock_path, rollback=True)
        finally:
            locks.release(lock["token"], lock_path=self.lock_path)
        self.assertFalse(self.game.files)
        self.assertFalse(self.lock_path.exists())

    def test_two_physical_families_are_not_rotated_or_archived_together(self):
        for name in (*locks.BASELINE_SLOTS, locks.HOLD_SLOT, *locks.PROTECTED_TRAFFIC_SAVES):
            self.game.write_file(name)
        mains = {name: info.copy() for name, info in self.game.files.items()}
        first = self.scoped("save", traffic_order=self.order)
        self.assertEqual(first["slot"], TEST_SLOT, first)
        self.assertEqual(first["checkpoint_guid"], self.game.files[TEST_SLOT]["guid"])
        second = self.scoped("archive", traffic_order=self.order)
        self.assertTrue(second["ok"], second)
        self.assertTrue(second["name"].startswith("post-traffic-"))
        self.assertNotIn("expectCheckpointGuid", self.game.saved_params[-1])
        self.assertFalse(locks.ledger_path(self.lock_path).exists())
        self.assertEqual({name: self.game.files[name] for name in mains}, mains)
        for _ in range(5):
            saved = self.scoped("save", traffic_order=self.order)
            self.assertEqual(saved["code"], "SAVED", saved)
        self.assertEqual(self.game.saved_params[-1]["expectCheckpointGuid"], first["checkpoint_guid"])
        self.assertEqual({name: self.game.files[name] for name in mains}, mains)

    def test_same_checkpoint_guid_in_either_native_format_but_never_invalid_or_other(self):
        job = rollback_slots.Rollback(traffic_test=True)
        state = self.game.get("/state")
        session = state["session"]
        session["trafficSaveCheckpoint"]["sessionGuid"] = uuid.UUID(CITY).hex.upper()
        self.assertEqual(job._traffic_binding(state)["expectSession"], CITY)
        for reference in (None, "", "not-guid", "0" * 32, "0" * 31 + "z", FORMAL):
            with self.subTest(reference=reference):
                session["instigatorGuid"] = reference
                with self.assertRaisesRegex(rollback_slots.Stop, "configured original"):
                    job._traffic_binding(state)
        self.assertEqual(self.game.posts, [])

    def test_normal_scope_and_other_two_native_checkpoints_cannot_begin_test_saves(self):
        original = self.game.instigator
        for checkpoint in (FORMAL, RECOVERY):
            self.game.instigator = checkpoint
            result = self.scoped("save", traffic_order=self.order)
            self.assertEqual(result["code"], "TRAFFIC_BASELINE_SCENE_MISMATCH", result)
        self.game.instigator = original
        ordinary = self.job("save")
        self.assertEqual(ordinary["code"], "TRAFFIC_TEST_SCOPE_ACTIVE", ordinary)
        self.assertFalse(self.game.posts)

    def test_real_z3_records_success_failure_and_already_complete_only_in_test_directory(self):
        root = Path(__file__).resolve().parents[2]
        with patch.object(sys, "path", sys.path[:]):
            cli = runpy.run_path(str(root / "scripts" / "release-tools" / "z3" / "run.py"))
        stage = self.logs / "fake-repo"
        target = json.loads(self.order.read_text(encoding="utf-8"))
        target.update(phase=1, proposal_id="fixture")
        target["steps"] = [{**target["steps"][0], "op_id": key, "state": "pending", "attempts": 0, "result": {}}
                           for key in ("TEST1", "TEST2")]
        self.order.write_text(json.dumps(target), encoding="utf-8")

        def baseline(lease, traffic_order=None):
            return rollback_slots.Rollback(lease, lock_path=self.lock_path, transport=self.game, traffic_test=True).save(
                traffic_order=traffic_order)

        def work(path, lease, slot, op, tia_receipt=None):
            delivered = json.loads(path.read_text(encoding="utf-8"))
            step = next(row for row in delivered["steps"] if row["op_id"] == op)
            step["state"] = "ok" if op == "TEST1" else "unknown"
            step["attempts"] = 1
            path.write_text(json.dumps(delivered), encoding="utf-8")
            return {"code": "PHASE_PARTIAL" if op == "TEST1" else "STEP_UNKNOWN", "sent": 1}

        globals_ = cli["_run"].__globals__
        with patch.dict(globals_, {"ROOT": stage, "_save_baseline": baseline, "_run_step": work}), (
            patch.object(bridge_guard, "DEFAULT_LOCK_PATH", self.lock_path)
        ), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli["_run"](self.order, 1, "TEST1"), 0)
            self.assertEqual(cli["_run"](self.order, 1, "TEST2"), 1)
            self.assertEqual(cli["_run_batch"](self.order, 1, ["TEST1"], None), 0)
        stored = [json.loads(path.read_text(encoding="utf-8")) for path in (self.test_root / "release-tools" / "z3").glob("r1_*.json")]
        self.assertEqual(sorted((row["code"], row["sent"]) for row in stored),
                         [("BATCH_COMPLETE", 0), ("PHASE_PARTIAL", 1), ("STEP_UNKNOWN", 1)])
        self.assertFalse((stage / "logs" / "release-tools" / "z3").exists())
        self.assertFalse(self.lock_path.exists())

    def test_stale_completed_save_cannot_be_laundered_by_new_directory_row(self):
        self.game.older_ack = True
        pending = self.scoped("save", traffic_order=self.order)
        self.assertEqual(pending["code"], "SAVE_PENDING", pending)
        self.assertIsNone(locks.read_ledger(locks.ledger_path(self.lock_path)))
        ledger = locks.read_ledger(locks.ledger_path(self.lock_path, traffic_test=True))
        self.assertEqual(ledger["slots"], {})
        self.assertEqual(ledger["pending"]["slot"], TEST_SLOT)
        self.assertEqual(len(self.game.saved_params), 1)

    def test_restore_saves_only_test_hold_and_swaps_only_isolated_registry_and_metrics(self):
        test_registry = self.test_root / self.registry.name
        test_series = self.test_root / "metrics" / self.series.name
        test_series.parent.mkdir(exist_ok=True)
        snapshot = json.dumps({"save_id": base.SAVE_ID, "run_id": "run", "revision": "7",
                               "synthetic": False, "anchors": {"baseline": 1}}, ensure_ascii=False)
        test_registry.write_text(snapshot, encoding="utf-8")
        test_series.write_bytes(b'old-test-series\n')
        self.registry.write_bytes(b'official-registry')
        self.series.write_bytes(b'official-series')
        saved = self.scoped("save", traffic_order=self.order)
        self.assertEqual(saved["code"], "SAVED", saved)
        test_registry.write_bytes(snapshot.replace("baseline", "edited").encode())
        test_series.write_bytes(b'new-test-series\n')
        self.game.world["frame"] = 1008
        result = self.scoped("restore", TEST_SLOT, execute=True)
        self.assertEqual(result["code"], "RESTORED", result)
        self.assertEqual(result["undo"], locks.TRAFFIC_HOLD_SLOT)
        self.assertEqual(self.loads()[0]["expectCheckpointGuid"], saved["checkpoint_guid"])
        self.assertEqual(json.loads(test_registry.read_text(encoding="utf-8"))["anchors"], {"baseline": 1})
        self.assertEqual(test_series.read_bytes(), b'old-test-series\n')
        self.assertEqual(self.registry.read_bytes(), b'official-registry')
        self.assertEqual(self.series.read_bytes(), b'official-series')
        self.assertFalse(locks.ledger_path(self.lock_path).exists())
