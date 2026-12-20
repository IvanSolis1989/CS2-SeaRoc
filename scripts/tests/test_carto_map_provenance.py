"""Verify current map receipts only cover the identity-checked snapshot."""

from base64 import b64decode
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import render_dashboard as dashboard
import render_planning_map as planning_map


class CartoMapProvenanceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.identity = {"save_id": "current-save", "run_id": "current-run",
                         "synthetic": True, "revision": 3}
        self.snapshot = self.root / "snapshot.json"
        self.snapshot.write_text(json.dumps({"city": "Current City", **self.identity, "roads": [
            {"id": "current-road", "class": "local", "points": [[0, 0], [80, 0]]},
        ]}), encoding="utf-8")
        self.receipt = self.root / "map_receipt.json"
        self.current_map = self.root / "from_snapshot.png"
        self.current_map.write_bytes(b"current snapshot renderer output")
        self.lightweight_result = {"png": str(self.current_map), "svg": None, "synthetic": True}
        self.args = ["--input", str(self.snapshot), "--out-dir", str(self.root), "--out", str(self.receipt),
                     "--save-id", "current-save", "--run-id", "current-run", "--synthetic", "true",
                     "--revision", "3"]

    def assert_current_map(self, lightweight):
        result = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["renderer"], "lightweight_matplotlib_fallback")
        self.assertEqual(result["map_source"], "snapshot")
        self.assertEqual(Path(result["map_path"]), self.current_map)
        self.assertEqual(result["size_bytes"], self.current_map.stat().st_size)
        self.assertTrue(result["synthetic_banner_in_figure"])
        for field, value in self.identity.items():
            self.assertEqual(result["identity"][field], value)
        self.assertEqual(lightweight.call_args.args[0]["roads"][0]["id"], "current-road")
        return result

    def test_matching_snapshot_identity_uses_normal_renderer(self):
        with patch.object(planning_map, "render_lightweight", return_value=self.lightweight_result) as lightweight:
            self.assertEqual(planning_map.main(self.args), 0)
        self.assertEqual(self.assert_current_map(lightweight)["carto_status"], "NOT_REQUESTED")

    def test_external_carto_exports_remain_reference_even_with_matching_labels(self):
        cases = {"unbound": None, "matching_claim": self.identity,
                 "mismatching_claim": {**self.identity, "save_id": "other-save"}}
        for name, claim in cases.items():
            with self.subTest(name=name):
                carto = self.root / name
                carto.mkdir()
                foreign_map = carto / "foreign.png"
                foreign_map.write_bytes(b"foreign Carto renderer output")
                if claim is not None:
                    (carto / "map_receipt.json").write_text(json.dumps(claim), encoding="utf-8")
                with (patch.dict(sys.modules, {"rasterio": object()}),
                      patch.object(planning_map, "_try_carto", return_value=str(foreign_map), create=True) as direct,
                      patch.object(planning_map, "render_lightweight", return_value=self.lightweight_result) as lightweight):
                    self.assertEqual(planning_map.main([*self.args, "--carto-dir", str(carto)]), 0)
                direct.assert_not_called()
                self.assertEqual(self.assert_current_map(lightweight)["carto_status"], "UNVERIFIED_REFERENCE_ONLY")

    def test_mismatched_snapshot_identity_blocks_even_with_carto_argument(self):
        with patch.object(planning_map, "render_lightweight") as lightweight:
            args = [*self.args[:-1], "4", "--carto-dir", str(self.root / "external")]
            self.assertEqual(planning_map.main(args), 2)
        lightweight.assert_not_called()
        result = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertEqual(result["code"], "REVISION_MISMATCH")
        self.assertNotIn("map_path", result)

    def test_cli_identity_cannot_relabel_anonymous_or_unversioned_snapshot(self):
        original = json.loads(self.snapshot.read_text(encoding="utf-8"))
        for missing_fields in (self.identity.keys(), ("revision",)):
            with self.subTest(missing_fields=list(missing_fields)):
                payload = {field: value for field, value in original.items() if field not in missing_fields}
                self.snapshot.write_text(json.dumps(payload), encoding="utf-8")
                with patch.object(planning_map, "render_lightweight", return_value=self.lightweight_result) as render:
                    self.assertEqual(planning_map.main(self.args), 0)
                result = json.loads(self.receipt.read_text(encoding="utf-8"))
                self.assertEqual(result["map_source"], "unbound_snapshot")
                self.assertEqual(result["status"], "UNVERIFIED_REFERENCE_ONLY")
                self.assertCountEqual(result["source_missing_fields"], missing_fields)
                self.assertFalse(result["dashboard_eligible"])
                self.assertTrue(render.call_args.kwargs["reference_only"])

    def test_dashboard_rejects_external_receipt_and_embeds_regenerated_snapshot_map(self):
        options = dict(profile_path=self.root / "profile.json", summary_path=self.root / "summary.json",
                       timeseries_path=self.root / "timeseries.jsonl", maps_dir=self.root,
                       decisions_path=self.root / "decisions.json", map_receipt_path=self.receipt, **self.identity)
        external_receipt = {"ok": True, "map_path": str(self.current_map), **self.identity}
        external_sources = (
            {"renderer": "cs2_carto_citymap"},
            {"renderer": "cs2_carto_citymap", "map_source": "snapshot"},
            {"renderer": "lightweight_matplotlib_fallback", "map_source": "external_carto"},
        )
        for provenance in external_sources:
            with self.subTest(provenance=provenance):
                self.receipt.write_text(json.dumps({**external_receipt, **provenance}), encoding="utf-8")
                ctx = dashboard.collect(**options)
                self.assertIsNone(ctx["map"])
                self.assertIn("MAP_RECEIPT_SOURCE_UNVERIFIED", {item["code"] for item in ctx["identity_issues"]})
                html = dashboard.render_html(ctx)
                self.assertNotIn("data:image/png;base64,", html)
                self.assertIn("从当前输入快照重新出图", html)

        self.assertEqual(planning_map.main([*self.args, "--dpi", "20"]), 0)
        current_receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        current_map = Path(current_receipt["map_path"])
        current = dashboard.collect(**options)
        self.assertTrue(current["identity_ok"], current["identity_issues"])
        self.assertEqual(b64decode(current["map"]["data_uri"].split(",", 1)[1]), current_map.read_bytes())

        del current_receipt["map_source"]
        self.receipt.write_text(json.dumps(current_receipt), encoding="utf-8")
        legacy = dashboard.collect(**options)
        self.assertTrue(legacy["identity_ok"], legacy["identity_issues"])
        self.assertEqual(legacy["map"]["name"], current_map.name)

    def test_repeated_renders_preserve_first_map_at_the_same_timestamp(self):
        data = {"city": "Current City", "roads": [
            {"id": "current-road", "class": "local", "points": [[0, 0], [80, 0]]},
        ]}
        with patch.object(planning_map, "datetime") as clock:
            clock.now.return_value = datetime(2027, 3, 1, 12, 0)
            first = planning_map.render_lightweight(data, self.root, name="current", dpi=20, svg=True)
            first_png, first_svg = Path(first["png"]), Path(first["svg"])
            first_contents = first_png.read_bytes(), first_svg.read_bytes()
            data["roads"][0]["points"] = [[0, 0], [80, 80]]
            second = planning_map.render_lightweight(data, self.root, name="current", dpi=20, svg=True)
        second_png, second_svg = Path(second["png"]), Path(second["svg"])
        self.assertNotEqual(first_png, second_png)
        self.assertEqual(first_png.stem, first_svg.stem)
        self.assertEqual(second_png.stem, second_svg.stem)
        self.assertEqual((first_png.read_bytes(), first_svg.read_bytes()), first_contents)
        self.assertTrue(second_png.is_file() and second_svg.is_file())

    def test_chinese_labels_have_no_missing_glyphs_with_local_cjk_fonts(self):
        import matplotlib
        from matplotlib import font_manager

        known = {"Microsoft YaHei", "Noto Sans CJK SC", "Noto Sans SC", "PingFang SC", "SimHei"}
        if not known.intersection(font_manager.get_font_names()):
            self.skipTest("No supported Chinese font installed for the glyph rendering check")
        original_family = list(matplotlib.rcParams["font.family"])
        with warnings.catch_warnings(record=True) as recorded:
            warnings.simplefilter("always")
            self.assertEqual(planning_map.main([*self.args, "--title", "新港规划审计图", "--dpi", "35", "--svg"]), 0)
        missing_glyphs = [str(item.message) for item in recorded if "Glyph" in str(item.message)]
        self.assertEqual(missing_glyphs, [])
        result = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertTrue(result["cjk_font_families"])
        self.assertTrue(Path(result["map_path"]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn("新港规划审计图", Path(result["svg_path"]).read_text(encoding="utf-8"))
        self.assertEqual(matplotlib.rcParams["font.family"], original_family)

    def test_no_local_cjk_font_reports_the_rendering_limitation(self):
        from matplotlib import font_manager

        with (patch.object(font_manager, "get_font_names", return_value=["DejaVu Sans"]),
              warnings.catch_warnings(record=True) as recorded):
            warnings.simplefilter("always")
            self.assertEqual(planning_map.main([*self.args, "--dpi", "20"]), 0)
        result = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertEqual(result["cjk_font_families"], [])
        self.assertIn("中文", result["font_note"])
        self.assertIn(result["font_note"], [str(item.message) for item in recorded])


if __name__ == "__main__":
    unittest.main()
