import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import next_mods


class NextModsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.game = self.root / "game"
        self.catalog = self.root / "catalog.json"
        self.catalog.write_text(json.dumps([
            {"name": "TLE", "url": "https://mods.paradoxplaza.com/mods/128911/Windows",
             "domain": "道路", "mode": "隔离"},
            {"name": "TTE", "url": "https://mods.paradoxplaza.com/mods/125342/Windows",
             "domain": "道路", "mode": "隔离"},
            {"name": "Carto", "url": "https://mods.paradoxplaza.com/mods/87428/Windows",
             "domain": "数据", "mode": "文件"},
            {"name": "Find It", "url": "https://mods.paradoxplaza.com/mods/77240/Windows",
             "domain": "造景", "mode": "观察"},
        ]), encoding="utf-8")
        self.playset_id = "9098e40f-3d17-4ad2-aa01-9c9c7ab1543e"

    def write_file(self, name, contents):
        path = self.game / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        return path

    def write_json(self, name, data):
        return self.write_file(name, json.dumps(data).encode())

    def write_playset(self, *settings):
        self.write_json(next_mods.PLAYSET, {
            "activePlaysetId": self.playset_id,
            "playsets": [
                {"id": "100", "mods": [
                    {"source": "pdx_mods", "sourceId": "93566", "isEnabled": True}
                ]},
                {"id": self.playset_id, "presentation": {"name": "Fixture"},
                 "mods": [{"source": "pdx_mods", "sourceId": key, "isEnabled": enabled}
                          for key, enabled in settings]},
            ],
            "token": "DO_NOT_EXPORT",
        })

    def scan(self):
        return next_mods.inventory(self.game, self.catalog)

    def test_playset_cache_binary_and_log_are_separate(self):
        self.write_playset(("128911", True), ("125342", False))
        self.write_json(next_mods.METADATA_SOURCES[0], {"items": [
            {"source": "pdx_mods", "id": "128911", "version": "7", "userModVersion": "2.0.0",
             "displayName": "Signal Test", "dependencies": []},
        ]})
        self.write_file(".cache/Mods/pdx_mods/128911_7/TLE.dll", b"current")
        self.write_file(".cache/Mods/pdx_mods/128911_6/TLE.dll", b"old")
        self.write_file(".cache/pdx_mods/mods_subscribed/22222_1/Dormant.dll", b"cached only")
        self.write_file("Mods/CS2MCP/CS2MCP.dll", b"local bridge")
        self.write_file("Mods/CS2MCP/private.key", b"DO_NOT_EXPORT")
        self.write_file("Logs/Modding.log", (
            "[2026-12-01 10:20:30,123] [INFO] Modding runtime: Builtin\n"
            "======= Active Playset =======\nFixture (12345)\n======= Enabled Mods =======\n"
            "- Signal Test v2.0.0 (128911)\n[2026-12-01 10:20:31,123] [INFO] Mods registered in 1ms\n"
            "[2026-12-01 10:20:31,123] [INFO] Loaded additional Burst code X:/pdx_mods/128911_7/TLE.dll\n"
            "DO_NOT_EXPORT\n").encode())
        self.write_file("Logs/CS2MCP.log", (
            "[2026-12-01 10:20:31,123] [INFO] CS2MCP 0.9.0-searoc.8 loading, registering bridge systems\n"
        ).encode())

        result = self.scan()
        rows = {row["key"]: row for row in result["mods"]}
        self.assertEqual(result["summary"]["configured_enabled"], 1)
        self.assertEqual(result["summary"]["cached_packages"], 3)
        self.assertFalse(rows["pdx:125342"]["configured_enabled"])
        self.assertTrue(rows["pdx:125342"]["in_playset"])
        self.assertFalse(rows["pdx:22222"]["configured_enabled"])
        self.assertFalse(rows["pdx:22222"]["in_playset"])
        self.assertEqual(rows["pdx:22222"]["load_evidence"], [])
        self.assertIsNone(rows["local:cs2mcp"]["configured_enabled"])
        self.assertEqual(rows["local:cs2mcp"]["load_evidence"][0]["version"], "0.9.0-searoc.8")
        self.assertEqual(rows["pdx:128911"]["load_evidence"][1]["revision"], "7")
        self.assertEqual(rows["pdx:128911"]["packages"][1]["artifacts"][0]["sha256"],
                         hashlib.sha256(b"current").hexdigest())
        self.assertIsNone(result["log_session"]["matches_configured_playset"])
        self.assertTrue(result["log_session"]["matches_configured_playset_name"])
        self.assertEqual(result["recovery"]["enabled_order"], ["pdx:128911"])
        self.assertEqual(len(result["recovery"]["configured_packages"]), 2)
        self.assertIn("DEPENDENCY_NOT_ENABLED", {issue["code"] for issue in result["issues"]})
        self.assertNotIn("DO_NOT_EXPORT", json.dumps(result))
        self.assertNotIn("private.key", json.dumps(result))

    def test_conflict_and_independent_profiles(self):
        self.write_playset(("125342", True), ("128911", True), ("131571", True),
                           ("80095", True), ("74604", True), ("87190", True))
        result = self.scan()
        issues = {issue["code"]: issue for issue in result["issues"]}
        self.assertEqual(issues["TRAFFIC_SIGNAL_VARIANTS_EXCLUSIVE"]["mods"],
                         ["pdx:128911", "pdx:131571", "pdx:125342"])
        self.assertIn("TRAFFIC_NATIVE_LANE_OWNERSHIP_RISK", issues)
        self.assertIn("ANARCHY_NATIVE_VALIDATION_RISK", issues)
        self.assertIn("SHARED_ASSET_OR_SAVE_DEPENDENCY_REVIEW", issues)
        self.assertIn("pdx:87190", result["profiles"]["production"]["retain_pending_save_dependency_review"])
        self.assertIn("pdx:87428", result["profiles"]["data"]["mods"])
        self.assertIn("pdx:77240", result["profiles"]["art"]["mods"])
        self.assertIn(["pdx:128911", "pdx:74417"], result["profiles"]["traffic"]["signal_alternatives"])

    def test_missing_config_and_duplicate_rows_are_unknown(self):
        self.write_file(".cache/Mods/pdx_mods/125342_1/TTE.dll", b"payload")
        result = self.scan()
        row = next(item for item in result["mods"] if item["key"] == "pdx:125342")
        self.assertIsNone(row["configured_enabled"])
        self.assertIsNone(result["summary"]["configured_enabled"])
        self.write_playset(("125342", True), ("125342", False))
        result = self.scan()
        row = next(item for item in result["mods"] if item["key"] == "pdx:125342")
        self.assertIsNone(row["configured_enabled"])
        self.assertEqual(result["playset"]["status"], "PARTIAL_UNVERIFIED")
        self.assertEqual(result["recovery"]["configured_packages"], [])

    def test_last_moded_session_and_cache_conflict(self):
        self.write_playset(("128911", True))
        for path, revision in zip(next_mods.METADATA_SOURCES, ("7", "8")):
            self.write_json(path, {"items": [
                {"source": "pdx_mods", "id": "128911", "version": revision,
                 "dependencies": []},
            ]})
        self.write_file("Logs/Modding.log", (
            "[2026-12-01 10:20:30,123] [INFO] Modding runtime: Builtin\n"
            "======= Active Playset =======\nPrevious (12345)\n======= Enabled Mods =======\n"
            "- Old v1 (10000)\n[2026-12-01 10:20:30,123] [INFO] Mods registered in 1ms\n"
            "[2026-12-02 10:20:30,123] [INFO] Modding runtime: Builtin\n"
            "======= Active Playset =======\nAnother (12346)\n======= Enabled Mods =======\n"
            "- Signal Test v2.0.0 (128911)\n").encode())
        result = self.scan()
        rows = {row["key"]: row for row in result["mods"]}
        self.assertNotIn("pdx:10000", rows)
        self.assertFalse(result["log_session"]["matches_configured_playset_name"])
        self.assertFalse(result["log_session"]["mods_registered"])
        self.assertEqual(rows["pdx:128911"]["cache_metadata"]["status"], "CONFLICTING_CACHE_METADATA")
        self.assertIsNone(rows["pdx:128911"]["cache_metadata"]["selected"])

    def test_matches_public_zip_main_dll_without_claiming_subscription(self):
        self.write_playset()
        expected = (
            ("Carto", "Carto.dll", "87428"),
            ("InfoLoom", "InfoLoomTwo.dll", "91433"),
            ("BuildingUse", "BuildingUse.dll", "94762"),
            ("ResourceLocator", "ResourceLocator.dll", "99048"),
            ("AdvancedLineTool", "LineTool.dll", "75816"),
            ("TreeController", "Tree_Controller.dll", "75993"),
            ("Placemaker", "v2.0.5/Placemaker.dll", "163638"),
            ("ExtraDetailingTools", "ExtraDetailingTools.dll", "80528"),
        )
        for folder, binary, _ in expected:
            self.write_file(f"Mods/{folder}/{binary}", b"fixture")
        self.write_file("Mods/InfoLoomTwo/0Harmony.dll", b"not sufficient")
        report = self.scan()
        rows = {row["key"]: row for row in report["mods"]}
        for folder, binary, pdx_id in expected:
            local = rows[f"local:{folder.casefold()}"]
            self.assertIsNone(local["configured_enabled"])
            self.assertFalse(local["in_playset"])
            self.assertEqual(local["local_release_source"], {
                "status": "INFERRED_FROM_NAMES", "pdx_key": f"pdx:{pdx_id}",
                "pdx_url": f"https://mods.paradoxplaza.com/mods/{pdx_id}/Windows",
                "matched_artifacts": [f"Mods/{folder}/{binary}"],
            })
        self.assertEqual(rows["local:infoloomtwo"]["local_release_source"]["status"],
                         "PACKAGE_NAME_ONLY_UNVERIFIED")
        self.assertFalse(any(row["key"] == "pdx:75816" for row in report["mods"]))
        self.assertEqual(len(report["recovery"]["local_release_sources"]), 9)

    def test_local_and_pdx_logs_and_packages_are_separate(self):
        self.write_playset(("87428", False))
        self.write_file("Mods/Carto/Carto.dll", b"local")
        self.write_file(".cache/Mods/pdx_mods/87428_7/Carto.dll", b"pdx")
        prefix = "<USER_HOME>/AppData/LocalLow/Colossal Order/Cities Skylines II/"
        self.write_file("Logs/Modding.log", (
            "[2026-12-01 10:20:30,123] [INFO] Modding runtime: Builtin\n"
            "[2026-12-01 10:20:30,123] [INFO] Loaded additional Burst code "
            f"{prefix}Mods/Carto/Carto_win_x86_64.dll\n"
            "[2026-12-01 10:20:30,124] [INFO] Loaded additional Burst code "
            f"{prefix}.cache/Mods/pdx_mods/87428_7/Carto_win_x86_64.dll\n"
            "[2026-12-01 10:20:30,125] [INFO] Loaded additional Burst code "
            f"{prefix}Mods/Example_win_x86_64.dll\n"
            "[2026-12-01 10:20:30,126] [INFO] Loaded additional Burst code "
            f"{prefix}.cache/Mods/Mods/Unrelated/Tool_win_x86_64.dll\n"
        ).encode())
        report = self.scan()
        rows = {row["key"]: row for row in report["mods"]}
        self.assertEqual(rows["local:carto"]["load_evidence"], [{
            "kind": "LOCAL_BURST_CODE_LOADED", "source": "Logs/Modding.log",
            "path": "Mods/Carto/Carto_win_x86_64.dll",
        }])
        self.assertEqual(rows["pdx:87428"]["load_evidence"], [{
            "kind": "BURST_CODE_LOADED", "source": "Logs/Modding.log", "revision": "7",
        }])
        self.assertIn("local:example", rows)
        self.assertNotIn("local:unrelated", rows)
        self.assertFalse(rows["pdx:87428"]["configured_enabled"])
        self.assertEqual(report["recovery"]["enabled_order"], [])
        self.assertNotIn("Redacted", json.dumps(report))
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("LOCAL_AND_PDX_RELEASE_COPIES", codes)
        self.assertIn("LOCAL_AND_PDX_BURST_REPORTED", codes)

    def test_compare_and_protect_sources(self):
        self.write_playset(("128911", True))
        original = self.write_file(".cache/Mods/pdx_mods/128911_7/TLE.dll", b"before")
        before_out = self.root / "before.json"
        args = ["inventory", "--user-dir", str(self.game), "--catalog", str(self.catalog)]
        self.assertEqual(next_mods.main([*args, "--output", str(before_out)]), 0)
        self.write_playset(("128911", False))
        original.write_bytes(b"after")
        after_out = self.root / "after.json"
        self.assertEqual(next_mods.main([*args, "--output", str(after_out)]), 0)

        diff_out = self.root / "diff.json"
        self.assertEqual(next_mods.main(["compare", str(before_out), str(after_out),
                                         "--output", str(diff_out)]), 0)
        report = json.loads(diff_out.read_text(encoding="utf-8"))
        self.assertEqual(report["kind"], next_mods.DIFF)
        self.assertEqual(len(report["changed"]), 1)
        self.assertEqual(report["changed"][0]["changes"]["configured_enabled"],
                         {"before": True, "after": False})
        self.assertIn("packages", report["changed"][0]["changes"])
        for blocked in (original, self.game / "arbitrary.json", before_out):
            with self.assertRaises(SystemExit) as exc, contextlib.redirect_stderr(io.StringIO()):
                next_mods.main([*args, "--output", str(blocked)])
            self.assertEqual(exc.exception.code, 2)
        self.assertEqual(original.read_bytes(), b"after")
        self.assertFalse((self.game / "arbitrary.json").exists())


if __name__ == "__main__":
    unittest.main()
