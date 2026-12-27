"""短暂停的并发读取保持原覆盖和收尾边界。"""

import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

import test_capture_snapshot as fixture
from test_capture_snapshot import FACTS, FakeBridge, SESSION, bridge_guard, cap, work_order_lock
from test_definition_evidence import recovered_tool_status, stable_handshake, tool_status


IDENTITY = {"save_id": "save-1", "run_id": "run-1", "revision": "1"}


class ShortWindowCaptureTests(unittest.TestCase):
    def test_prefetched_circles_preserve_order_and_adaptive_coverage(self):
        # 高密建筑需要拆分父圆，重叠圆会重复返回建筑、道路和轨道。
        serial = FakeBridge(facts=FACTS, tracks=35)
        short = FakeBridge(facts=FACTS, tracks=35)
        workers = cap.BRIEF_SWEEP_WORKERS
        first_group = threading.Barrier(workers)
        lock = threading.Lock()
        starts = 0

        def fetch(path, params):
            nonlocal starts
            if path == "/city/buildings/near":
                with lock:
                    starts += 1
                    first = starts <= workers
                if first:
                    first_group.wait(timeout=5)
            return short.fetch(path, params)

        with patch.object(cap, "now_iso", return_value="same"):
            expected, serial_receipt = cap.capture(**IDENTITY, fetch=serial.fetch)
            actual, receipt = cap.capture(**IDENTITY, fetch=fetch, sweep_workers=workers)
        self.assertTrue(serial_receipt["ok"], serial_receipt)
        self.assertTrue(receipt["ok"], receipt)
        self.assertEqual(actual, expected)
        self.assertGreater(starts, len(cap.sc.sweep_tiles(cap.SWEEP_HALF_M, 1000.0)))
        self.assertEqual(receipt["calls"], serial_receipt["calls"])

    def test_failed_inflight_batch_finishes_before_release_and_blocks_snapshot(self):
        bridge = FakeBridge()
        workers = cap.BRIEF_SWEEP_WORKERS
        group = threading.Barrier(workers)
        lock = threading.Lock()
        started = 0
        completed = []
        at_release = []
        primary = cap.sc.sweep_circle(cap.sc.sweep_tiles(cap.SWEEP_HALF_M, 1000.0)[-1])

        def fetch(path, params):
            nonlocal started
            if path != "/city/buildings/near":
                return bridge.fetch(path, params)
            with lock:
                started += 1
            group.wait(timeout=5)
            try:
                if (params["x"], params["z"]) == (primary["x"], primary["z"]):
                    raise cap.CaptureError("测试圆读取失败")
                return bridge.fetch(path, params)
            finally:
                with lock:
                    completed.append(params)

        snapshot, receipt = cap.capture(**IDENTITY, fetch=fetch, sweep_workers=workers,
                                        release=lambda: at_release.append(len(completed)))
        self.assertEqual(started, workers)
        self.assertEqual(at_release, [workers])
        self.assertNotIn("buildings", snapshot)
        self.assertEqual(receipt["status"], "CAPTURED_INCOMPLETE")
        self.assertIn("buildings: 测试圆读取失败", receipt["problems"])

    def test_reuses_stable_start_but_checks_native_session_and_end_frame(self):
        for field, message in (("loadGeneration", "loadGeneration"),
                               ("editsSinceCheckpoint", "editsSinceCheckpoint"),
                               ("frameIndex", "模拟在推进")):
            with self.subTest(field=field):
                bridge = FakeBridge(buildings=400, roads=300, stops=25)
                bridge.blocks["state"]["session"] = dict(SESSION)
                start = bridge.fetch("/state", {})
                bridge.calls.clear()
                if field == "frameIndex":
                    bridge.frame += 1
                else:
                    bridge.blocks["state"]["session"][field] += 1
                snapshot, receipt = cap.capture(**IDENTITY, fetch=bridge.fetch, paused_start=start,
                                                high_voltage_edges=True)
                self.assertIs(snapshot["state"], start)
                self.assertEqual([path for path, _ in bridge.calls].count("/state"), 1)
                self.assertEqual(bridge.calls[-1][0], "/state")
                self.assertEqual(receipt["status"], "CAPTURED_INCOMPLETE")
                self.assertTrue(any(message in problem for problem in receipt["problems"]), receipt)
                if field != "frameIndex":
                    voltage = receipt[cap.sc.HIGH_VOLTAGE_EDGES_BLOCK]
                    self.assertEqual(voltage["status"], cap.sc.UNOBSERVABLE)
                    self.assertIn(message, voltage["error"])

    def test_local_geometry_and_voltage_checks_run_after_the_final_native_read(self):
        bridge = FakeBridge(buildings=400, roads=300, stops=25)
        bridge.blocks["state"]["session"] = dict(SESSION)
        events = []
        count_membership = cap._road_membership_changes
        scan_voltage = cap.sc.high_voltage_scan_error

        def release():
            self.assertEqual(bridge.calls[-1][0], "/state")
            events.append(("release", len(bridge.calls)))

        def membership(snapshot):
            events.append(("roads", len(bridge.calls)))
            return count_membership(snapshot)

        def voltage(block):
            events.append(("voltage", len(bridge.calls)))
            return scan_voltage(block)

        with patch.object(cap, "_road_membership_changes", membership), \
                patch.object(cap.sc, "high_voltage_scan_error", voltage):
            _, receipt = cap.capture(**IDENTITY, fetch=bridge.fetch, release=release, high_voltage_edges=True)
        self.assertTrue(receipt["ok"], receipt)
        self.assertEqual(receipt[cap.sc.HIGH_VOLTAGE_EDGES_BLOCK]["status"], "OBSERVED")
        self.assertEqual(events, [(name, len(bridge.calls)) for name in ("release", "roads", "voltage")])


