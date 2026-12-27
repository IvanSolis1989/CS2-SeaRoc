"""离线检查 verify 的同帧分区读数、旧分类和大工单请求量。"""

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plan_executor as pe  # noqa: E402
import rollback_steps  # noqa: E402


READ_ROLE = "snapshot-analyst"
ZONE_PATH = "/city/zoning/cells"
NAMES = ["EU Residential Low", "EU Commercial Low"]


class FakeBridge:
    def __init__(self, data: dict, *, legacy: bool = False) -> None:
        self.world = {"cityLoaded": True, "isLoading": False, "cityName": "合成测试城",
                      "simulation": {"paused": True, "frameIndex": 21730284}}
        if not legacy:
            self.world["session"] = {"sessionGuid": "town-a", "loadGeneration": 5, "instigatorGuid": "slot-a",
                                     "loadedFrameIndex": 21730284, "editsSinceCheckpoint": 0}
        self.data, self.code = data, 200
        self.extra: dict[str, dict] = {}
        self.routes: list[str] = []
        self.state_reads = 0
        self.change = lambda _world, _count: None

    def __call__(self, *, method: str, url: str, **_) -> dict:
        path = urlsplit(url).path
        self.routes.append(path)
        if method != "GET":
            raise AssertionError(f"verify 发了写请求 {method} {path}")
        if path == "/state":
            self.state_reads += 1
            self.change(self.world, self.state_reads)
            return {"status": 200, "body": deepcopy(self.world)}
        if path == ZONE_PATH:
            return {"status": self.code, "body": self.data}
        if path in self.extra:
            return {"status": 200, "body": self.extra[path]}
        raise AssertionError(f"意外的桥请求 {path}")


def zone(op: str, rect: list[int], *, state: str = "ok") -> dict:
    return {"work": "zone", "route": "/build/zone", "op_id": op, "state": state, "result": {},
            "expect": {"kind": "zone", "rect": rect, "zone": NAMES[0].casefold()}}


def order_for(steps: list[dict], file: Path) -> dict:
    return {"wo_id": "verify-test-p111", "proposal_id": "verify-test", "phase": 111, "city_name": "合成测试城",
            "plan": str(file), "save_id": "verify-test", "run_id": "visit", "synthetic": True, "revision": 110,
            "steps": steps, "neighbours": [], "orphaned": [], "joints": {}}


