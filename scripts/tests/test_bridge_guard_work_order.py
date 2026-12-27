"""守卫对施工执行器开放的口子：预演路由、持锁回读、错误正文带回，以及划区门禁没有因此走漏。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard as bg  # noqa: E402
from work_order_lock import WorkOrderLock  # noqa: E402

# 第一批真预演对应的原路由，照接口约定抄录，不从被测代码取。
PREVIEWED = ("/build/place", "/build/place/roadside", "/build/place/shoreline", "/build/road", "/build/road/connect",
             "/build/road/replace", "/build/net/replace", "/build/upgrade", "/build/demolish", "/build/zone", "/build/network",
             "/build/district", "/transit/stops/place", "/transit/lines/create", "/transit/routes/create")
# 0.9.0-searoc.7/.8 增加的预演与读写路由，照桥源码的路由表抄录。
PREVIEWED += ("/build/junction", "/build/specialized-area", "/build/building-upgrade", "/build/rebuild",
              "/transit/work-routes/create")
NEW_READS = ("/buildings/net-ports", "/buildings/policies", "/buildings/service-districts", "/buildings/upgrades",
             "/buildings/work-areas", "/city/companies", "/city/dev-tree", "/city/road-condition",
             "/city/road-upgrades", "/city/service-vehicles", "/city/taxes/detail", "/city/telecom",
             "/city/traffic-routes", "/city/water-samples", "/transit/work-routes")
NEW_WRITES = ("/build/building-upgrade", "/build/building-upgrade/remove", "/build/rebuild",
              "/buildings/historical/set", "/buildings/policies/set", "/buildings/service-districts/set",
              "/city/dev-tree/buy", "/city/taxes/detail/set", "/transit/work-routes/create",
              "/transit/work-routes/delete")


class WorkOrderGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lock_path = Path(temp.name) / "work-order.lock"
        self.summary = Path(temp.name) / "audit_summary.json"

    def lock(self) -> WorkOrderLock:
        return WorkOrderLock(owner="builder-ops", save_id="s", run_id="r", wo_id="w", synthetic=False, revision=2,
                             lock_path=self.lock_path)

    def authorize(self, method: str, path: str, token: str | None = None, role: str = "builder-ops", **extra) -> dict:
        return bg.authorize_request(method, path, role=role, lock_token=token, lock_path=self.lock_path, environ={},
                                    audit_summary=self.summary, **extra)

    def denied(self, code: str, *args, **kwargs) -> None:
        with self.assertRaises(bg.BridgeGuardError) as caught:
            self.authorize(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_only_the_listed_previews_exist_and_need_the_lock(self):
        previews = {"/build/preview/" + route.removeprefix("/build/").removeprefix("/") for route in PREVIEWED}
        self.assertEqual({p for p in bg.MUTATING_POST_PATHS if p.startswith("/build/preview")}, previews)
        with self.lock() as lock:
            for path in previews:
                self.assertTrue(self.authorize("POST", path + "?x=1", lock.token)["allowed"])
                self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", "POST", path)
                self.denied("BRIDGE_ROLE_DENIED", "POST", path, lock.token, role="snapshot-analyst")
                self.denied("BRIDGE_METHOD_DENIED", "GET", path, lock.token)
            for path in ("/build/preview/grid", "/build/preview/district/reshape", "/build/preview/building-upgrade/remove",
                         "/build/preview", "/build/preview/zone/x", "/build/preview/terraform"):
                self.denied("BRIDGE_PATH_DENIED", "POST", path, lock.token)
            self.denied("BRIDGE_PATH_INVALID", "POST", "/build/preview/../zone?zone=EU", lock.token)

    def test_candidate_bridge_routes_keep_the_read_and_write_split(self):
        for path in NEW_READS:
            for role in ("snapshot-analyst", "carto-visual-inspector"):
                self.assertTrue(self.authorize("GET", path, role=role)["allowed"])
        with self.lock() as lock:
            for path in NEW_WRITES:
                self.assertTrue(self.authorize("POST", path, lock.token)["allowed"])
                self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", "POST", path)
                self.denied("BRIDGE_ROLE_DENIED", "POST", path, lock.token, role="snapshot-analyst")
                self.denied("BRIDGE_ROLE_DENIED", "GET", path, role="road-network-agent")
                self.denied("BRIDGE_METHOD_DENIED", "GET", path, role="snapshot-analyst")
            for path in NEW_READS:
                self.denied("BRIDGE_PATH_DENIED", "POST", path, lock.token)
            for path in ("/buildings/policies/set/x", "/city/dev-tree/sell", "/buildings"):
                self.denied("BRIDGE_PATH_DENIED", "POST", path, lock.token)
                self.denied("BRIDGE_PATH_DENIED", "GET", path, lock.token)

    def test_preview_zoning_is_open_but_real_zoning_still_needs_the_audit(self):
        with self.lock() as lock:
            self.assertTrue(self.authorize("POST", "/build/preview/zone?zone=EU&x1=0", lock.token)["allowed"])
            self.denied("BRIDGE_BUILD_SCOPE", "POST", "/build/zone?zone=EU&x1=0", lock.token)
            self.denied("BRIDGE_BUILD_SCOPE", "POST", "/build/zone?Zone=EU", lock.token)
            audit = {"save_id": "s", "revision": 2, "synthetic": False, "build_allowed": True, "build_scope": "NORMAL"}
            self.summary.write_text(json.dumps(audit), encoding="utf-8")
            self.assertTrue(self.authorize("POST", "/build/zone?zone=EU", lock.token)["allowed"])
            self.denied("BRIDGE_ZONE_SCOPE", "POST",
                        "/build/zone?zone=EU&ApprovedDefinitionBaseline=" + "a" * 64, lock.token)

    def dezone_context(self, lock, *, build_allowed=True):
        import definition_evidence as definitions
        import plan_executor as pe

        self.enterContext(patch.object(bg, "DEFAULT_LOCK_PATH", self.lock_path))
        self.enterContext(patch.object(bg.work_order_lock, "DEFAULT_AUDIT_SUMMARY", self.summary))
        self.enterContext(patch.object(pe, "_check_order", return_value=({}, {})))
        audit = {"save_id": "s", "run_id": "r", "revision": 2, "synthetic": False,
                 "audit_scope": "full", "build_scope": "NORMAL", "build_allowed": build_allowed}
        self.summary.write_text(json.dumps(audit), encoding="utf-8")
        approval = self.summary.with_name("official.approval.json")
        approval.write_text("{}", encoding="utf-8")
        step = {"op_id": "DZ1", "source": "DZ1", "route": "/build/zone", "state": "sent",
                "params": {"zone": "None", "x1": 0, "z1": 0, "x2": 32, "z2": 32},
                "expect": {"kind": "dezone", "rect": [0, 0, 32, 32], "from": ["EU Residential Low"]},
                "resolve": {"kind": "dezone"}, "result": {}}
        order = {"save_id": "s", "run_id": "r", "wo_id": "w", "revision": 2, "synthetic": False,
                 "plan_sha256": "d" * 64, "proposal_id": "accepted", "approval": str(approval), "steps": [step]}
        scene = {"sessionGuid": "dezone-session", "loadGeneration": 4, "frameIndex": 100,
                 "editsSinceCheckpoint": 3, "instigatorGuid": "load-1", "loadedFrameIndex": 1}
        baseline = {**definitions.scene_stamp(scene), "count": 2088, "sha256": "a" * 64, "definitionsSha256": "b" * 64,
                    "isolation": definitions.STABLE_ISOLATION}
        grid = {"cellSize": 8, "count": 2, "zones": ["EU Residential Low", "EU Commercial Low"],
                "cells": [[4, 4, 0, 0], [12, 12, 0, 0]]}

        def read(path):
            if path == "/state":
                return {"cityLoaded": True, "isLoading": False, "session": scene,
                        "simulation": {"frameIndex": scene["frameIndex"], "paused": True,
                                       "selectedSpeed": 0, "effectiveSpeed": 0}}
            self.assertEqual(path, "/city/zoning/cells")
            return grid

        def dispatch(params):
            return bg._isolated_zone_dispatch(lock.token, order, step, params, baseline=baseline, summary=audit, read=read)

        return order, step, baseline, scene, grid, read, dispatch

    def test_dezone_uses_the_exact_approved_geometry_and_archives_one_apply(self):
        import zoning_pilot as zp

        with self.lock() as lock:
            order, step, baseline, scene, grid, read, dispatch = self.dezone_context(lock)
            params = {**step["params"], bg.ZONE_DEFINITION_PARAM: baseline["sha256"]}
            target = "/build/zone?" + urlencode(params)
            native = {"applied": True, "zoned": True, "dezone": True, "zone": "Native Internal Zone Prefab", "errorsIgnored": False,
                      "changedCellCount": 2, "corners": [{"x": x, "z": z} for x, z in ((0, 0), (0, 32), (32, 0), (32, 32))],
                      "definitionScope": {"schemaVersion": 1, "status": "PRESERVED", "baselineUnchanged": True,
                                         "activeUpdatedBefore": 0, "activeUpdatedAfter": 0, "ownedRemaining": 0,
                                         "isolation": baseline["isolation"], "before": baseline, "after": baseline}}
            transport = Mock(return_value={"status": 200, "body": json.dumps(native)})
            with dispatch(params):
                bg.guarded_request("POST", target, role="builder-ops", lock_token=lock.token, transport=transport)
                with self.assertRaises(bg.BridgeLockError):
                    bg.guarded_request("POST", target, role="builder-ops", lock_token=lock.token, transport=transport)
            self.assertEqual(transport.call_count, 1)
            path = zp.isolated_zone_attempt_path(self.lock_path, order, step)
            self.assertEqual(zp.read_attempt(path)["dezone_cells"]["possibleCells"], 2)
            step["state"] = "ok"  # The executor has independently verified the whole cleared rectangle.
            scene["editsSinceCheckpoint"] += 1
            current = {**baseline, "editsSinceCheckpoint": scene["editsSinceCheckpoint"], "sha256": "c" * 64}
            step["result"].update(isolated_zone_dispatch=True, placement_definition_baseline=baseline,
                                  placement_definition_readback={"definition_scope": baseline, "tools_baseline": current,
                                                                 "scene": current},
                                  sent_frame=baseline["frameIndex"], sent_revision=2,
                                  response={"status": 200, "body": native})
            native["changedCellCount"] = 3
            self.assertFalse(bg.complete_isolated_zone(order, step, read=read))
            self.assertTrue(path.is_file())
            native["changedCellCount"] = 2
            self.assertTrue(bg.complete_isolated_zone(order, step, read=read))
            self.assertFalse(path.exists())
            self.assertTrue(zp.isolated_zone_resolved_path(path).is_file())

    def test_dezone_rechecks_foreign_zone_and_occupied_cells_right_before_transport(self):
        import zoning_pilot as zp

        with self.lock() as lock:
            order, step, baseline, _scene, grid, _read, dispatch = self.dezone_context(lock)
            params = {**step["params"], bg.ZONE_DEFINITION_PARAM: baseline["sha256"]}
            target = "/build/zone?" + urlencode(params)
            transport = Mock()
            for cell, code in (([4, 4, 1, 0], "DEZONE_MISMATCH"), ([4, 4, 0, 1], "NEEDS_APPROVAL")):
                grid["cells"][0] = [4, 4, 0, 0]
                with self.subTest(cell=cell), dispatch(params), self.assertRaises(bg.BridgeLockError) as caught:
                    grid["cells"][0] = cell
                    bg.guarded_request("POST", target, role="builder-ops", lock_token=lock.token, transport=transport)
                self.assertEqual(caught.exception.code, code)
                self.assertFalse(zp.isolated_zone_attempt_path(self.lock_path, order, step).exists())
            transport.assert_not_called()
            for modified in ({**params, "zone": "EU Residential Low"}, {**params, "allowDemolish": True},
                             {**params, "x2": 64}, {**params, "dezone": True}):
                with self.subTest(modified=modified), self.assertRaises(bg.BridgeLockError):
                    with dispatch(modified):
                        self.fail("the guard must not enter a modified dezone dispatch")

    def test_dezone_rounded_boundary_refuses_same_count_foreign_zone(self):
        import zoning_pilot as zp

        with self.lock() as lock:
            order, step, baseline, _scene, grid, _read, dispatch = self.dezone_context(lock)
            step["expect"]["rect"] = [0.2, 0, 16.4, 32]
            step["params"].update(x1=0.2, x2=16.4)
            params = {**step["params"], bg.ZONE_DEFINITION_PARAM: baseline["sha256"]}
            target = "/build/zone?" + urlencode(params)
            transport = Mock(return_value={"status": 200, "body": "{}"})
            # A real x=0.3 can report x=0; x=16.45 can report x=16.
            # The nominal integer-in-rectangle row count stays two in both variants.
            grid.update(count=3, cells=[[0, 4, 1, 0], [8, 4, 0, 0], [16, 4, 0, 0]])
            with dispatch(params), self.assertRaises(bg.BridgeLockError) as caught:
                bg.guarded_request("POST", target, role="builder-ops", lock_token=lock.token, transport=transport)
            self.assertEqual(caught.exception.code, "DEZONE_MISMATCH")
            transport.assert_not_called()
            grid["cells"][0][2] = 0
            with dispatch(params):
                bg.guarded_request("POST", target, role="builder-ops", lock_token=lock.token, transport=transport)
            self.assertEqual(transport.call_count, 1)
            path = zp.isolated_zone_attempt_path(self.lock_path, order, step)
            cells = zp.read_attempt(path)["dezone_cells"]
            self.assertEqual((cells["certainCells"], cells["possibleCells"], cells["from"]), (1, 3, ["EU Residential Low"]))

    def test_dezone_definition_scope_cannot_use_a_local_red_audit_exception(self):
        with self.lock() as lock:
            _order, step, baseline, _scene, _grid, _read, dispatch = self.dezone_context(lock, build_allowed=False)
            params = {**step["params"], bg.ZONE_DEFINITION_PARAM: baseline["sha256"]}
            with self.assertRaises(bg.BridgeLockError) as caught:
                with dispatch(params):
                    self.fail("ordinary approved dezone cannot borrow a red audit exception")
            self.assertEqual(caught.exception.code, "BRIDGE_BUILD_SCOPE")

    def ledger(self, pending=None, floor: int = 0) -> None:
        path = self.lock_path.parent / "rollback" / "ledger.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"cities": {"s|false": {"session_guid": "g", "revision_floor": floor}}, "slots": {},
                                    "pending": pending, "history": []}), encoding="utf-8")

    def test_loading_and_baseline_slots_belong_to_the_rollback_script(self):
        managed = ["/game/load?slot=pre_wo_slot_1", "/game/load?saveId=x", *(f"/game/save?{query}" for query in (
            "name=pre_wo_slot_1", "name=pre_wo_slot_5", "name=pre_restore_hold", "Name=pre_wo_slot_1", "name=PRE_WO_Slot_1",
            "name=pre_wo_slot_1.", "name=pre_wo_slot_1+", "name=x%2Fpre_wo_slot_1", "name=mine&name=pre_wo_slot_2"))]
        ordinary = ["/game/save", "/game/save?name=mine", "/game/save?name=pre_wo_slot_6", "/build/road?x=1"]
        with self.lock() as lock:
            for path in managed:
                with self.subTest(path):
                    self.denied("BRIDGE_ROLLBACK_ONLY", "POST", path, lock.token)
                    self.assertTrue(self.authorize("POST", path, lock.token, rollback=True)["allowed"])
                    self.denied("BRIDGE_ROLE_DENIED", "POST", path, lock.token, role="snapshot-analyst", rollback=True)
            for path in ordinary:
                with self.subTest(path):
                    self.assertTrue(self.authorize("POST", path, lock.token)["allowed"])
                    self.denied("BRIDGE_ROLLBACK_ONLY", "POST", path, lock.token, rollback=True)
            for rollback in (False, True):
                self.denied("BRIDGE_PATH_DENIED", "POST", "/game/new?mapId=1", lock.token, rollback=rollback)
        for path in managed[0], "/game/new?mapId=1":
            with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):  # 命令行没有这个参数
                bg.main(["--role", "builder-ops", "--method", "POST", "--path", path, "--rollback"])

    def test_writes_stop_while_a_rollback_is_unsettled_or_the_lock_is_from_an_abandoned_timeline(self):
        writes = ("/build/road?x=1", "/build/preview/road?x=1", "/game/save?name=mine", "/sim/run?hours=1")
        with self.lock() as lock:
            for name, ledger, allowed in (("没有台账", None, True), ("没有未定的操作", {}, True), ("号正好够", {"floor": 2}, True),
                                          ("号太旧", {"floor": 3}, False),
                                          ("未定的操作缺字段", {"pending": {}}, False),
                                          ("读档未定", {"pending": {"kind": "restore", "slot": "pre_wo_slot_1"}}, False)):
                if ledger is not None:
                    self.ledger(**ledger)
                for path in writes:
                    with self.subTest(name, path=path):
                        if allowed:
                            self.assertTrue(self.authorize("POST", path, lock.token)["allowed"])
                        else:
                            self.denied("BRIDGE_ROLLBACK_BLOCKED", "POST", path, lock.token)
                self.assertTrue(self.authorize("GET", "/state", lock.token)["allowed"])
            self.denied("BRIDGE_ROLLBACK_BLOCKED", "POST", bg.TERRAFORM_CANDIDATE_PATH, lock.token, terraform_candidate=True)

    def test_encoded_slash_is_data_in_the_query_but_never_in_the_path(self):
        with self.lock() as lock:
            for query in ("name=M1%2FM2", "name=M1%5cM2", "name=..%2f..%2Fbuild%2Fzone", "a=1&name=%2F%2F?x"):
                allowed = self.authorize("POST", "/transit/lines/create?" + query, lock.token)
                self.assertEqual((allowed["route"], allowed["path"]), ("/transit/lines/create", "/transit/lines/create?" + query))
            for target in ("/transit%2Flines/create?name=a", "/transit/lines%2f..%2fcreate", "/build%5Czone?x=1",
                           "/transit/lines/create%3Fname=a%2Fb", "/transit/lines/../../build/zone?a=%2F",
                           "/transit/lines/%2e%2e/create?a=%2F", "//host/transit/lines/create?a=%2F",
                           "/transit/lines/create?name=a%00", "/transit/lines/create?name=a%0D", "/transit/lines/create?name=a%0a",
                           "/transit/lines/create?name=a\\b", "/transit/lines/create#%2F"):
                with self.subTest(target=target), self.assertRaises(bg.BridgePathError):
                    self.authorize("POST", target, lock.token)
            # 双重编码在路径里解不出斜杠，仍不在白名单内；划区门禁也不受查询串里的斜杠影响。
            self.denied("BRIDGE_PATH_DENIED", "POST", "/transit%252Flines/create", lock.token)
            self.denied("BRIDGE_BUILD_SCOPE", "POST", "/build/zone?note=%2F&zone=EU", lock.token)

    def test_builder_reads_only_with_its_own_lock(self):
        self.denied("BRIDGE_ROLE_DENIED", "GET", "/city/road-graph")
        self.denied("BRIDGE_LOCK_NOT_HELD", "GET", "/city/road-graph", "stale-token")
        with self.lock() as lock:
            self.assertEqual(self.authorize("GET", "/city/road-graph?x=0", lock.token)["authorization"], "builder_locked_get")
            self.denied("BRIDGE_ROLE_DENIED", "GET", "/city/road-graph")
            self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", "GET", "/city/road-graph", "")
            self.denied("BRIDGE_LOCK_TOKEN_MISMATCH", "GET", "/city/road-graph", "wrong")
            self.denied("BRIDGE_METHOD_DENIED", "GET", "/build/zone", lock.token)
            for role in ("road-network-agent", "redteam-auditor"):
                self.denied("BRIDGE_ROLE_DENIED", "GET", "/city/road-graph", lock.token, role=role)
        self.assertTrue(self.authorize("GET", "/city/outside-connections", role="snapshot-analyst")["allowed"])

    def test_error_body_comes_back_only_on_request(self):
        def opener(*_):
            refusal = io.BytesIO(b'{"error":"would_demolish"}')
            return Mock(open=Mock(side_effect=urllib.error.HTTPError("u", 409, "Conflict", {}, refusal)))

        with self.lock() as lock, patch.object(bg.urllib.request, "build_opener", opener):
            send = dict(role="builder-ops", lock_token=lock.token, lock_path=self.lock_path, environ={})
            with self.assertRaises(bg.BridgeTransportError) as caught:
                bg.guarded_request("POST", "/build/road/connect", **send)
            self.assertEqual((caught.exception.code, str(caught.exception)), ("BRIDGE_HTTP_ERROR", "bridge returned HTTP 409"))
            reply = bg.guarded_request("POST", "/build/road/connect", return_http_error=True, **send)
        self.assertEqual((reply["status"], reply["body"]), (409, '{"error":"would_demolish"}'))


if __name__ == "__main__":
    unittest.main()
