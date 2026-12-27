import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import order_scope as scope
import plan_executor as pe
from test_plan_executor import ExecutorCase, FakeCity


WHO = {"save_id": "acceptance", "run_id": "current", "synthetic": False, "revision": 9}


def full():
    return {**WHO, "pipeline_ok": True, "identity_ok": True, "coverage_complete": True,
            "health_evaluated": True, "city_health_ok": True, "manual_clearance_ok": True,
            "needs_user_confirmation": False, "tia_admission_denied": False, "geometry_manual_review_required": False,
            "mode": "unlimited", "audit_scope": "full", "build_scope": "NORMAL", "health_blockers": [],
            "build_allowed": False, "build_blockers": [scope.BLIND, scope.ABNORMAL],
            "steps": {"city_systems": {"status": "OK", "ok": True}},
            "observability": [{"metric": "water_intake_sewage_flow", "status": scope.BLIND},
                              {"metric": "nonrenewable_remaining_depletion", "status": scope.BLIND},
                              {"metric": scope.TRAFFIC, "status": "MANUAL_ABNORMAL", "confirmed_by": "snapshot_reading"}]}


def entity(index, version=1):
    return {"index": index, "version": version}


def road(index, start, end):
    return {"road": entity(index), "startNode": start, "endNode": end}


def traffic_fixture(summary, alarm_index):
    snapshot = {"road_graph": {"roads": [road(100, 1, 2), road(101, 2, 3), road(102, 3, 4)],
                               "junctions": [{"node": entity(index)} for index in range(1, 5)]},
                "traffic": {"bottlenecks": {"count": 1, "items": [{"owner": entity(alarm_index)}]}},
                "vehicles": {"queueHeads": [], "deadlocks": {"count": 0, "items": []}},
                "state": {"session": {"sessionGuid": "native-id", "loadGeneration": 2, "loadedFrameIndex": 1},
                          "simulation": {"frameIndex": 158}}}
    summary.update(traffic_history={"acceptance|live": [{"frame": 158, "load": ["native-id", 2],
                   "jammed": [{"kind": "road", "entity": entity(alarm_index)}]}]},
                   traffic_readings={"bottlenecks": 1, "low_flow_queues": 0, "deadlocks": 0})
    return snapshot, {"route_nodes": [1, 2]}, {"frame": 158, "identity": {"sessionGuid": "native-id", "loadGeneration": 2}}


