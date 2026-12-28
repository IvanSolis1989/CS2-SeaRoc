"""Offline import contracts exercised with Carto and InfoLoom 3-shaped exports."""
import builtins
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import next_import


HAS_PROJ = importlib.util.find_spec("pyproj") is not None
HAS_GPKG = all(importlib.util.find_spec(module) is not None for module in ("pyogrio", "shapely", "pyproj"))
ROOT = Path(__file__).resolve().parents[2]


class ImportTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name, value):
        target = self.folder / name
        target.write_text(value, encoding="utf-8-sig")
        return target

    def carto(self, positions, *, name="Network_Centerline.json", crs=None):
        document = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "geometry": {"type": "LineString", "coordinates": positions},
                 "properties": {"Name": "东门", "Form": "Elevated", "Elevation": 42}, "id": 7},
                {"type": "Feature", "geometry": None, "properties": None},
            ],
        }
        if crs:
            document["crs"] = {"type": "name", "properties": {"name": crs}}
        return self.write(name, json.dumps(document, ensure_ascii=False))

    def test_carto_bom_layer_name_z_and_unknown_geometry(self):
        source = self.carto([[121.56, 25.04, 41], [121.57, 25.04, 43]])
        output = next_import.build_import([self.folder])
        summary, features = output["summary"], output["features"]
        self.assertEqual(summary["geometry_frame"], "OGC:CRS84")
        self.assertEqual(summary["evidence_class"], "OFFLINE_REFERENCE_ONLY")
        self.assertFalse(summary["same_frame_verified"])
        self.assertIn("carto_export_date", summary["missing"])
        layer = summary["spatial_sources"][0]["layers"][0]
        self.assertEqual(layer["source_crs_basis"], "rfc7946_default_unverified")
        self.assertEqual(layer["vertical_layers"], {"elevated": 1, "unknown": 1})
        self.assertEqual(layer["missing"], {"geometry": 1})
        self.assertEqual(features[0]["geometry"]["coordinates"][1], [121.57, 25.04, 43])
        self.assertEqual(features[0]["properties"]["Name"], "东门")
        self.assertEqual(features[0]["id"], 7)
        self.assertEqual(summary["spatial_sources"][0]["file"], str(source))
        self.assertIsNone(features[1]["geometry"])

    def test_no_guess_for_unprojected_geojson(self):
        source = self.carto([[800, -230, 41], [808, -230, 43]])
        with self.assertRaisesRegex(next_import.ImportFailure, "invalid WGS84"):
            next_import.build_import([source])
        result = next_import.build_import([source], registration={
            "mode": "game_local", "source_vertical_axis": "opposite_game_z",
        })
        self.assertEqual(result["summary"]["geometry_frame"], "CS2_GAME_XZ")
        self.assertEqual(result["features"][0]["geometry"]["coordinates"],
                         [[800, 230, 41], [808, 230, 43]])

    @unittest.skipUnless(HAS_PROJ, "optional pyproj unavailable")
    def test_utm_projection_and_control_point_alignment_with_reflection(self):
        source = self.carto([[500000, 0, 10], [500050, 65, 12]], crs="EPSG:32631")
        geographic = next_import.build_import([source])
        self.assertAlmostEqual(geographic["features"][0]["geometry"]["coordinates"][0][0], 3, places=9)
        self.assertAlmostEqual(geographic["features"][0]["geometry"]["coordinates"][0][1], 0, places=9)
        config = {
            "mode": "control_points", "working_crs": "EPSG:32631", "max_error_m": 0.1,
            "orientation": "opposite_handedness",
            "anchors": [
                {"source": [500000, 0], "game": [10, 20]},
                {"source": [500000, 100], "game": [10, -80]},
                {"source": [500100, 0], "game": [110, 20]},
            ],
        }
        result = next_import.build_import([source], registration=config)
        self.assertEqual(result["summary"]["geometry_frame"], "CS2_GAME_XZ")
        self.assertAlmostEqual(result["summary"]["registration"]["max_residual_m"], 0, places=9)
        x, z, elevation = result["features"][0]["geometry"]["coordinates"][1]
        self.assertAlmostEqual(x, 60)
        self.assertAlmostEqual(z, -45)
        self.assertEqual(elevation, 12)
        with self.assertRaisesRegex(next_import.ImportFailure, "residual"):
            next_import.build_import([source], registration=dict(config, orientation="same_handedness"))
        with self.assertRaisesRegex(next_import.ImportFailure, "conflicts with declared CRS"):
            next_import.build_import([source], registration=dict(config, source_crs="EPSG:32632"))
        config["anchors"][2]["source"] = [500000, 200]
        with self.assertRaisesRegex(next_import.ImportFailure, "collinear"):
            next_import.build_import([source], registration=config)

    @unittest.skipUnless(HAS_GPKG, "optional GeoPackage reader dependencies unavailable")
    def test_actual_geopackage_vector_layers_fid_and_z(self):
        from pyogrio.raw import write
        from shapely import to_wkb
        from shapely.geometry import LineString, Point
        import numpy as np

        source = self.folder / "carto-conversion.gpkg"
        pos = [500000, 0, 44]
        write(source, np.array([to_wkb(LineString([pos, [500050, 0, 47]]))], dtype=object),
              [np.array(["Tunnel"], dtype=object)], ["Form"], layer="Network_Centerline",
              driver="GPKG", crs="EPSG:32631", geometry_type="LineString Z")
        write(source, np.array([to_wkb(Point(*pos))], dtype=object),
              [np.array(["医院"], dtype=object)], ["Name"], layer="POI_Location",
              driver="GPKG", crs="EPSG:32631", geometry_type="Point Z", append=True)
        summary = next_import.build_import([source])
        self.assertEqual(summary["summary"]["feature_count"], 2)
        self.assertEqual([layer["layer"] for layer in summary["summary"]["spatial_sources"][0]["layers"]],
                         ["networks", "poi"])
        self.assertEqual(summary["features"][0]["properties"]["vertical_layer"], "tunnel")
        self.assertEqual(summary["features"][0]["id"], 1)
        x, y, elevation = summary["features"][1]["geometry"]["coordinates"]
        self.assertAlmostEqual(x, 3, places=9)
        self.assertAlmostEqual(y, 0, places=9)
        self.assertEqual(elevation, 44)

    def test_missing_optional_crs_dependency_is_actionable(self):
        source = self.carto([[500000, 0], [500050, 65]], crs="EPSG:32631")
        original_import = builtins.__import__

        def no_proj(name, *args, **kwargs):
            if name == "pyproj":
                raise ImportError("offline test")
            return original_import(name, *args, **kwargs)
        with patch("builtins.__import__", side_effect=no_proj):
            with self.assertRaisesRegex(next_import.ImportFailure, "optional dependency pyproj"):
                next_import.build_import([source])

    def test_infoloom_source_scope_time_rows_units_and_distinct_denominators(self):
        self.write("workforce_特拉普_20310102_031400.csv",
                   "level,total,worker,unemployed,unemploymentRate,employable,outside,underemployed,homeless\n"
                   "Uneducated,100,36,64,70,00,82,6,1,2\nTotals,330,254,76,25.45,300,8,2,5\n")
        self.write("workplaces_特拉普_20310102_031402.csv",
                   "level,total,service,commercial,leisure,extractor,industrial,office,employee,open,commuter\n"
                   "0,100,5,1,2,3,65,24,101,-1,4\n-1,251,20,10,3,5,114,99,250,1,5\n"
                   "-2,19,2,1,1,1,9,5,0,0,0\n")
        result = next_import.build_import(infoloom_paths=[self.folder], infoloom_scope="district:东山")
        workforce, workplaces = result["summary"]["employment"]
        self.assertEqual(workforce["education"]["Uneducated"]["unemploymentRate"], 70.00)
        self.assertEqual(workforce["totals"]["unemployed"], 76)
        self.assertEqual(workforce["totals"]["unemploymentRate"], 25.45)
        self.assertEqual(workforce["units"]["unemploymentRate"], "percent")
        self.assertEqual(workforce["city_from_filename"], "特拉普")
        self.assertEqual(workforce["filename_timestamp"], "2031-01-02T03:14:00")
        self.assertEqual(workforce["timestamp_basis"], "game_or_fallback_wall_clock")
        self.assertEqual(workforce["scope"], "district:东山")
        self.assertEqual(workplaces["totals"]["open"], 1)
        self.assertEqual(workplaces["totals"]["total"], 251)
        self.assertEqual(workplaces["provider_counts"]["total"], 19)
        self.assertEqual(workplaces["provider_count_unit"], "providers")
        self.assertEqual(workplaces["education"]["Uneducated"]["open"], -1)
        self.assertFalse(result["summary"]["same_frame_verified"])
        self.assertIsNone(result["summary"]["geometry_frame"])

    def test_infoloom_fixed_name_and_blanks_are_not_zero(self):
        source = self.write("workforce.csv", "level,total,worker,unemployed\nTotals,15,,3\n")
        workforce = next_import.build_import(infoloom_paths=[source])["summary"]["employment"][0]
        self.assertIsNone(workforce["totals"]["worker"])
        self.assertIsNone(workforce["totals"]["unemploymentRate"])
        self.assertIsNone(workforce["filename_timestamp"])
        self.assertIn("total.worker", workforce["missing"])
        self.assertIn("scope", workforce["missing"])

    def test_demographics_uses_only_explicit_worker_total(self):
        source = self.write("demographics.csv", "grouping,label,total,work\n1yr,16,12,2\n"
                            "5yr,15-19,30,2\ntotals,Workers,25,\ntotals,Locals,113,\n")
        data = next_import.build_import(infoloom_paths=[source])["summary"]["employment"][0]
        self.assertEqual(data["demographic_workers"], 25)
        self.assertIsNone(data["totals"])

    def test_duplicate_or_malformed_rows_fail(self):
        for data in ("Totals,10,3\nTotals,11,4\n", "Totals,10,3,unexpected\n", "Totals,10,unread\n"):
            path = self.write("workforce.csv", "level,total,worker\n" + data)
            with self.subTest(data=data), self.assertRaises(next_import.ImportFailure):
                next_import.build_import(infoloom_paths=[path])

    def test_cli_refuses_to_overwrite_existing_output(self):
        source = self.write("workplaces.csv", "level,total,open\n-1,2,1\n")
        output = self.folder / "result.json"
        command = [sys.executable, "scripts/next_import.py", "--infoloom", str(source), "--output", str(output)]
        subprocess.run(command, cwd=ROOT, check=True, capture_output=True)
        original = output.read_bytes()
        second = subprocess.run(command, cwd=ROOT, capture_output=True)
        self.assertEqual(second.returncode, 2)
        self.assertEqual(output.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