class NativeCaptureBridge(FakeBridge):
    def __init__(self, version="0.9.0-searoc.13"):
        super().__init__(buildings=400, roads=300, stops=20)
        self.version = version
        self.speed = 2.0
        self.timer = 0
        self.blocks["state"]["session"] = dict(SESSION)
        self.definitions = 0
        self.final_tools = {}
        self.outages = [0, 0, 0]
        self.deadlocks = {"count": 0, "items": []}
        self.posts = []
        self.observe = True
        self.native_before_speed = 3
        self.on_final_tools = None

    def fetch(self, path, params):
        if path in self.fail:
            raise self.fail[path]
        if path == "/ping":
            self.calls.append((path, params))
            return {"version": self.version, "capabilities": []}
        if path == "/build/tools/status":
            self.calls.append((path, params))
            status = {"activeTool": "DefaultToolSystem", "hubPreviewCleanupPending": False,
                      "hubPreviewCleanupNeedsReload": False,
                      "tools": [{"tool": tool, "stage": "Idle", "active": False} for tool in
                                ("BridgeToolSystem", "BridgeRoadToolSystem", "BridgeTransitToolSystem", "BridgeAreaToolSystem")],
                      "residue": {"definitions": self.definitions, "temp": 0, "errorMarkers": 0}}
            if self.speed == 0:
                if self.on_final_tools:
                    self.on_final_tools(self)
                status.update(self.final_tools)
            return status
        if path == "/city/facts":
            self.calls.append((path, params))
            water, power, sewage = self.outages
            return {**FACTS, "bridgeVersion": self.version, "frameIndex": self.frame,
                    "cityName": self.blocks["state"]["cityName"], "simulationPaused": self.speed == 0,
                    "stalenessWarning": None, "sections": {
                        "water": {"ok": True, "data": {"buildingsWithoutWater": water, "buildingsWithSewageBackup": sewage}},
                        "electricity": {"ok": True, "data": {"buildingsWithoutPower": power}}}}
        block = super().fetch(path, params)
        if path == "/state":
            block["simulation"].update(effectiveSpeed=self.speed, autoPauseTargetFrame=self.timer, forcedPauseKnown=True)
        elif path == "/city/vehicles":
            block = {**block, "area": None, "deadlocks": self.deadlocks}
        return block

    def transport(self, *, method, url, **_):
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query))
        if method == "POST":
            if parts.path != "/sim/control":
                raise AssertionError(parts.path)
            self.posts.append(query)
            clock = {**self.blocks["state"]["session"], "frameIndex": self.frame, "autoPauseTargetFrame": self.timer,
                     "forcedPauseKnown": True, "forcedPause": self.forced}
            previous = self.native_before_speed
            self.speed = float(query.get("speed", 0))
            block = {"paused": self.speed == 0}
            if "paused" in query and self.observe:
                block["pauseObservation"] = {"transition": "ACTIVE_TO_SELECTED_PAUSE" if previous else "NO_PROVEN_TRANSITION",
                                             "before": {**clock, "selectedSpeed": previous, "effectiveSpeed": previous},
                                             "after": {**clock, "selectedSpeed": 0, "effectiveSpeed": 0.5},
                                             "pausedFrame": None}
        else:
            block = self.fetch(parts.path, query)
        return {"status": 200, "body": json.dumps(block)}