class ScopedAuditTests(unittest.TestCase):
    def test_preserves_full_verdict_and_fails_closed_for_other_reasons(self):
        summary = full()
        before = copy.deepcopy(summary)
        report = scope._assessment(summary, WHO)
        self.assertEqual(report["retained_system_audits"], {"water_intake_sewage_flow": "city_systems"})
        self.assertEqual(report["independent_metrics"], ["nonrenewable_remaining_depletion"])
        self.assertEqual(summary, before)
        self.assertTrue(scope.zone_candidate(summary, WHO))
        self.assertFalse(scope.zone_candidate(summary, {**WHO, "run_id": "wrong"}))
        for change in ({"city_health_ok": False}, {"coverage_complete": False}, {"tia_admission_denied": True},
                       {"steps": {}}, {"build_blockers": [scope.BLIND, "OTHER"]}):
            with self.subTest(change=change):
                self.assertFalse(scope.zone_candidate({**summary, **change}, WHO))
        summary["observability"][0]["metric"] = "unrecognized_new_blind_spot"
        self.assertFalse(scope.zone_candidate(summary, WHO))

    def test_parallel_traffic_is_separated_by_real_connected_arms_and_version(self):
        summary = full()
        args = traffic_fixture(summary, 102)
        self.assertEqual(scope._separate_traffic(summary, *args), ["102:1"])
        args = traffic_fixture(summary, 101)
        with self.assertRaisesRegex(scope.ScopeRejected, "下游"):
            scope._separate_traffic(summary, *args)
        args = traffic_fixture(summary, 102)
        summary["traffic_history"]["acceptance|live"][0]["jammed"][0]["entity"]["version"] = 2
        with self.assertRaisesRegex(scope.ScopeRejected, "版本化"):
            scope._separate_traffic(summary, *args)
        args = traffic_fixture(summary, 102)
        args[0]["traffic"]["bottlenecks"]["count"] = 2
        with self.assertRaisesRegex(scope.ScopeRejected, "不完整"):
            scope._separate_traffic(summary, *args)

    def test_existing_remote_bottleneck_cannot_hide_a_missing_or_local_low_flow_queue(self):
        summary = full()
        args = traffic_fixture(summary, 102)
        snapshot = args[0]
        summary["traffic_readings"]["low_flow_queues"] = 1
        with self.assertRaisesRegex(scope.ScopeRejected, "复算"):
            scope._separate_traffic(summary, *args)
        local_road = snapshot["road_graph"]["roads"][1]
        local_road["flowPercent"] = 12
        snapshot["vehicles"]["queueHeads"] = [{"location": {"kind": "road", "entity": entity(101)}, "vehiclesQueued": 20}]
        with self.assertRaisesRegex(scope.ScopeRejected, "版本化"):
            scope._separate_traffic(summary, *args)
        summary["traffic_history"]["acceptance|live"][0]["jammed"].append({"kind": "road", "entity": entity(101)})
        with self.assertRaisesRegex(scope.ScopeRejected, "下游"):
            scope._separate_traffic(summary, *args)

    def test_any_native_positive_stops_before_other_reads(self):
        read = Mock(return_value={"area": None, "deadlocks": {"count": 1, "items": [{"native": True}]}})
        with self.assertRaises(scope.ScopeRejected) as err:
            scope._read_checked(read, {})
        self.assertEqual(err.exception.code, "STOP_LINE")
        read.assert_called_once_with("/city/vehicles", limit=1)

    def test_ordinary_allow_still_checks_tia_after_local_audit(self):
        job = pe._Run.__new__(pe._Run)
        job.ask_mayor = Mock()
        job._local_audit_candidate = Mock(return_value=True)
        job.summary = full()
        job.order, job.plan = {"phase": 113}, {"phases": [{"no": 113}]}
        job.receipt = None
        job.tia_waiting = {}
        step = {"source": "P", "expect": {"kind": "building"}, "tia": "hub"}
        with patch.object(pe.city_plan, "high_density_blocks"), patch.object(pe.city_plan, "tia_zones"), \
                patch.object(pe, "_tia_block", return_value=("TIA_DENIED", "missing approval")):
            with self.assertRaises(pe.Halt) as err:
                job.allow(step)
        self.assertEqual(err.exception.code, "TIA_DENIED")

    def test_park_rejects_unproven_native_effects_before_send(self):
        preview = {"preview": True, "applied": False, "verdict": "pass", "errorCount": 0, "willHide": 0,
                   "coverage": {"gameValidated": True}, "unchanged": {"status": "PASS", "changed": []},
                   "willDemolish": {"count": 0, "items": [], "truncated": False},
                   "result": {"modified": 0, "deletedCount": 0, "deleted": [], "deletedTruncated": False}}
        with patch.object(scope, "confirm_park_scene") as check:
            self.assertFalse(scope.finish_park({}, 200, preview, Mock(), []))
            check.assert_called_once()
        for unsuitable in ({**preview, "verdict": "needs_approval"}, {**preview, "willDemolish": {}},
                           {**preview, "willHide": 1}, {**preview, "result": {**preview["result"], "modified": 1}},
                           {**preview, "result": {**preview["result"], "deletedTruncated": True}}):
            with self.subTest(unsuitable=unsuitable), self.assertRaises(scope.ScopeRejected):
                scope.finish_park({}, 200, unsuitable, Mock(), [])
        with patch.object(scope, "confirm_park_scene"):
            overlapping = {**preview, "willDemolish": {"count": 1, "items": [entity(10)], "truncated": False},
                           "verdict": "needs_approval"}
            record = {"kind": "growable", "entity": entity(10)}
            self.assertTrue(scope.finish_park({}, 200, overlapping, Mock(), [record]))
            for invalid in ({**record, "kind": "facility"}, {**record, "entity": entity(10, 2)}):
                with self.subTest(invalid=invalid), self.assertRaises(scope.ScopeRejected):
                    scope.finish_park({}, 200, overlapping, Mock(), [invalid])

    def test_park_water_refuses_non_analyst_before_bridge(self):
        for kwargs in ({"role": "builder-ops"}, {"role": "snapshot-analyst", "lock_token": "unneeded"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(pe.Halt) as exc:
                pe.verify_park_water({}, "P", **kwargs)
            self.assertEqual(exc.exception.code, "ORDER_SCOPE_ROLE")

    def test_park_accepts_recompiled_peer_candidates_but_requires_actual_readback(self):
        target = {"op_id": "PKG-02", "work": "park", "state": "pending", "attempts": 0, "was_sent": False,
                  "route": "/build/place", "expect": {"kind": "building", "prefab": "CityPark03"},
                  "params": {"prefab": "CityPark03", "x": 0, "z": 0, "rotation": 180}}
        peer = {**target, "op_id": "PKG-01", "was_sent": True,
                "expect": {**target["expect"], "prefab": "CityPark01"},
                "params": {**target["params"], "prefab": "CityPark01"}}
        checkpoint = {"op_id": "checkpoint", "state": "pending", "expect": {"kind": "checkpoint"}}
        order = {**WHO, "steps": [checkpoint, peer, target]}
        self.assertTrue(scope.park_candidate(full(), order, target, set()))
        actual = {"PKG-01": "built", "PKG-02": "missing"}
        self.assertEqual(scope._park_peer_readback(order, target, set(), lambda step: actual[step["op_id"]]), ["PKG-01"])
        actual["PKG-01"] = "missing"
        with self.assertRaises(scope.ScopeRejected):
            scope._park_peer_readback(order, target, set(), lambda step: actual[step["op_id"]])
        peer["was_sent"] = False
        self.assertFalse(scope.park_candidate(full(), order, target, set()))

    def test_only_completed_current_baseline_can_reset_park_edit_count(self):
        slot, native = "pre_wo_slot_2", "same-native-id"
        order = {**WHO, "wo_id": "park-order"}
        snapshot = {"state": {}}
        stamp = {"frame": 158, "session_id": native, "edit_count": 3}
        live = {**stamp, "edit_count": 0}
        last = {"name": slot, "status": "completed", "frameIndex": 158}
        file = {"name": slot, "valid": True, "local": True, "lastModified": "time"}
        ledger = {"slots": {slot: {**order, "session_guid": native, "frame": 158, "saved_at": "time"}}}
        read = {"/state": {"session": {"lastSave": last}}, "/game/saves": {"saves": [file]}}.__getitem__
        with patch.object(scope.zp, "native_snapshot", return_value=stamp), patch.object(scope.zp, "paused_stamp", return_value=live), \
                patch.object(scope.work_order_lock, "read_ledger", return_value=ledger), patch.object(scope, "_scene") as scene:
            scope._park_scene(snapshot, full(), order, read)
            self.assertEqual(scene.call_args.args[-1], 0)
            for bad in ({"status": "pending"}, {"frameIndex": 157}):
                good = last.copy()
                last.update(bad)
                with self.assertRaisesRegex(scope.ScopeRejected, "基准档"):
                    scope._park_scene(snapshot, full(), order, read)
                last.update(good)


class ParkRunTests(ExecutorCase):
    def test_normal_analyst_verify_then_builder_run_sends_only_the_missing_park(self):
        class ParkCity(FakeCity):
            def get(self, path, query):
                if path == "/city/road-utility-evidence":
                    return {"native_water_fixture": True, "road": query}
                return super().get(path, query)

        self.city = ParkCity()
        plan = self.small_plan()
        plan["phases"][1]["growth_window_hours"] = 0
        assets = ["CityPark01", "CityPark03", "CityPark06"]
        plan["prefabs"].update({name: {"building": {"lotMeters": {"width": 8, "depth": 8}}} for name in assets})
        plan["facilities"] = [{"id": f"PKG-{i + 1:02}", "phase": 2, "prefab": assets[i % 3], "place": "roadside",
                               "link": "L2", "side": "left", "t": (i + 1) / 15, "service": "park"} for i in range(13)]
        self.start(plan)
        self.assertEqual(self.run_order()["code"], "PHASE_DONE")
        self.compile(2)
        order = self.order(2)
        order["synthetic"] = False
        for step in order["steps"]:
            if step["expect"]["kind"] == "building" and step["op_id"] != "PKG-02":
                step["was_sent"] = True
                self.city.build(step["route"], step["params"])
        path = self.dir / "work-orders" / "plan-a-p2.json"
        pe._save(path, order)
        self.assertEqual(sum(s["state"] == "pending" and s["expect"]["kind"] == "building" for s in order["steps"]), 13)
        raw = self.dir / "accepted-full-fixture.json"
        pe.dump_json({"road_graph": {}}, str(raw))
        summary = {**full(), **{k: order[k] for k in WHO}, "input": str(raw), "build_blockers": [scope.BLIND],
                   "observability": [{"metric": "nonrenewable_remaining_depletion", "status": scope.BLIND}]}
        self.audit(**summary)
        native = {"frame": order["snapshot_frame"]}
        site = SimpleNamespace(cells=[(0, 0), (24, 24)], front=(12, 0))
        self.city.preview = {"preview": True, "applied": False, "verdict": "pass", "errorCount": 0, "willHide": 0,
                             "coverage": {"gameValidated": True}, "unchanged": {"status": "PASS", "changed": []},
                             "willDemolish": {"count": 0, "items": [], "truncated": False},
                             "result": {"modified": 0, "deletedCount": 0, "deleted": [], "deletedTruncated": False}}
        self.city.posts.clear()
        # Use the production command flow, lock and actual building transport.
        # The fake graph does not model game-side lane geometry or ECS water edges.
        with patch.object(scope, "_park_scene", return_value=native), patch.object(scope, "_park_site", return_value=(site, (42, 1))), \
                patch.object(scope, "_read_checked"), patch.object(scope, "_finish"), patch.object(scope, "_park_water") as water, \
                patch.object(scope, "_separate_traffic", return_value=[]), patch.object(scope.jr, "affected_junctions", return_value=({}, [], [])), \
                patch.object(scope.pilot, "revalidate_live"):
            evidence = pe.verify_park_water(order, "PKG-02", "snapshot-analyst", transport=self.city)
            self.assertTrue(evidence["native"]["native_water_fixture"])
            self.assertFalse(self.city.posts)
            result = self.run_order(2, park_water=evidence, settle=False)
            self.assertEqual(result["code"], "PHASE_DONE", result)
            self.assertEqual(water.call_count, 2)
        self.assertEqual([p for p, _ in self.city.posts], ["/build/preview/place", "/build/place"])
        self.assertEqual(len(self.city.buildings), 13)
        actual = self.order(2)
        built = next(s for s in actual["steps"] if s["op_id"] == "PKG-02")
        self.assertEqual(len(built["result"]["order_scope"]["verified_peers"]), 12)
        self.assertEqual(built["attempts"], 1)
        self.assertFalse(self.lock_path.exists())


if __name__ == "__main__":
    unittest.main()