def large_fixture(file: Path) -> tuple[dict, FakeBridge]:
    steps, cells = [], []
    for index in range(604):
        x = index % 40 * 40
        z = index // 40 * 40
        steps.append(zone(f"Z{index:03}", [x, z, x + 16, z + 8], state="ok" if index < 66 else "pending"))
        cells.append([x + 4, z + 4, -1 if index < 66 or index % 3 == 0 else 0, 0])
        cells.append([x + 12, z + 4, 1 if index < 66 or index % 3 != 1 else 0, 0])
    cells += [[index % 712 * 8, -8 - index // 712 * 8, -1, 0] for index in range(406071 - len(cells))]
    for kind, route in (("checkpoint", None), ("sim", "/sim/run")):
        steps.append({"op_id": kind, "expect": {"kind": kind}, "route": route, "state": "pending", "result": {}})
    return order_for(steps, file), FakeBridge({"zones": list(NAMES), "count": len(cells), "cells": cells})


class VerifyGridTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.plan = self.folder / "plans" / "verify.json"
        lock = mock.patch.object(pe.bridge_guard, "DEFAULT_LOCK_PATH", self.folder / "work-order.lock")
        lock.start()
        self.addCleanup(lock.stop)
        self.order = order_for([zone("Z", [0, 0, 8, 8])], self.plan)
        self.bridge = FakeBridge({"zones": list(NAMES), "count": 1, "cells": [[4, 4, -1, 0]]})

    def verify(self, *, progress=None, include=None):
        return pe.verify(self.order, role=READ_ROLE, transport=self.bridge, progress=progress, include=include)

    def test_indexed_verdicts_match_fresh_per_box_readback(self) -> None:
        self.order["steps"] = [zone("built", [-72, -8, -56, 0]), zone("deviated", [0, 0, 16, 8]), zone("missing", [16, 0, 24, 8]),
                               {"work": "zone", "op_id": "partial dezone", "source": "D", "route": "/build/zone", "state": "ok",
                                "result": {}, "expect": {"kind": "dezone", "rect": [24, 0, 40, 8]}}]
        self.order["orphaned"] = [zone("obsolete", [-72, -8, -56, 0])]
        cells = [[-68, -4, 0, 1], [-60, -4, 1, 1], [-58, -4, 1, 0], [4, 4, 0, 0], [12, 4, 1, 0],
                 [20, 4, -1, 0], [28, 4, 0, 0], [36, 4, -1, 0]]
        self.bridge.data.update(cells=cells, count=len(cells))
        steps = self.order["steps"]
        with mock.patch.object(pe.city_plan, "load_plan", return_value={"dezones": [{"id": "D", "phase": 111}]}):
            old = pe._verify_site(pe._Site(pe._Bridge(READ_ROLE, None, self.bridge), self.order), self.order, steps, None)
            self.assertEqual(self.bridge.routes, [ZONE_PATH] * 5)
            self.bridge.routes.clear()
            actual = self.verify()
        verification = actual.pop("verification")
        self.assertEqual(actual, old)
        self.assertEqual((actual["built"], actual["deviated"], actual["recorded_ok_but_missing"], actual["orphaned"]),
                         (["built"], ["deviated", "partial dezone"], ["missing"], ["obsolete"]))
        self.assertEqual(self.bridge.routes, ["/state", ZONE_PATH, "/state", "/state"])
        stats = verification["zoning_grid"]
        self.assertEqual((stats["status"], stats["checked"], stats["total"], stats["cells"], stats["reads"], stats["state_reads"]),
                         ("verified", 5, 5, len(cells), 1, 3))
        self.assertEqual(stats["before"], stats["after"])
        self.assertEqual(stats["before"], stats["final"])
        want = hashlib.sha256(json.dumps(self.order, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(verification["work_order"]["sha256"], want)
        self.assertIsNotNone(datetime.fromisoformat(verification["checked_at"]).utcoffset())

    def test_frame_load_generation_guid_and_paused_edits_can_invalidate_the_result(self) -> None:
        cases = ((2, "simulation", "frameIndex", 21730285, "frame"),
                 (2, "session", "loadGeneration", 6, "load_generation"),
                 (2, "session", "sessionGuid", "town-b", "session_guid"),
                 (3, "session", "editsSinceCheckpoint", 1, "edits_since_checkpoint"),
                 (3, "simulation", "paused", False, "paused"))
        for at, section, field, value, name in cases:
            with self.subTest(field=field):
                self.bridge = FakeBridge(self.bridge.data)

                def change(world, request):
                    if request == at:
                        world[section][field] = value

                self.bridge.change = change
                actual = self.verify()
                stats = actual["verification"]["zoning_grid"]
                self.assertEqual((actual["code"], stats["status"], stats["reads"]), ("VERIFY_STATE_CHANGED", "unverifiable", 1))
                self.assertEqual((actual["unverifiable"], actual["missing"], actual["recorded_ok_but_missing"]), (["Z"], [], []))
                self.assertEqual(actual["reason"]["changed"], [name])
                self.assertEqual(stats["after" if at == 2 else "final"][name], value)
                self.assertNotEqual(stats["before"][name], value)

    def test_old_bridge_evidence_is_limited_and_session_appearing_invalidates_it(self) -> None:
        self.bridge = FakeBridge(self.bridge.data, legacy=True)
        actual = self.verify()
        self.assertEqual(actual["recorded_ok_but_missing"], ["Z"])
        self.assertEqual(actual["verification"]["zoning_grid"]["status"], "legacy_city_name_and_frame")
        self.bridge.state_reads = 0

        def change(world, request):
            if request == 2:
                world["session"] = {"sessionGuid": "town-a", "loadGeneration": 5}

        self.bridge.change = change
        actual = self.verify()
        self.assertEqual((actual["code"], actual["unverifiable"], actual["recorded_ok_but_missing"]), ("VERIFY_STATE_CHANGED", ["Z"], []))

    def test_unpaused_or_malformed_session_never_fetches_the_grid(self) -> None:
        self.bridge.world["simulation"]["paused"] = False
        self.assertEqual(self.verify()["code"], "VERIFY_PAUSED_FRAME_REQUIRED")
        self.bridge.world["simulation"]["paused"] = True
        del self.bridge.world["session"]["loadGeneration"]
        self.assertEqual(self.verify()["code"], "VERIFY_SESSION_UNAVAILABLE")
        self.assertEqual(self.bridge.routes, ["/state", "/state"])

    def test_mismatched_registered_city_never_fetches_the_grid(self) -> None:
        ledger_file = pe.work_order_lock.ledger_path(pe.bridge_guard.DEFAULT_LOCK_PATH)
        ledger_file.parent.mkdir()
        ledger_file.write_text(json.dumps({"cities": {"verify-test|true": {"revision_floor": 112, "session_guid": "town-b"}},
                                           "slots": {}, "history": [], "pending": None}), encoding="utf-8")
        actual = self.verify()
        self.assertEqual((actual["code"], actual["recorded_ok_but_missing"], self.bridge.routes), ("CITY_MISMATCH", [], ["/state"]))

    def test_failed_or_truncated_read_is_unverifiable_but_proven_empty_is_missing(self) -> None:
        for data, code, expected in (({"error": "busy"}, 503, "BRIDGE_READ_FAILED"), ({}, 200, "VERIFY_GRID_UNAVAILABLE"),
                                     ({"zones": [], "cells": []}, 200, "VERIFY_GRID_UNAVAILABLE"),
                                     ({"zones": [], "cells": [], "count": 1}, 200, "VERIFY_GRID_UNAVAILABLE"),
                                     ({"zones": [], "cells": [[4, 4, 1, 0]], "count": 1}, 200, "VERIFY_GRID_UNAVAILABLE")):
            with self.subTest(data=data, code=code):
                self.bridge = FakeBridge(data)
                self.bridge.code = code
                actual = self.verify()
                self.assertEqual((actual["code"], actual["missing"], actual["recorded_ok_but_missing"], actual["unverifiable"]),
                                 (expected, [], [], ["Z"]))
                self.assertEqual(actual["verification"]["zoning_grid"]["reads"], 1)
        self.bridge = FakeBridge({"zones": [], "cells": [], "count": 0})
        self.assertEqual(self.verify()["recorded_ok_but_missing"], ["Z"])

    def test_one_read_for_606_steps_and_406071_cells(self) -> None:
        self.order, self.bridge = large_fixture(self.plan)
        progress = []
        actual = self.verify(progress=lambda done, total: progress.append((done, total)))
        stats = actual["verification"]["zoning_grid"]
        self.assertEqual((len(self.order["steps"]), stats["checked"], stats["total"], stats["cells"]), (606, 604, 604, 406071))
        self.assertEqual((stats["reads"], self.bridge.routes.count(ZONE_PATH), stats["state_reads"]), (1, 1, 3))
        self.assertEqual(actual["recorded_ok_but_missing"], [f"Z{index:03}" for index in range(66)])
        self.assertEqual(progress, [(count, 604) for count in (*range(0, 601, 50), 604)])
        self.assertGreaterEqual(stats["elapsed_seconds"], stats["read_seconds"])

    def test_live_single_box_reads_again_after_a_change(self) -> None:
        site = pe._Site(pe._Bridge(READ_ROLE, None, self.bridge), self.order)
        step = self.order["steps"][0]
        self.assertEqual(site.find(step), "missing")
        self.bridge.data["cells"][0][2] = 0
        self.assertEqual(site.find(step), "built")
        self.assertEqual(self.bridge.routes, [ZONE_PATH, ZONE_PATH])

    def test_mixed_work_order_evidence_matches_the_original_rollback_record(self) -> None:
        self.order["steps"].append({"op_id": "school", "work": "education", "route": "/build/place", "state": "ok", "attempts": 1,
                                    "result": {"sent_frame": 21730284},
                                    "expect": {"kind": "building", "prefab": "School", "at": [80, 88]}})
        self.order["steps"][0]["attempts"] = 1
        school = {"entity": {"index": 3, "version": 1}, "prefab": "School", "position": {"x": 81, "z": 89}}
        self.bridge.extra = {"/city/buildings/near": {"buildings": [school]}, "/city/notifications": {"notifications": []},
                             "/city/facts": {},
                             "/entity/inspect": {**school, "flags": ["building"]}}
        wo_file = self.folder / f"{self.order['wo_id']}.json"
        wo_file.write_text(json.dumps(self.order, ensure_ascii=False), encoding="utf-8")
        initial = {"save_id": "verify-test", "synthetic": True, "revision": 110, "frame": 21730284,
                   "saved_at": "2026-12-26T10:47:34.1234567+09:00"}
        event = {"slot": "pre_wo_slot_5", "new_revision": 112, "started_at": "2026-12-26T11:49:00+09:00",
                 "at": "2026-12-26T11:49:09.123456+09:00", "from_frame": 21730284, "lock": initial, "checkpoint": initial,
                 "loaded": {"session_guid": "town-a", "load_generation": 5, "instigator_guid": "slot-a", "loaded_frame": 21730284}}
        report = rollback_steps.collect(self.folder, event, [])
        actual = self.verify()
        self.assertEqual(actual["built"], ["school"])
        self.assertEqual(self.order["steps"][1]["result"]["placed_at"], [81, 89])
        rollback_steps.apply_verification(report, actual)
        saved = report["work_orders"][0]["steps"]
        self.assertEqual([(item["op_id"], item["site_status"]) for item in saved], [("Z", "MISSING_ON_SITE"), ("school", "NOT_CHECKED")])

    def test_mixed_work_order_keeps_school_unverifiable_when_inspect_identity_is_incomplete(self) -> None:
        school_step = {"op_id": "school", "work": "education", "route": "/build/place", "state": "ok", "attempts": 1,
                       "result": {"sent_frame": 21730284},
                       "expect": {"kind": "building", "prefab": "School", "at": [80, 88]}}
        school = {"entity": {"index": 3, "version": 1}, "prefab": "School", "position": {"x": 81, "z": 89}}
        cases = (
            ("different entity version", {**school, "entity": {"index": 3, "version": 2}, "flags": ["building"]}),
            ("missing native flags", school),
        )
        for label, inspect in cases:
            with self.subTest(label=label):
                self.order["steps"].append(deepcopy(school_step))
                self.bridge.extra = {"/city/buildings/near": {"buildings": [school]},
                                     "/city/notifications": {"notifications": []},
                                     "/entity/inspect": inspect}

                actual = self.verify()

                self.assertEqual(actual["built"], [])
                self.assertEqual(actual["unverifiable"], ["school"])
                self.assertNotIn("school", actual["deviated"])
                self.assertEqual(actual["facility_states"]["school"]["state"], "unknown")
                self.assertIn("/entity/inspect", self.bridge.routes)
                self.order["steps"].pop()

    def test_cli_progress_is_stderr_and_result_stays_machine_readable(self) -> None:
        work_order = self.folder / "order.json"
        work_order.write_text(json.dumps(self.order), encoding="utf-8")
        stdout, stderr = io.StringIO(), io.StringIO()
        request = pe.bridge_guard.guarded_request

        def fake_request(*args, **kwargs):
            return request(*args, **{**kwargs, "transport": self.bridge})

        with mock.patch.object(pe.bridge_guard, "guarded_request", side_effect=fake_request):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                self.assertEqual(pe.main(["verify", "--wo", str(work_order), "--role", READ_ROLE]), 2)
        self.assertEqual(json.loads(stdout.getvalue())["recorded_ok_but_missing"], ["Z"])
        self.assertEqual(stderr.getvalue().splitlines(), ["分区核对 0/1 框", "分区核对 1/1 框"])


if __name__ == "__main__":
    unittest.main()