class ScopedDefinitionsCaptureBridge(NativeCaptureBridge):
    def __init__(self, *, changed=False, repeated=False, stuck=False, isolated=False):
        super().__init__(cap.definition_evidence.BRIDGE_VERSION)
        self.definitions = 2088 if isolated else 874
        self.samples = 0
        self.changed, self.repeated, self.stuck = changed, repeated, stuck
        self.isolated = isolated

    def fetch(self, path, params):
        raw = super().fetch(path, params)
        if path == "/ping":
            raw.update(stable_handshake() if self.isolated else {"ok": True, "capabilities": [cap.definition_evidence.CAPABILITY]})
        if path == "/build/tools/status" and params.get("sample") == "cleanup":
            self.samples += 1
            session = self.blocks["state"]["session"]
            stamp = {**{k: session[k] for k in ("sessionGuid", "loadGeneration", "editsSinceCheckpoint")},
                     "frameIndex": self.frame}
            sequence = 1 if self.repeated else self.samples
            if self.samples == 1 and not self.stuck and not self.isolated:
                raw = recovered_tool_status(stamp, retired=self.definitions, sequence=sequence)
                self.definitions = 0
            else:
                raw = tool_status(stamp, count=self.definitions, sha=("b" if self.changed and self.samples > 1 else "a") * 64,
                                  sequence=sequence, isolated=self.isolated)
        return raw


