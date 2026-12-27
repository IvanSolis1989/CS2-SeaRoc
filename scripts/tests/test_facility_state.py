"""离线重放 AV-F-DEPOT 的占地与原生状态，覆盖预演、验收和续办。"""
from unittest.mock import Mock, patch
from copy import deepcopy

from test_plan_executor import xz
from test_plan_preview import PreviewCase, pe, pp


class FacilityStateTests(PreviewCase):
    op = "AV-F-DEPOT"
    entity = {"index": 589519, "version": 1}

    def setUp(self):
        super().setUp()
        # 保留实机偏移量，移至测试地图的岸线。
        self.plan = self.small_plan(facilities=[{"id": self.op, "phase": 1, "service": "ferry", "place": "shoreline",
                                               "prefab": "FerryDepot01", "x": 124, "z": -500, "rotation": 0}])
        self.plan["prefabs"]["FerryDepot01"] = {"building": {"lotMeters": {"width": 48, "depth": 48}}, "service": {}}
        self.write_plan(self.plan)
        self.building = {"entity": self.entity, "prefab": "FerryDepot01", "position": xz(118.86, -501.29),
                         "flags": ["building", "destroyed"]}
        self.city.buildings = [self.building]

    def test_destroyed_depot_blocks_preview_without_a_native_placement_call(self):
        self.look(ids=[self.op])
        row = self.row(self.op)
        self.assertEqual((row["state"], row["facility_state"]["state"]), (pp.FAIL, "destroyed"))
        self.assertEqual(row["facility_state"]["entity"], self.entity)
        self.assertIn("已毁、不可用", row["why"][0])
        self.assertFalse(row["placement_preview_sent"])
        self.assertFalse(any(path.startswith("/build/preview/") for path, _ in self.city.posts))

    def test_same_position_without_destroyed_flag_can_reuse_the_building(self):
        self.building["flags"] = ["building"]
        self.city.icons = [{"type": "Water Damage", "target": {**self.entity, "version": 2}}]
        self.look(ids=[self.op])
        row = self.row(self.op)
        self.assertEqual((row["state"], row["facility_state"]["state"]), (pp.OK, "standing"))
        self.assertIn("现场已建成", row["notes"])
        self.assertEqual(row["facility_state"]["damage"], "unverified")

    def test_water_damage_is_only_applied_to_the_exact_entity_and_version(self):
        self.building["flags"] = ["building"]
        self.city.icons = [{"type": "Water Damage", "target": {**self.entity, "prefab": self.building["prefab"]}}]
        self.look(ids=[self.op])
        row = self.row(self.op)
        self.assertEqual((row["state"], row["facility_state"]["state"]), (pp.FAIL, "damaged"))
        self.assertFalse(row["placement_preview_sent"])

    def test_missing_or_stale_inspection_cannot_be_used_as_empty_land(self):
        self.building["flags"] = None
        self.look(ids=[self.op])
        row = self.row(self.op)
        self.assertEqual((row["state"], row["facility_state"]["state"]), (pp.UNKNOWN, "unknown"))
        self.assertFalse(row["placement_preview_sent"])

    def test_water_damage_cache_is_bound_to_native_frame_and_edits(self):
        self.building["flags"] = ["building"]
        self.compile()
        order = self.order()
        step = next(s for s in order["steps"] if s["op_id"] == self.op)
        bridge = pe._Bridge("snapshot-analyst", None, self.city)
        state = {"cityLoaded": True, "isLoading": False, "cityName": "新港",
                 "session": {"sessionGuid": "session", "loadGeneration": 2, "editsSinceCheckpoint": 0},
                 "simulation": {"paused": True, "forcedPause": None, "selectedSpeed": 0, "effectiveSpeed": 0,
                                "frameIndex": 21833247}}
        read = bridge.read
        bridge.read = Mock(side_effect=lambda path, **q: state if path == "/state" else read(path, **q))
        site = pe._Site(bridge, order)
        self.assertEqual(site.find(step), "built")
        self.assertEqual(site.find(step), "built")
        self.assertEqual(sum(c.args == ("/city/notifications",) for c in bridge.read.call_args_list), 1)
        self.city.icons = [{"type": "Water Damage", "target": self.entity}]
        state["session"]["editsSinceCheckpoint"] = 1
        self.assertEqual(site.find(step), "deviated")
        self.city.icons.clear()
        state["simulation"]["frameIndex"] += 1
        self.assertEqual(site.find(step), "built")
        self.assertEqual(sum(c.args == ("/city/notifications",) for c in bridge.read.call_args_list), 3)

    def test_scene_change_is_unknown_but_running_frame_progress_does_not_block_presence(self):
        self.building["flags"] = ["building"]
        self.compile()
        order = self.order()
        step = next(s for s in order["steps"] if s["op_id"] == self.op)
        bridge = pe._Bridge("snapshot-analyst", None, self.city)
        before = {"cityLoaded": True, "isLoading": False, "cityName": "新港",
                  "session": {"sessionGuid": "session", "loadGeneration": 2, "editsSinceCheckpoint": 0},
                  "simulation": {"paused": False, "frameIndex": 21833247}}
        read = bridge.read
        for field, value, expect in (("frameIndex", 21833248, "built"), ("loadGeneration", 3, None),
                                     ("editsSinceCheckpoint", 1, None), ("paused", True, None)):
            with self.subTest(field=field):
                after = deepcopy(before)
                section = "simulation" if field in ("frameIndex", "paused") else "session"
                after[section][field] = value
                states = iter([before, after])
                bridge.read = Mock(side_effect=lambda path, **q: next(states) if path == "/state" else read(path, **q))
                site = pe._Site(bridge, order)
                self.assertEqual(site.find(step), expect)
                self.assertFalse(any(call.args == ("/city/notifications",) for call in bridge.read.call_args_list))
                if expect is None:
                    self.assertEqual(site.facility_states[self.op]["state"], "unknown")

    def test_verify_distinguishes_ruin_from_missing_after_a_recorded_completion(self):
        self.compile()
        self.edit_order(lambda order: next(s for s in order["steps"] if s["op_id"] == self.op).update(state="ok"))
        result = self.verify(include=lambda step: step["op_id"] == self.op)
        self.assertFalse(result["complete"])
        self.assertEqual((result["built"], result["missing"], result["recorded_ok_but_missing"]), ([], [], []))
        self.assertEqual(result["deviated"], [self.op])
        self.assertEqual(result["facility_states"][self.op]["state"], "destroyed")
        self.assertEqual(result["function"], "not_working")

    def test_pending_and_sent_placement_cannot_treat_a_ruin_as_a_build_or_retry(self):
        self.compile()
        order = self.order()
        step = next(s for s in order["steps"] if s["op_id"] == self.op)
        bridge = pe._Bridge("snapshot-analyst", None, self.city)
        run = object.__new__(pe._Run)
        run.site = pe._Site(bridge, order)
        with patch.multiple(run, create=True, parking_step=None, settled_elsewhere=lambda _: False, save=lambda: None,
                            tools_idle=lambda: True):
            with self.assertRaises(pe.Halt) as pending:
                run.build(step)
            self.assertEqual(pending.exception.code, "FACILITY_UNAVAILABLE")
            self.assertEqual(step["state"], "pending")
            step["state"] = "sent"
            with self.assertRaises(pe.Halt) as sent:
                run.build(step)
            self.assertEqual(sent.exception.code, "READBACK_MISMATCH")
            self.assertEqual(sent.exception.reason["facility_state"]["state"], "destroyed")
            self.assertEqual(step["state"], "failed")
        self.assertFalse(self.city.posts)
