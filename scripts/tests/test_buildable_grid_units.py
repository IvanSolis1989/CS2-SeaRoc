"""Tests for terrain sampling units in buildable rectangles."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import find_buildable_zone as fbz  # noqa: E402


class BuildableGridUnitsTests(unittest.TestCase):
    def test_source_default_resolution_uses_world_meters(self):
        terrain = {
            "resolution": 64,
            "worldMin": -7168,
            "worldMax": 7168,
            "cellSize": 224,
            "heights": [10.0] * (64 * 64),
            "waterDepths": [0.0] * (64 * 64),
        }
        result = fbz.find_buildable({"schema_version": 2, "terrain": terrain})
        candidate, = result["candidates"]
        self.assertEqual(result["grid"]["cell_m"], 224)
        # 默认最短边 320 m，224 m 采样下是 2 格
        self.assertEqual((result["thresholds"]["min_side_m"], result["thresholds"]["min_side_cells"]), (320, 2))
        self.assertEqual((candidate["rows"], candidate["cols"]), (64, 64))
        self.assertEqual((candidate["x0_m"], candidate["x1_m"]), (-7168, 7168))
        self.assertEqual((candidate["z0_m"], candidate["z1_m"]), (-7168, 7168))
        self.assertEqual(candidate["area_m2"], 14336 * 14336)
        self.assertIsNone(candidate["lots_6x6_est"])
        self.assertEqual(candidate["axis_aligned_48m_squares_upper_bound"], 298 * 298)

    def test_rectangular_legacy_grid_fits_squares_along_each_axis(self):
        grid = {"cell_m": 32, "elevation": [[10.0] * 7 for _ in range(5)]}
        result = fbz.find_buildable({"grid": grid}, min_side=5)
        candidate, = result["candidates"]
        self.assertEqual((candidate["x1_m"], candidate["z1_m"]), (224, 160))
        self.assertEqual(candidate["area_cells"], 35)
        self.assertIsNone(candidate["lots_6x6_est"])
        self.assertEqual(candidate["axis_aligned_48m_squares_upper_bound"], 4 * 3)
        self.assertEqual(fbz.find_buildable({"grid": grid}, min_side=6)["candidates"], [])

    def test_missing_elevation_is_reported_and_never_treated_as_flat_ground(self):
        for grid in ({}, {"cell_m": 32}, {"cell_m": 32, "elevation": [[None] * 7] * 5}, {"elevation": [[1.0], [1.0, 2.0]]}):
            result = fbz.find_buildable({"grid": grid}, min_side=5)
            self.assertEqual((result["ok"], result["status"], result["candidates"]), (False, "NO_DATA", []), grid)
        # 桥返回的高程数组偏短：缺的 24 行不能当成 0 m 平地。
        terrain = {"resolution": 64, "worldMin": -7168, "worldMax": 7168, "cellSize": 224,
                   "heights": [0.0] * (64 * 40), "waterDepths": [0.0] * (64 * 64)}
        result = fbz.find_buildable({"schema_version": 2, "terrain": terrain})
        candidate, = result["candidates"]
        self.assertEqual((candidate["rows"], candidate["cols"]), (39, 64))  # 第 40 行的坡度要用到缺测行
        self.assertEqual(result["summary"]["rejected"]["no_elevation"], 64 * 25)
        # 只缺一格：该格和差分用到它的四邻都不作候选。
        grid = {"cell_m": 32, "elevation": [[10.0] * 7 for _ in range(7)]}
        grid["elevation"][3][3] = float("nan")
        self.assertEqual(fbz.find_buildable({"grid": grid}, min_side=2)["summary"]["rejected"]["no_elevation"], 5)

    def test_missing_water_depth_is_never_treated_as_dry_land(self):
        terrain = {"resolution": 64, "worldMin": -7168, "worldMax": 7168, "cellSize": 224, "heights": [10.0] * (64 * 64)}
        result = fbz.find_buildable({"schema_version": 2, "terrain": terrain})
        self.assertEqual((result["ok"], result["status"], result["candidates"]), (False, "NO_DATA", []))
        # 缺后 24 行、第一行缺两格：缺测格不作候选，其余照常。
        depths = [None, None] + [0.0] * (64 * 40 - 2)
        result = fbz.find_buildable({"schema_version": 2, "terrain": {**terrain, "waterDepths": depths}})
        candidate, = result["candidates"]
        self.assertEqual((candidate["rows"], candidate["cols"]), (39, 64))
        self.assertEqual(result["summary"]["rejected"]["no_water_depth"], 64 * 24 + 2)

    def test_source_scale_can_be_derived_from_bounds_and_matching_resolution(self):
        terrain = {
            "resolution": 32,
            "worldMin": -7168,
            "worldMax": 7168,
            "heights": [10.0] * (32 * 32),
            "waterDepths": [0.0] * (32 * 32),
        }
        result = fbz.find_buildable({"schema_version": 2, "terrain": terrain})
        candidate, = result["candidates"]
        self.assertEqual(result["grid"]["cell_m"], 448)
        self.assertEqual(candidate["axis_aligned_48m_squares_upper_bound"], 298 * 298)

    def test_absent_scale_does_not_infer_geometric_capacity(self):
        source_samples = [10.0] * (16 * 16)
        inputs = (
            {"grid": {"elevation": [[10.0] * 12 for _ in range(12)]}},
            {"schema_version": 2, "terrain": {"resolution": 16, "heights": source_samples, "waterDepths": [0.0] * (16 * 16)}},
        )
        for data in inputs:
            with self.subTest(source_aligned="schema_version" in data):
                result = fbz.find_buildable(data)
                candidate, = result["candidates"]
                self.assertEqual(result["grid"]["cell_m_source"], "assumed_8_m")
                self.assertIsNone(candidate["lots_6x6_est"])
                self.assertIsNone(candidate["axis_aligned_48m_squares_upper_bound"])


class BuildablePollutionGridTests(unittest.TestCase):
    def test_native_candidate_and_local_hotspot_are_independent_of_distant_peak(self):
        size = 16
        terrain = {
            "resolution": size, "worldMin": 0, "worldMax": 160, "cellSize": 10,
            "heights": [10.0] * (size * size),
            "waterDepths": [
                0.0 if row < 8 and col < 8 else 1.0
                for row in range(size) for col in range(size)
            ],
        }
        candidate_outputs = []
        for distant_value in (1.5, 1.6):
            ground = [0.0] * (size * size)
            ground[size + 1], ground[-1] = 1.0, distant_value
            gridmaps = {
                "groundPollution": {
                    "textureSize": size, "worldMin": 0, "worldMax": 160,
                    "unit": "pollution amount", "values": ground,
                },
                "noisePollution": {
                    "textureSize": size, "worldMin": 0, "worldMax": 160,
                    "unit": "noise amount", "values": [0.0] * (size * size),
                },
            }
            result = fbz.find_buildable(
                {"schema_version": 2, "terrain": terrain, "gridmaps": gridmaps}, min_side=8
            )
            candidate, = result["candidates"]
            candidate_outputs.append(candidate)
            self.assertEqual((candidate["rows"], candidate["cols"]), (8, 8))
            self.assertEqual(candidate["pollution_grid_status"], fbz.sc.UNOBSERVABLE)
            self.assertEqual(candidate["pollution_hotspots"], {
                "ground_pollution": {"value": 1.0, "sample_center_m": [15.0, 15.0]},
            })
            self.assertIsNone(result["thresholds"]["pollution_grid_threshold"])
            self.assertIsNone(result["summary"]["rejected"]["pollution_grid"])
            layers = result["summary"]["pollution_grid"]["layers"]
            self.assertEqual(layers["ground_pollution"]["status"], "RAW_HOTSPOT_ONLY")
            self.assertEqual(layers["air_pollution"]["status"], "MISSING_DATA")
            self.assertEqual(layers["noise"]["status"], "RAW_HOTSPOT_ONLY")
            self.assertTrue(any(
                item["metric"] == "pollution_source_inventory" and item["status"] == fbz.sc.UNOBSERVABLE
                for item in result["observability"]
            ))
        self.assertEqual(*candidate_outputs)

    def test_legacy_requires_an_explicit_usable_scale_for_quantitative_filtering(self):
        ground = [[0.0] * 8 for _ in range(8)]
        ground[1][1] = 0.2
        grid = {"cell_m": 8, "elevation": [[10.0] * 8 for _ in range(8)], "ground_pollution": ground}
        for unit, rejected, status in (
            ("normalized", 1, "LEGACY_THRESHOLD_APPLIED"),
            ("byte", 0, "LEGACY_THRESHOLD_APPLIED"),
            (None, None, "LEGACY_UNIT_UNSPECIFIED"),
        ):
            with self.subTest(unit=unit):
                units = {"ground_pollution": unit} if unit is not None else {}
                result = fbz.find_buildable(
                    {"grid": {**grid, "pollution_grid_units": units}}, min_side=4
                )
                candidate = result["candidates"][0]
                self.assertEqual(candidate["pollution_grid_status"], fbz.sc.UNOBSERVABLE)
                self.assertEqual(result["summary"]["rejected"]["pollution_grid"], rejected)
                self.assertEqual(
                    result["summary"]["pollution_grid"]["layers"]["ground_pollution"]["status"], status
                )