class NativeCaptureHandoffTests(unittest.TestCase):
    def run_brief(self, bridge):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            lock_path = path / "work-order.lock"
            lock = work_order_lock.acquire(save_id="save-1", run_id="run-1", wo_id="WO-1", synthetic=False,
                                           revision=1, lock_path=lock_path)
            text, errors = io.StringIO(), io.StringIO()
            with patch.object(bridge_guard, "DEFAULT_LOCK_PATH", lock_path), \
                    patch.object(bridge_guard, "_urllib_transport", bridge.transport), \
                    patch.object(cap.sim_hold, "SETTLE_S", 0), redirect_stdout(text), redirect_stderr(errors):
                code = cap.main([*fixture.CaptureCliTests.ARGS, "--out", str(path / "raw_latest.json"), "--brief",
                                 "--lock-token", lock["token"]])
            return code, json.loads(text.getvalue()), errors.getvalue()

    def test_owned_pause_reuses_native_stops_and_restores_the_post_speed(self):
        bridge = NativeCaptureBridge()
        bridge.definitions = 874  # 已有世界计数，只读成功且清场的采集不归为新残留。
        code, receipt, _ = self.run_brief(bridge)
        self.assertEqual((code, receipt["status"]), (0, "CAPTURED_FULL"), receipt)
        self.assertEqual(bridge.posts, [{"paused": "True"}, {"speed": "3.0"}])
        self.assertTrue(receipt["simulation"]["restored"])
        self.assertEqual(receipt["simulation"]["last_state"]["load_identity"], SESSION)
        paths = [path for path, _ in bridge.calls]
        self.assertEqual(paths.count("/city/vehicles"), 1)
        self.assertEqual(paths.count("/city/facts"), 1)
        self.assertEqual(paths.count("/state"), 4)
        self.assertEqual(paths[-1], "/state")

    def test_bridge_14_still_requires_the_same_native_pause_observation(self):
        for version, observation, restores in (("0.9.0-searoc.14", True, True),
                                                ("0.9.0-searoc.14", False, False),
                                                ("0.9.0-searoc.15", True, False)):
            with self.subTest(version=version, observation=observation):
                bridge = NativeCaptureBridge(version)
                bridge.observe = observation
                _, receipt, _ = self.run_brief(bridge)
                self.assertEqual(receipt["simulation"]["restored"], restores, receipt)
                expected = [{"paused": "True"}] + ([{"speed": "3.0"}] if restores else [])
                self.assertEqual(bridge.posts, expected)

    def test_15_handoff_requires_two_fresh_same_scene_definition_samples(self):
        for changed, repeated, stuck in ((False, False, False), (True, False, False), (False, True, False), (False, False, True)):
            with self.subTest(changed=changed, repeated=repeated, stuck=stuck):
                bridge = ScopedDefinitionsCaptureBridge(changed=changed, repeated=repeated, stuck=stuck)
                code, receipt, _ = self.run_brief(bridge)
                clean = not (changed or repeated or stuck)
                self.assertEqual((code, receipt["status"], receipt["simulation"]["restored"]), (0, "CAPTURED_FULL", clean), receipt)
                self.assertEqual(bridge.samples, 2)
                baseline = receipt["simulation"]["definition_baseline"]
                self.assertEqual(baseline["count"] if baseline is not None else None, None if stuck else 0)
                self.assertEqual(bridge.posts, [{"paused": "True"}, *([{"speed": "3.0"}] if clean else [])])

    def test_new_15_handoff_preserves_nonzero_stable_set_and_rejects_equal_count_changes(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                bridge = ScopedDefinitionsCaptureBridge(isolated=True, changed=changed)
                code, receipt, _ = self.run_brief(bridge)
                self.assertEqual((code, receipt["status"], receipt["simulation"]["restored"]), (0, "CAPTURED_FULL", not changed), receipt)
                first, last = (receipt["simulation"][key] for key in ("definition_baseline", "definition_baseline_after"))
                self.assertEqual((first["count"], last["count"]), (2088, 2088))
                self.assertEqual((first["definitionsSha256"] == last["definitionsSha256"]), not changed)
                self.assertEqual(bridge.posts, [{"paused": "True"}, *([] if changed else [{"speed": "3.0"}])])

    def test_15_initial_definition_sample_waits_for_effective_speed_to_settle(self):
        for water in (0, 1):
            with self.subTest(no_water=water):
                bridge = ScopedDefinitionsCaptureBridge(isolated=True)
                bridge.outages[0] = water
                fetch = bridge.fetch
                paused_state_speeds, sampled_speeds = [], []

                def delayed(path, params):
                    raw = fetch(path, params)
                    if path == "/state" and bridge.speed == 0:
                        self.assertEqual(raw["simulation"]["selectedSpeed"], 0)
                        effective = 0.1 if len(paused_state_speeds) < 2 else 0
                        raw["simulation"]["effectiveSpeed"] = effective
                        paused_state_speeds.append(effective)
                    elif path == "/build/tools/status" and params.get("sample") == "cleanup":
                        sampled_speeds.append(paused_state_speeds[-1])
                    return raw

                bridge.fetch = delayed
                code, receipt, _ = self.run_brief(bridge)
                simulation = receipt["simulation"]
                self.assertEqual((code, receipt["status"], simulation["restored"]), (0, "CAPTURED_FULL", not water), receipt)
                self.assertEqual(paused_state_speeds[:4], [0.1, 0.1, 0, 0])
                self.assertEqual(sampled_speeds, [0] if water else [0, 0])
                self.assertEqual(simulation["definition_baseline"]["count"], 2088)
                self.assertEqual(bridge.posts, [{"paused": "True"}, *([] if water else [{"speed": "3.0"}])])
                if water:
                    self.assertEqual(simulation["code"], "STOP_LINE")

    def test_same_road_counts_with_changed_membership_cannot_restore(self):
        for definitions in (0, 874):
            with self.subTest(definitions=definitions):
                bridge = NativeCaptureBridge("0.9.0-searoc.14")
                bridge.definitions = definitions
                fetch = bridge.fetch

                def replace_one_road(path, params):
                    block = fetch(path, params)
                    if path == "/city/roads" and int(params["limit"]) > 1:
                        first, *rest = block["roads"]
                        block["roads"] = [{**first, "entity": {"index": 8999, "version": 1}}, *rest]
                    return block

                bridge.fetch = replace_one_road
                code, receipt, _ = self.run_brief(bridge)
                self.assertEqual((code, receipt["status"]), (1, "CAPTURED_INCOMPLETE"), receipt)
                self.assertTrue(any("1 条路不在道路清单中" in problem for problem in receipt["problems"]), receipt)
                self.assertEqual(receipt["simulation"]["code"], "PAUSE_OWNERSHIP_UNVERIFIED")
                self.assertEqual(bridge.posts, [{"paused": "True"}])

    def test_native_hold_requires_ownership_including_timer_popup_and_scene(self):
        for case in ("already_paused", "timer", "expired", "missing", "popup", "new_timer", "load", "edit"):
            with self.subTest(case=case):
                bridge = NativeCaptureBridge()
                if case == "already_paused":
                    bridge.speed = 0
                elif case == "timer":
                    bridge.timer = 5100
                elif case == "expired":
                    bridge.native_before_speed = 0
                elif case == "missing":
                    bridge.observe = False
                elif case == "popup":
                    bridge.on_final_tools = lambda b: setattr(b, "forced", "popup")
                elif case == "new_timer":
                    bridge.on_final_tools = lambda b: setattr(b, "timer", 5200)
                elif case == "load":
                    bridge.on_final_tools = lambda b: b.blocks["state"]["session"].update(loadGeneration=4)
                else:
                    bridge.on_final_tools = lambda b: b.blocks["state"]["session"].update(editsSinceCheckpoint=6)
                code, receipt, _ = self.run_brief(bridge)
                self.assertEqual(bridge.posts, [] if case in ("already_paused", "timer") else [{"paused": "True"}])
                if case in ("load", "edit"):
                    self.assertEqual((code, receipt["status"]), (1, "CAPTURED_INCOMPLETE"), receipt)
                if case != "timer":
                    self.assertFalse(receipt["simulation"].get("restored"), receipt)

    def test_faults_are_reported_and_unknown_does_not_authorize_restore(self):
        for index, name in enumerate(("no_water", "no_power", "sewage_backup", "deadlocks", "unknown")):
            with self.subTest(name=name):
                bridge = NativeCaptureBridge()
                if index < 3:
                    bridge.outages[index] = 3
                elif name == "deadlocks":
                    bridge.deadlocks = {"count": 1, "items": [{"vehiclesInLoop": 2}]}
                else:
                    bridge.outages[0] = None
                _, receipt, stderr = self.run_brief(bridge)
                sim = receipt["simulation"]
                self.assertFalse(sim["restored"], receipt)
                self.assertEqual(bridge.posts, [{"paused": "True"}])
                if name == "unknown":
                    self.assertEqual(sim["code"], "STOP_LINES_UNVERIFIED")
                    self.assertIsNone(sim["stop_observation"]["stop_lines"]["no_water"])
                else:
                    self.assertEqual(sim["code"], "STOP_LINE")
                    reported = json.loads(stderr)
                    self.assertGreater(reported["stop_lines"][name], 0)

    def test_first_deadlock_is_reported_even_if_the_following_facts_read_fails(self):
        bridge = NativeCaptureBridge()
        bridge.deadlocks = {"count": 1, "items": [{"vehiclesInLoop": 2}]}
        bridge.fail["/city/facts"] = bridge_guard.BridgeTransportError("BRIDGE_UNREACHABLE", "down")
        code, receipt, stderr = self.run_brief(bridge)
        self.assertEqual((code, receipt["status"]), (2, "BRIDGE_OFFLINE"), receipt)
        self.assertEqual(json.loads(stderr)["stop_lines"],
                         {"deadlocks": 1, "no_water": None, "no_power": None, "sewage_backup": None})
        self.assertEqual(receipt["simulation"]["code"], "STOP_LINE")
        self.assertEqual(bridge.posts, [{"paused": "True"}])

    def test_new_residue_or_failed_capture_with_existing_definitions_never_restores(self):
        for case in ("new_definitions", "active", "temp", "error", "pending", "failed_with_definitions", "failed_clear"):
            with self.subTest(case=case):
                bridge = NativeCaptureBridge()
                if case == "new_definitions":
                    bridge.final_tools["residue"] = {"definitions": 7, "temp": 0, "errorMarkers": 0}
                elif case == "active":
                    bridge.final_tools["activeTool"] = "ZoneToolSystem"
                elif case == "temp":
                    bridge.final_tools["residue"] = {"definitions": 0, "temp": 1, "errorMarkers": 0}
                elif case == "error":
                    bridge.final_tools["residue"] = {"definitions": 0, "temp": 0, "errorMarkers": 1}
                elif case == "pending":
                    bridge.final_tools["hubPreviewCleanupPending"] = True
                elif case == "failed_with_definitions":
                    bridge.definitions = 4
                    bridge.fail["/city/budget"] = bridge_guard.BridgeTransportError("BRIDGE_UNREACHABLE", "down")
                else:
                    bridge.fail["/city/budget"] = bridge_guard.BridgeTransportError("BRIDGE_UNREACHABLE", "down")
                _, receipt, _ = self.run_brief(bridge)
                self.assertEqual(receipt["simulation"]["restored"], case == "failed_clear", receipt)
                expected = [{"paused": "True"}] + ([{"speed": "3.0"}] if case == "failed_clear" else [])
                self.assertEqual(bridge.posts, expected)


if __name__ == "__main__":
    unittest.main()
