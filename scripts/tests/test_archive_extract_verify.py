import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import archive_extract as archive


class ArchiveVerifyTests(unittest.TestCase):
    def test_regeneration_preserves_only_matching_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.txt"
            source.write_bytes(b"abc")
            manifest = root / "sources.json"
            manifest.write_text(json.dumps({"sources": [
                {"standard_id": "sample", "target_file": "source.txt", "format": "txt"}
            ]}), encoding="utf-8")
            ledger = root / "ledger.json"
            ledger.write_text(json.dumps({"standards": {"source.txt": {
                "sha256": archive.sha256_file(source),
                "full_read": {"status": "complete"},
                "conversion": {"status": "mapped"}, "notes": "reviewed"
            }}}), encoding="utf-8")
            with patch.multiple(archive, ROOT=root, STD_DIR=root, STD_MANIFEST=manifest,
                                PAPER_MANIFEST=root / "absent", STD_OUT=root / "out",
                                LEDGER=ledger), patch.object(sys, "argv", ["archive_extract"]):
                self.assertEqual(archive.main(), 0)
                row = json.loads(ledger.read_text(encoding="utf-8"))["standards"]["source.txt"]
                self.assertEqual(row["full_read"]["status"], "complete")
                self.assertIn("conversion", row)
                source.write_bytes(b"abd")
                self.assertEqual(archive.main(), 0)
                row = json.loads(ledger.read_text(encoding="utf-8"))["standards"]["source.txt"]
                self.assertEqual(row["full_read"]["status"], "pending")
                self.assertNotIn("conversion", row)
                self.assertNotIn("notes", row)

    def test_text_after_an_early_closing_tag_is_extracted(self):
        # 中国政府网的页头里就有一个 </html>，正文在它后面。
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "gov.html").write_text("<html><body>页头</body></html><p>第一条</p>", encoding="utf-8")
            with patch.multiple(archive, ROOT=root, STD_DIR=root):
                archive.extract_html(root / "gov.html", root / "out.txt")
            self.assertIn("第一条", (root / "out.txt").read_text(encoding="utf-8"))

    def test_local_source_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.txt"
            source.write_bytes(b"abc")
            (root / "output.txt").write_text("text", encoding="utf-8")
            (root / "note.md").write_text("note", encoding="utf-8")
            (root / "CS2_CONVERSION_MAP.md").write_text(
                "## 6. GB/T 18971-2025 LB/T 034-2014 GB 51143-2015 MH 5001-2021 "
                "JTS 165-2025 NCHRP Report 672 Land Value Tax", encoding="utf-8"
            )
            ledger = root / "ledger.json"
            ledger.write_text(json.dumps({"standards": {"sample": {
                "target_file": "source.txt", "bytes": 3,
                "sha256": archive.sha256_file(source),
                "extraction": {"status": "extracted_txt", "output": "output.txt"},
                "full_read": {"status": "complete", "note_files": ["note.md"]},
            }, "gap": {"extraction": {"status": "gap"}}}}), encoding="utf-8")
            with patch.multiple(archive, ROOT=root, STD_DIR=root, LEDGER=ledger), \
                    patch.object(sys, "argv", ["archive_extract", "--verify"]):
                self.assertEqual(archive.main(), 0)
                rows = json.loads(ledger.read_text(encoding="utf-8"))
                read = rows["standards"]["sample"]["full_read"]
                for change, code in (
                    ({"status": "selective"}, 1),  # 选读却没写哪些章没读
                    ({"status": "selective", "not_full": ["附录"]}, 0),
                    ({"status": "pending"}, 1),
                    ({"status": "complete"}, 0),
                ):
                    rows["standards"]["sample"]["full_read"] = {"note_files": read["note_files"], **change}
                    ledger.write_text(json.dumps(rows), encoding="utf-8")
                    self.assertEqual(archive.main(), code, change)
                source.write_bytes(b"abd")
                self.assertEqual(archive.main(), 1)
                source.unlink()
                self.assertEqual(archive.main(), 0)


if __name__ == "__main__":
    unittest.main()
