"""Regression coverage for the offline SeaRoc Next workbench."""
from argparse import Namespace
from base64 import b64decode
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "searoc_next.py"
sys.path.insert(0, str(SCRIPT.parent))
import searoc_next

CATALOG = SCRIPT.parents[1] / "docs" / "next" / "mod-catalog.json"
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 720"><text x="0" y="20">Label</text></svg>'


class WorkbenchHTML(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def attrs(self, tag, key):
        return [attrs[key] for name, attrs in self.elements if name == tag and key in attrs]


class SeaRocNextTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.out = self.root / "out"

    def write_json(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def command(self, *arguments):
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPT), "--out", str(self.out), *map(str, arguments)],
            cwd=self.root, capture_output=True, encoding="utf-8",
        )

    def page(self, *arguments):
        result = self.command(*arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        return (self.out / "index.html").read_text(encoding="utf-8")

    def test_catalogue_only_keeps_missing_inputs_visible(self):
        index = self.page()
        html = WorkbenchHTML(index)
        self.assertIn("本地文件工作台", index)
        self.assertIn("未载入场景", index)
        self.assertIn("未载入运营结果", index)
        self.assertEqual(len(html.attrs("article", "data-mod")), 32)
        self.assertEqual(set(html.attrs("select", "data-mod-filter")), {"priority", "domain"})
        self.assertEqual(html.attrs("img", "src"), [])
        self.assertEqual(html.attrs("script", "src"), [])
        self.assertTrue(all(url.startswith(("https://", "#")) for url in html.attrs("a", "href")))

    def test_demo_runs_all_four_producers_and_can_be_regenerated(self):
        index = self.page("--demo")
        html = WorkbenchHTML(index)
        self.assertIn("演示工作台", index)
        self.assertIn("路口车道与信号配合", index)
        self.assertIn("西门原街道", index)
        self.assertIn("交通瓶颈", index)
        self.assertEqual(len(html.attrs("button", "data-choose-scene")), 3)
        self.assertEqual(len(html.attrs("figure", "data-variant")), 9)
        self.assertEqual(len(html.attrs("img", "src")), 9)
        self.assertTrue(all(src.startswith("data:image/svg+xml;base64,") for src in html.attrs("img", "src")))
        self.assertEqual(len(html.attrs("article", "data-mod")), 32)
        self.assertEqual(len(list((self.out / "scenes").glob("*.svg"))), 9)
        self.assertEqual(len(list((self.out / "scenes").glob("*.json"))), 9)
        for name, key, count in (("streets.json", "profiles", 6), ("ops-demo.json", "events", 3),
                                 ("import-demo.json", "features", 3)):
            data = json.loads((self.out / name).read_text(encoding="utf-8"))
            self.assertEqual(len(data[key]), count, name)
        self.assertEqual(self.page("--demo"), index)

    def test_local_files_preserve_provenance_and_escape_untrusted_fields(self):
        injection = '</script><img src=x onerror=alert(1)>'
        self.write_json("scenes/east-hill-natural.json", {
            "scene": "east-hill", "variant": "natural", "title": injection, "placement_summary": {"basic": 1},
            "placements": [{"id": "P1", "tier": "basic", "label": injection,
                            "relative": {"chainage_m": 8, "setback_m": 2}}],
        }).with_suffix(".svg").write_text(SVG, encoding="utf-8")
        roads = self.write_json("real-road.json", {"profiles": [{"name": "本地断面", "width_m": 16,
                                "slots_left_to_right": [{"use": "general", "width_m": 3, "direction": "forward"}]}]})
        ops = self.write_json("real-ops.json", {"events": [{"title": "需求缺口", "severity": "urgent",
                               "detail": injection, "action": "分区核实"}]})
        imported = self.write_json("received.json", {"summary": {"feature_count": 1}, "features": [
            {"id": "actual-1", "geometry": {"type": "LineString"},
             "properties": {"layer": "networks", "name": injection}},
        ]})
        catalogue = self.write_json("custom.json", [{"name": injection, "domain": injection, "priority": "P0",
                                     "url": "javascript:alert(1)", "more": "https://example.com/a?x=1&y=2"}])
        mods = self.write_json("inventory.json", {
            "kind": "searoc_next_mod_inventory", "schema_version": 1, "playset": {"name": "现场组合"},
            "summary": {"configured_enabled": 1}, "mods": [{"key": "pdx:1", "name": "实际 MOD"}],
            "profiles": {"current": {"status": "READ", "mods": ["pdx:1"]}},
        })
        before = [path.read_bytes() for path in (roads, ops, imported, catalogue, mods)]
        index = self.page("--scenes", self.root / "scenes", "--streets", roads, "--ops", ops,
                          "--import-result", imported, "--mod-catalog", catalogue, "--mods", mods)
        html = WorkbenchHTML(index)
        for value in ("本地文件工作台", "本地断面", "需求缺口", "实际 MOD", "现场组合", "actual-1", "received.json", "路网"):
            self.assertIn(value, index)
        self.assertNotIn(injection, index)
        self.assertIn("&lt;/script&gt;", index)
        self.assertNotIn("javascript:alert", index)
        self.assertIn("https://example.com/a?x=1&y=2", html.attrs("a", "href"))
        self.assertEqual(len(html.attrs("img", "src")), 1)
        self.assertEqual(html.attrs("figure", "data-variant"), ["natural"])
        self.assertEqual(before, [path.read_bytes() for path in (roads, ops, imported, catalogue, mods)])

    def local_fixture(self, frame=100, deadlocks=1, **fields):
        self.write_json("logs/snapshot/audit_summary.json", {
            "save_id": "observed-local", "run_id": "local-run", "synthetic": False, "revision": 3,
            "identity_ok": True, "pipeline_ok": True, "coverage_complete": True,
            "sample_or_full": "full", "clock": {"load": ["local-load", 1], "frame": frame},
            "traffic_readings": {"deadlocks": deadlocks}, **fields,
        })

    def local_sources(self):
        self.local_fixture()
        self.write_json("game/.cache/Mods/playset_config.json", {
            "activePlaysetId": "10", "playsets": [{"id": "10", "presentation": {"name": "本地启用配置"},
            "mods": [{"source": "pdx_mods", "sourceId": "87190", "isEnabled": True}]}],
        })
        self.write_json("game/ModsData/RoadBuilder/road.json", {
            "Type": "RoadConfig", "Version": 5, "ID": "test-rb-road", "Name": "本地保存断面",
            "Category": "Road", "Addons": "HasUndergroundWaterPipes",
            "Lanes": [{"Version": 5, "GroupPrefabName": "RoadBuilder.LaneGroups.CarGroupPrefab",
                       "SectionPrefabName": "", "GroupOptions": {"Lane Width": "3m"}, "Invert": False}],
        })
        package = self.root / "game/Mods/Local/local.dll"
        package.parent.mkdir(parents=True)
        package.write_bytes(b"fixture binary")
        return package

    def test_local_builds_from_existing_producer_inputs_without_demo(self):
        package = self.local_sources()
        page = self.page("--local", "--logs-dir", self.root / "logs", "--user-dir", self.root / "game")
        self.assertIn("本机工作台", page)
        self.assertIn("本地启用配置", page)
        self.assertIn("本地保存断面", page)
        self.assertIn("车辆死锁", page)
        self.assertIn("核对受影响路段", page)
        self.assertNotIn("演示工作台", page)
        self.assertEqual(package.read_bytes(), b"fixture binary")

    def test_watch_uses_cached_modules_and_retains_page_through_atomic_failure(self):
        package = self.local_sources()
        settings = Namespace(out=self.out, user_dir=self.root / "game", road_builder=None,
                             logs_dir=self.root / "logs", mod_catalog=CATALOG, scenes=None, import_result=None, gallery=None)
        portal = searoc_next.LocalWorkbench(settings)
        with patch.object(portal, "read_mods", wraps=portal.read_mods) as load_mods, \
             patch.object(portal, "read_ops", wraps=portal.read_ops) as load_ops:
            self.assertTrue(portal.update(0))
            output = self.out / "index.html"
            original = output.read_bytes()
            original_mtime = output.stat().st_mtime_ns
            self.assertFalse(portal.update(1))
            self.assertFalse(portal.update(searoc_next.MOD_REFRESH_SECONDS))
            self.assertEqual(output.stat().st_mtime_ns, original_mtime)
            self.assertEqual((load_mods.call_count, load_ops.call_count), (1, 1))
            self.local_fixture(frame=110, deadlocks=0)
            with patch.object(Path, "replace", side_effect=PermissionError("fixture destination unavailable")):
                with self.assertRaises(PermissionError):
                    portal.update(searoc_next.MOD_REFRESH_SECONDS + 1)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(list(self.out.glob(".searoc-next-*.tmp")), [])
            self.assertTrue(portal.update(searoc_next.MOD_REFRESH_SECONDS + 2))
            updated = output.read_text(encoding="utf-8")
            self.assertIn("已恢复", updated)
            self.assertNotIn("核对受影响路段", updated)
            self.assertEqual((load_mods.call_count, load_ops.call_count), (1, 2))
            package.write_bytes(b"changed fixture binary")
            self.assertFalse(portal.update(searoc_next.MOD_REFRESH_SECONDS + 3))
            self.assertFalse(portal.update(searoc_next.MOD_REFRESH_SECONDS * 2))
            self.assertEqual(load_mods.call_count, 2)
            self.assertEqual(output.read_text(encoding="utf-8"), updated)

    def test_local_unbound_diagnostic_survives_watch_without_claiming_a_frame(self):
        self.local_sources()
        identity = {"save_id": "observed-local", "run_id": "local-run", "synthetic": False, "revision": 3}
        detail = {**identity, "issues": [{"code": "LOCAL_DIAGNOSTIC_FIXTURE", "severity": "warning"}]}
        source = self.write_json("logs/snapshot/audit_city_systems.json", detail)
        steps = {"city_systems": {"output": str(source)}}
        self.local_fixture(frame=100, deadlocks=0, steps=steps)
        page = self.page("--local", "--logs-dir", self.root / "logs", "--user-dir", self.root / "game")
        for label in ("专科详情待核时间绑定", "待核证据", "专科详情待绑定清单",
                      "audit_city_systems.json", "详情欠缺采样帧", "1 条待核发现"):
            self.assertIn(label, page)
        self.assertNotIn("LOCAL_DIAGNOSTIC_FIXTURE", page)

        opts = Namespace(out=self.out, user_dir=self.root / "game", road_builder=None,
                         logs_dir=self.root / "logs", mod_catalog=CATALOG, scenes=None, import_result=None, gallery=None)
        portal = searoc_next.LocalWorkbench(opts)
        portal.update(0)
        initial = portal.cache["ops"][1]
        notice, = initial["events"]
        self.assertEqual(notice["scope"], ("diagnostic", "unbound_details"))
        self.assertEqual(notice["status"], "diagnostic")
        self.assertNotIn("frame", notice)
        self.assertNotIn("latest", notice)
        self.assertNotIn("frame", initial["unbound_details"][0])

        self.local_fixture(frame=110, deadlocks=1, steps=steps)
        self.assertTrue(portal.update(1))
        ongoing = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("车辆死锁", ongoing)
        self.assertEqual(ongoing.count("专科详情待核时间绑定"), 1)

        self.write_json("logs/snapshot/audit_city_systems.json", {**detail, "frame": 120, "load": ["local-load", 1]})
        self.local_fixture(frame=120, deadlocks=1, steps=steps)
        self.assertTrue(portal.update(2))
        self.assertEqual(portal.cache["ops"][1]["unbound_details"], [])
        bound = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("LOCAL_DIAGNOSTIC_FIXTURE", bound)
        self.assertNotIn("专科详情待核时间绑定", bound)
        self.assertNotIn("专科详情待绑定清单", bound)


    def gallery_fixture(self):
        png = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z1S0AAAAASUVORK5CYII=")
        manifest = {"generator": "Placemaker", "status": "OFFLINE_DESIGN_ONLY", "samples": []}
        for key in ("west-gate-street", "waterfront-block", "east-hill-row"):
            name = key + ".png"
            spec = self.root / "gallery" / name
            spec.parent.mkdir(exist_ok=True)
            spec.write_bytes(png)
            manifest["samples"].append({"id": key, "files": {"preview": name}, "preview_px": [1, 1],
                                        "sha256": {"preview": sha256(png).hexdigest()}, "boxes": 4, "form": "rowhouse"})
        return self.write_json("gallery/gallery.json", manifest), manifest

    def test_optional_gallery_embeds_three_labelled_concept_images(self):
        gallery, _ = self.gallery_fixture()
        index = self.page("--gallery", gallery.parent)
        html = WorkbenchHTML(index)
        self.assertIn("Placemaker 概念体块", index)
        self.assertIn("离线生成的设计模型", index)
        self.assertEqual(len(html.attrs("img", "src")), 3)
        self.assertTrue(all(src.startswith("data:image/png;base64,") for src in html.attrs("img", "src")))
        self.assertTrue(all("概念模型" in label for label in html.attrs("img", "alt")))

    def test_gallery_rejects_unsafe_filename_wrong_type_and_oversize(self):
        gallery, manifest = self.gallery_fixture()
        sample = manifest["samples"][0]
        basename = sample["files"]["preview"]
        sample["files"]["preview"] = "../" + basename
        self.write_json("gallery/gallery.json", manifest)
        result = self.command("--gallery", gallery.parent)
        self.assertEqual(result.returncode, 1)
        self.assertIn("预览文件或哈希缺失", result.stderr)
        sample["files"]["preview"] = basename
        non_png = SVG.encode()
        (gallery.parent / basename).write_bytes(non_png)
        sample["sha256"]["preview"] = sha256(non_png).hexdigest()
        self.write_json("gallery/gallery.json", manifest)
        result = self.command("--gallery", gallery.parent)
        self.assertEqual(result.returncode, 1)
        self.assertIn("不是匹配哈希的 PNG", result.stderr)
        (gallery.parent / basename).write_bytes(b"0" * ((4 << 20) + 1))
        result = self.command("--gallery", gallery.parent)
        self.assertEqual(result.returncode, 1)
        self.assertIn("超过大小限制", result.stderr)
        self.assertFalse((self.out / "index.html").exists())


    def test_watch_requires_local(self):
        result = self.command("--watch")
        self.assertEqual(result.returncode, 2)
        self.assertIn("仅配合 --local 使用", result.stderr)
        self.assertFalse((self.out / "index.html").exists())

    def test_recovered_and_active_critical_events_keep_distinct_actions(self):
        path = self.write_json("events.json", {"events": [
            {"title": "恢复的故障", "status": "resolved", "change": "recovered",
             "severity": "urgent", "detail": "实际恢复", "action": "已过时的抢修指令"},
            {"title": "仍活动的故障", "status": "active", "severity": "urgent",
             "detail": "仍待处置", "action": "当前有效的抢修指令"},
        ]})
        index = self.page("--ops", path)
        html = WorkbenchHTML(index)
        self.assertEqual([name for name in html.attrs("article", "class") if "event" in name],
                         ["card event green", "card event red"])
        self.assertIn("已恢复", index)
        self.assertNotIn("已过时的抢修指令", index)
        self.assertIn("当前有效的抢修指令", index)


    def test_incorrect_scene_pair_fails_without_writing_index(self):
        self.write_json("scenes/east-hill-natural.json", {
            "scene": "west-gate", "variant": "natural", "placements": [],
        }).with_suffix(".svg").write_text(SVG, encoding="utf-8")
        result = self.command("--scenes", self.root / "scenes")
        self.assertEqual(result.returncode, 1)
        self.assertIn("与文件名不符", result.stderr)
        self.assertFalse((self.out / "index.html").exists())

    def test_demo_and_actual_results_are_separate(self):
        path = self.write_json("actual.json", {"events": []})
        result = self.command("--demo", "--ops", path)
        self.assertEqual(result.returncode, 2)
        self.assertIn("须分别生成", result.stderr)

    def test_invalid_event_schema_fails(self):
        path = self.write_json("wrong.json", {"events": {}})
        result = self.command("--ops", path)
        self.assertEqual(result.returncode, 1)
        self.assertIn("events 需要对象数组", result.stderr)
        self.assertFalse((self.out / "index.html").exists())


if __name__ == "__main__":
    unittest.main()
