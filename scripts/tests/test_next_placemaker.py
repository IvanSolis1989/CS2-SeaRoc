from __future__ import annotations

import copy
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import next_placemaker as pm


CATALOG = {"lowrise": [{"id": "main-street"}, {"id": "brick-block"}, {"id": "nordic"}],
           "studio": ["parkline"], "defaults": {"shophouse": "main-street", "tower": "parkline"}}


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _png(width, height):
    h = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    pixels = (b"\x00" + b"\x00\x10\x20\xff" * width) * height
    return pm.PNG_SIGNATURE + _chunk(b"IHDR", h) + _chunk(b"IDAT", zlib.compress(pixels)) + _chunk(b"IEND", b"")


class NextPlacemakerTests(unittest.TestCase):
    def test_request_normalization_preserves_explicit_bounds_and_orientation(self):
        request = copy.deepcopy(pm.DEMO["west-gate-street"])
        request["view"] = {"azimuth": -36, "elevation": 29, "width": 512, "height": 384}
        normalized = pm.validate_request(request, CATALOG)
        self.assertEqual(normalized["plot"]["sides"], ["street", "party", "open", "corner"])
        self.assertEqual(normalized["view"], {"azimuth": -36, "elevation": 29, "width": 512, "height": 384, "level": 0})
        self.assertEqual(normalized["seed"], 13)
        self.assertNotIn("use", request["plot"])

    def test_rejects_unknown_modes_paths_and_numbers(self):
        basic = pm.DEMO["west-gate-street"]
        invalid = (
            dict(basic, style="../../other.js"),
            dict(basic, view={"width": True}),
            dict(basic, view={"elevation": float("inf")}),
            dict(basic, view={"height": 8192}),
            dict(basic, view={"uncapped": True}),
            dict(basic, view={"level": 3}),
            dict(basic, options="--block"),
            dict(basic, design={"props": "any"}),
            dict(basic, seed=-1),
            dict(basic, plot=dict(basic["plot"], form="link")),
            dict(basic, plot=dict(basic["plot"], sides=["street"] * 5)),
            dict(basic, plot=dict(basic["plot"], height=42)),
        )
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(ValueError):
                pm.validate_request(request, CATALOG)

    def test_duplicate_json_is_not_normalized_away(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "request.json"
            source.write_text('{"plot":{},"plot":{"override":1}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "重复"):
                pm._load_request(source)

    def test_verified_staging_ignores_resolver_shadows_and_rejects_changed_source(self):
        accepted = {"build.js": b"trusted", "lowrise/index.js": b"also trusted", "designs.json": b"{}"}
        fake_manifest = {rel: (len(content), hashlib.sha256(content).hexdigest()) for rel, content in accepted.items()}
        with tempfile.TemporaryDirectory() as tmp, patch.object(pm, "RUNTIME", fake_manifest):
            source, dest = Path(tmp) / "vendor" / "Generator", Path(tmp) / "trusted"
            for rel, content in accepted.items():
                path = source / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            (source / "lowrise.js").write_text("shadow", encoding="utf-8")
            (source / "package.json").write_text('{"main":"other.js"}', encoding="utf-8")
            self.assertEqual(pm._stage_generator(source.parent, dest), {})
            self.assertFalse((dest / "lowrise.js").exists())
            self.assertEqual((dest / "package.json").read_text(), '{"type":"commonjs"}')
            (source / "build.js").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "字节不匹配"):
                pm._stage_generator(source.parent, dest)
            self.assertEqual((dest / "build.js").read_bytes(), b"trusted")

    def test_launcher_uses_pinned_path_single_payload_and_sanitized_environment(self):
        request = pm.validate_request(pm.DEMO["west-gate-street"], CATALOG)
        root = Path(tempfile.gettempdir()).resolve()
        node = root / "node" / "node.exe"
        stage = root / "staging"
        mock = subprocess.CompletedProcess([], 0, stdout=b"ok", stderr=b"")
        with patch.dict(os.environ, {"NODE_OPTIONS": "--require malicious.js", "NODE_PATH": "injected"}):
            with patch.object(pm.subprocess, "run", return_value=mock) as call:
                self.assertEqual(pm._run_generator(node, stage, "preview", request), b"ok")
                args, kwargs = call.call_args
                call.assert_called_once()
                argv = args[0]
                self.assertEqual(argv[0], str(node))
                self.assertIn("--permission", argv)
                self.assertFalse(any(arg.startswith("--allow-fs-write") for arg in argv))
                self.assertEqual(argv[-3], str(stage / "build.js"))
                self.assertEqual(argv[-2], "--preview")
                self.assertFalse(argv[-1].startswith("-"))
                self.assertNotIn("NODE_OPTIONS", kwargs["env"])
                self.assertNotIn("NODE_PATH", kwargs["env"])
                self.assertFalse(kwargs["shell"])
                with self.assertRaisesRegex(ValueError, "只允许"):
                    pm._run_generator(node, stage, "block", request)
                call.assert_called_once()

    def test_png_and_massing_check_native_output_without_filling_missing_values(self):
        raw_png = _png(128, 128)
        pm._check_png(raw_png, 128, 128)
        with self.assertRaises(ValueError):
            pm._check_png(raw_png, 128, 256)
        with self.assertRaises(ValueError):
            pm._check_png(raw_png[:-1], 128, 128)
        expected = b'{"boxes":[{"x":0,"z":0,"w":8,"d":9,"h":10}],"ms":0}'
        self.assertEqual(pm._massing(expected)["boxes"][0]["h"], 10)
        with self.assertRaises(ValueError):
            pm._massing(b'{"boxes":[{"x":0}],"ms":0}')

    def test_invalid_output_leaves_no_gallery_and_source_output_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, dest = root / "source", root / "gallery"
            source.mkdir()
            request = dict(pm.DEMO["west-gate-street"], view={"width": 128, "height": 128})
            jobs = {"example": request}
            massing = b'{"boxes":[{"x":0,"z":0,"w":8,"d":9,"h":10}],"ms":0}'
            with patch.object(pm, "_stage_generator", return_value=CATALOG), \
                 patch.object(pm, "_node_executable", return_value=root / "node"), \
                 patch.object(pm, "_run_generator", side_effect=(massing, b"bad")):
                with self.assertRaisesRegex(ValueError, "PNG"):
                    pm.generate(source, dest, jobs)
            self.assertFalse(dest.exists())
            with self.assertRaisesRegex(ValueError, "供应商包外"):
                pm.generate(source, source / "gallery", jobs)
            with self.assertRaisesRegex(ValueError, "样片 ID"):
                pm.generate(source, dest, {"../escape": request})


if __name__ == "__main__":
    unittest.main()
