import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import city_plan


class RoadJointParityTests(unittest.TestCase):
    def test_shared_index_retains_phase_visibility_and_original_joint_order(self):
        def piece(op, phase, start, end, prefab="Main", elev=0):
            return city_plan.Piece(op, op, op, phase, "road", prefab, "local", 5, (start, None, end), elev, elev)

        def road(prefab):
            return {"prefab": prefab, "start": {"x": 700, "z": 695, "y": 0}, "end": {"x": 700, "z": 707, "y": 0}}

        def joint(op, other, prefab, x, z):
            return {"op": op, "other": other, "prefab": prefab, "at": [x, z]}

        pieces = [piece("previous", 1, (-56, 0), (2, 0)), piece("later", 2, (0, -35), (0, 29)),
                  piece("older-crossing", 1, (-25, 20), (25, 20), elev=14),
                  piece("diagonal", 2, (690, 695), (710, 712), "Other"),
                  piece("future", 4, (685, 701), (720, 701), "Short")]
        existing = [road("Short"), road("First"), road("Twin")]
        base = pieces, existing, None, {2: pieces[0]}
        context = city_plan.joint_context(*base)
        expected = {
            1: {"meet": [], "apart": []},
            2: {"meet": [joint("later", "previous", "Main", 2.0, 0.0),
                         joint("diagonal", None, "Short", 700.0, 703.5)],
                "apart": [joint("later", "older-crossing", "Main", 0.0, 20.0)]},
            3: {"meet": [], "apart": []},
            4: {"meet": [joint("future", "diagonal", "Other", 690.0, 695.0),
                         joint("future", "diagonal", "Other", 697.059, 701.0),
                         joint("future", None, "First", 700.0, 701.0)], "apart": []},
        }
        # 第四期自有短段和现实线垂直，两端和中点仍满足吸附距离。倒序查第二期时，它仍是外部道路。
        for phase in (4, 2, 1, 3, 2):
            with self.subTest(phase=phase):
                self.assertEqual(city_plan.road_joints({}, {}, phase, context), expected[phase])
        self.assertEqual(city_plan.road_joints({}, {}, 2, base), expected[2])
