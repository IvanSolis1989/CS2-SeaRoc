import base64
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import archive_ocr as ocr


class ArchiveOCREvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.standards = self.root / "standards"
        self.standards.mkdir()
        self.pdf_outputs = self.standards / "_ocr"
        self.image_outputs = self.standards / "_html_assets"
        self.sources = self.standards / "sources.json"
        ocr.write_json(self.sources, {})
        overrides = patch.multiple(
            ocr, ROOT=self.root, STANDARDS_DIR=self.standards,
            OCR_DIR=self.pdf_outputs, HTML_ASSET_DIR=self.image_outputs, SOURCES_MANIFEST=self.sources,
        )
        overrides.start()
        self.addCleanup(overrides.stop)

    @unittest.skipUnless(importlib.util.find_spec("fitz") and importlib.util.find_spec("numpy"), "PDF OCR dependencies unavailable")
    def test_spread_preserves_both_rotation_stages_and_detects_incomplete_or_inconsistent_pages(self):
        import fitz
        import numpy as np

        source = self.standards / "spread.pdf"
        with fitz.open() as pdf:
            pdf.new_page()
            pdf.new_page()
            pdf.save(source)
        manifest = self.pdf_outputs / source.stem / "manifest.json"
        pages_dir = manifest.parent / "pages"
        arr = np.zeros((8, 16, 3), dtype=np.uint8)
        upright = (0, {"0": (30, 1, 0, 0)})
        oblique = (90, {"0": (1, 0, 0, 0), "90": (20, 1, 0, 0), "180": (2, 0, 0, 0), "270": (0, 0, 0, 0)})
        end_over_end = (180, {"0": (1, 0, 0, 0), "90": (0, 0, 0, 0), "180": (20, 1, 0, 0), "270": (0, 0, 0, 0)})
        body = "Representative readable content repeated for the synthetic archive page."
        with patch.multiple(ocr, SPREAD_LAYOUT={source.name: "force"}):
            with (
                patch.object(ocr, "_render_page", return_value=arr),
                patch.object(ocr, "_pick_orientation", side_effect=[oblique, upright, end_over_end, upright, upright, upright]),
                patch.object(ocr, "_rotate_pil", side_effect=lambda image, angle: image),
                patch.object(ocr, "_estimate_skew", return_value=0.0),
                patch.object(ocr, "_OCR", return_value=(None, None)),
                patch.object(ocr, "_ocr_lines", return_value=[{"text": body, "conf": 0.95}]),
            ):
                pages = ocr._process_chunk({
                    "pdf_path": str(source), "out_dir": str(manifest.parent),
                    "layout": "force", "dpi": 150, "start": 0, "end": 2,
                })
            replay = {
                "status": "complete", "standard_id": "Synthetic document",
                "target_file": str(source.relative_to(self.root)), "source_sha256": ocr.sha256_file(source),
                "layout": "force", "rotation_evidence_version": 1, "physical_pages": 2,
                "logical_pages": 4, "pages": pages,
            }
            ocr.write_json(manifest, replay)
            page_text = [file.read_text(encoding="utf-8") for file in sorted(pages_dir.glob("*.txt"))]
            (manifest.parent / "full_text.txt").write_text(ocr._join_page_texts(page_text), encoding="utf-8")
            first = json.loads((pages_dir / "page_0001.json").read_text(encoding="utf-8"))
            self.assertEqual(first["physical_rotation_search"], "four_angles")
            self.assertEqual(first["rotation_search"], "upright_early_exit")
            self.assertEqual(first["physical_rotation_ccw"], 90)
            self.assertEqual(set(first["physical_rotation_scores"]), {"0", "90", "180", "270"})
            self.assertEqual(set(first["rotation_scores"]), {"0"})
            self.assertEqual(pages[1]["effective_rotation_ccw"], 270)
            self.assertTrue(ocr.verify_ocr_manifest(manifest)[0])

            bad_cases = {
                "duplicated logical page": ({**replay, "pages": [pages[0], pages[0], *pages[2:]]}, "logical order"),
                "wrong spread part": ({**replay, "pages": [{**pages[0], "part": "right"}, *pages[1:]]}, "logical order"),
                "omitted physical page": ({**replay, "logical_pages": 2, "physical_pages": 1, "pages": pages[:2]}, "physical_pages differs"),
            }
            for name, (invalid, expected_error) in bad_cases.items():
                with self.subTest(name=name):
                    ocr.write_json(manifest, invalid)
                    ok, issues, _ = ocr.verify_ocr_manifest(manifest)
                    self.assertFalse(ok)
                    self.assertIn(expected_error, " ".join(issues))
            ocr.write_json(manifest, replay)
            missing_json = pages_dir / "page_0002.json"
            missing_json.unlink()
            (pages_dir / "page_0003.txt").write_text(page_text[2].replace(body, "Different text."), encoding="utf-8")
            ok, issues, _ = ocr.verify_ocr_manifest(manifest)
            self.assertFalse(ok)
            self.assertIn("page 2: unreadable page txt/JSON", " ".join(issues))
            self.assertIn("page 3: page txt/JSON disagree", issues)

    @unittest.skipUnless(importlib.util.find_spec("bs4") and importlib.util.find_spec("lxml"), "HTML OCR dependencies unavailable")
    def test_empty_image_output_requires_generated_files_and_hash_bound_transcription(self):
        source = self.standards / "source.html"
        first_raw, second_raw = b"first synthetic image", b"second synthetic image"
        embeds = [base64.b64encode(raw).decode() for raw in (first_raw, second_raw)]
        source.write_text("".join(f'<img src="data:image/png;base64,{embed}">' for embed in embeds), encoding="utf-8")
        directory = self.image_outputs / source.stem
        directory.mkdir(parents=True)
        entries = []
        for index, (raw, text) in enumerate(((first_raw, "Readable"), (second_raw, "")), 1):
            name = f"img_{index:03d}"
            image = directory / f"{name}.png"
            image.write_bytes(raw)
            record = {
                "index": index, "file": image.name, "relative_file": str(image.relative_to(self.root)),
                "sha256": ocr.sha256_file(image), "width": 20, "height": 8, "ocr_text": text,
                "ocr_lines": [{"text": text}] if text else [], "line_count": int(bool(text)), "chars": len(text),
            }
            ocr.write_json(directory / f"{name}.json", record)
            (directory / f"{name}.txt").write_text(text + "\n", encoding="utf-8")
            entries.append(record)
        entries[1].update({
            "visual_reviewed": True, "verified_transcription": "Hand-transcribed table",
            "reviewed_image_sha256": entries[1]["sha256"], "ocr_empty_reason": "Initial machine OCR detected no words",
        })
        retry = {
            "index": 2, "source_sha256": entries[1]["sha256"], "original_size": [20, 8],
            "lines": [], "text": "", "engine": "Synthetic OCR",
            "padded_attempts": [{"lines": [{"text": "Raw machine OCR fragment"}]}],
        }
        ocr.write_json(directory / "ocr_scale_retry.json", [retry])
        manifest = directory / "assets_manifest.json"
        data = {
            "status": "complete", "img_count": 2, "html_file": str(source.relative_to(self.root)),
            "source_sha256": ocr.sha256_file(source), "assets": entries,
        }
        ocr.write_json(manifest, data)
        self.assertEqual(ocr._verify_html_manifest(manifest, data, source), [])

        ocr.write_json(directory / "ocr_scale_retry.json", [{**retry, "source_sha256": entries[0]["sha256"]}])
        self.assertIn("asset 2: OCR retry evidence disagrees with original image or recorded lines",
                      ocr._verify_html_manifest(manifest, data, source))
        ocr.write_json(directory / "ocr_scale_retry.json", [retry])
        incomplete = {**data, "assets": [entries[0], entries[0]]}
        self.assertIn("asset indices must independently cover the source HTML in order",
                      ocr._verify_html_manifest(manifest, incomplete, source))
        entries[1].pop("reviewed_image_sha256")
        self.assertIn("asset 2: empty initial OCR lacks a reason and hash-bound visual transcription",
                      ocr._verify_html_manifest(manifest, data, source))
        (directory / "img_002.txt").unlink()
        self.assertIn("asset 2: unreadable OCR txt/JSON", " ".join(ocr._verify_html_manifest(manifest, data, source)))

    def test_images_after_an_early_closing_tag_are_kept(self):
        # 中国政府网的页头里就有一个 </html>，正文在它后面。
        page = self.standards / "gov.html"
        page.write_text('<html><body><img src="a"></body></html><div><img src="b"></div>', encoding="utf-8")
        self.assertEqual([image["src"] for image in ocr._html_images(page)], ["a", "b"])

    def test_verify_detects_missing_registered_manifests_without_writing(self):
        source = self.standards / "index.html"
        source.write_text("<html></html>", encoding="utf-8")
        ocr.write_json(self.sources, {"sources": [{"target_file": "scan.pdf", "ocr": {"status": "complete"}}]})
        with patch.object(ocr, "HTML_FILES", (source.name,)), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(ocr.cmd_verify_all(Namespace(only=None, read_only=True)), 1)
        self.assertIn("verified OCR docs=0/1", output.getvalue())
        self.assertIn("verified HTML asset manifests=0/1", output.getvalue())
        self.assertFalse(self.pdf_outputs.exists())
        self.assertFalse(self.image_outputs.exists())


if __name__ == "__main__":
    unittest.main()
