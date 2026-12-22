"""选址的米制最短边、地块归属与 8 m 复核。地形由解析函数给出，预期按坡度禁建线推出。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import find_buildable_zone as fbz  # noqa: E402

N, COARSE = 40, 56.0  # 2240 m 见方，与整图 256 格地形的采样间距一致


def cliffs(x, z):
    """每 112 m 一道 8 m 陡坎：56 m 采样读成约 7% 缓坡，实地远超 12% 禁建线。"""
    return 508.0 if x % 224 < 112 else 500.0


def valley(x, z):
    """590–1070 m 之间的 480 m 平谷，两侧 40% 陡坡。"""
    return 500.0 + 0.4 * max(590.0 - x, x - 1070.0, 0.0)


def flat(x, z):
    return 500.0


def snapshot(height, **extra):
    centres = [(k + 0.5) * COARSE for k in range(N)]
    return {"grid": {"cell_m": COARSE, "elevation": [[height(x, z) for x in centres] for z in centres]}, **extra}


def terrain_bridge(height, calls, *, windowed=True):
    def fetch(path, params):
        if path == "/state":
            return {"cityLoaded": True, "isLoading": False, "cityName": "测试城"}
        calls.append(params)
        res = params["resolution"]
        cell = (params["x1"] - params["x0"]) / res
        body = {"resolution": res, "cellSize": cell, "waterDepths": [0.0] * (res * res),
                "heights": [height(params["x0"] + (i + 0.5) * cell, params["z0"] + (j + 0.5) * cell)
                            for j in range(res) for i in range(res)]}
        if windowed:
            body["window"] = {k: params[k] for k in ("x0", "z0", "x1", "z1")}
        return body
    return fetch


def reviewed(height, **kwargs):
    calls = []
    windows = fbz.live_windows("测试城", terrain_bridge(height, calls, **kwargs))
    return fbz.find_buildable(snapshot(height), windows=windows), calls


class BuildableReviewTests(unittest.TestCase):
    def test_default_minimum_side_finds_a_480_m_valley(self):
        coarse = fbz.find_buildable(snapshot(valley))
        self.assertEqual(coarse["summary"]["candidates_found"], 1)
        result, _ = reviewed(valley)
        candidate, = result["candidates"]
        self.assertGreaterEqual(candidate["x0_m"], 590 - 8)
        self.assertLessEqual(candidate["x1_m"], 1070 + 8)
        self.assertGreaterEqual(candidate["x1_m"] - candidate["x0_m"], 320)

    def test_cliffs_accepted_by_the_coarse_pass_are_removed_at_8_m(self):
        coarse = fbz.find_buildable(snapshot(cliffs))
        self.assertGreaterEqual(coarse["summary"]["terrace_candidates_found"], 1)
        result, calls = reviewed(cliffs)
        self.assertEqual((result["ok"], result["candidates"], result["terrace_candidates"]), (True, [], []))
        self.assertEqual(len(result["review_rejected"]), coarse["summary"]["terrace_candidates_found"])
        for call in calls:  # 端点约定：正方形窗口、边长至少 64 m
            self.assertEqual(call["x1"] - call["x0"], call["z1"] - call["z0"])
            self.assertGreaterEqual(call["x1"] - call["x0"], 64)
            self.assertEqual((call["x1"] - call["x0"]) / call["resolution"], 8)

    def test_a_bridge_without_windowed_terrain_never_counts_as_reviewed(self):
        result, _ = reviewed(flat, windowed=False)
        self.assertEqual((result["ok"], result["status"], result["candidates"]), (False, "REVIEW_INCOMPLETE", []))
        self.assertEqual(len(result["review_unverified"]), 1)

    def test_unowned_tiles_are_listed_separately_as_purchases(self):
        tiles = [{"entity": {"index": i, "version": 1}, "owned": owned,
                  "bounds": {"minX": x, "minZ": 0, "maxX": x + 1120, "maxZ": 2240}}
                 for i, x, owned in ((1, 0, True), (2, 1120, False))]
        result = fbz.find_buildable(snapshot(flat, map_tiles={"totalMatches": 2, "tiles": tiles}))
        owned, = result["candidates"]
        self.assertEqual((owned["x0_m"], owned["x1_m"]), (0, 1120))
        purchase, = result["purchase_candidates"]
        self.assertEqual((purchase["x0_m"], purchase["x1_m"], purchase["tiles_to_buy"]), (1120, 2240, ["2:1"]))
        # 真实地块约 623.3 m，与 56 m 采样格不对齐：已购候选不得压到未购地块，相邻已购地块之间不留缝。
        side = 14336 / 23
        tiles = [{"entity": {"index": k, "version": 1}, "owned": k in (1, 2),
                  "bounds": {"minX": k * side, "minZ": 0, "maxX": (k + 1) * side, "maxZ": 2240}} for k in range(4)]
        data = snapshot(flat, map_tiles={"tiles": tiles})
        for windows in (None, fbz.live_windows(None, terrain_bridge(flat, []))):
            result = fbz.find_buildable(data, windows=windows)
            owned, = result["candidates"]
            self.assertEqual((owned["x0_m"], owned["x1_m"]), (672, 1848))  # 已购 623.3–1869.9 m，取整格 12–33
            self.assertEqual([(p["x0_m"], p["x1_m"], p["tiles_to_buy"]) for p in result["purchase_candidates"]],
                             [(0, 672, ["0:1"]), (1848, 2240, ["3:1"])])
        unknown = fbz.find_buildable(snapshot(flat))
        self.assertEqual(unknown["summary"]["tile_ownership"], "UNOBSERVABLE_MANUAL_CHECK")
        self.assertEqual(unknown["candidates"][0]["x1_m"], 2240)


if __name__ == "__main__":
    unittest.main()
