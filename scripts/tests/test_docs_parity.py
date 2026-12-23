import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import archive_extract  # noqa: E402
import sync_agents  # noqa: E402


class DocsParityTests(unittest.TestCase):
    def test_reading_ledger_has_no_pending_non_gap_items(self):
        ledger_path = REPO / "docs/standards/READING_LEDGER.json"
        self.assertTrue(ledger_path.is_file(), "READING_LEDGER.json missing")
        led = json.loads(ledger_path.read_text(encoding="utf-8"))
        bad = []
        for group in ("standards", "papers"):
            rows = led.get(group) or {}
            self.assertTrue(rows, group)
            for key, row in rows.items():
                ex = row.get("extraction") or {}
                if ex.get("status") == "gap":
                    continue
                if ex.get("output") and not (REPO / ex["output"]).is_file():
                    bad.append(f"{key}: missing extraction output")
                if ex.get("status") in ("needs_ocr", "error", "missing_file", "pending", "unsupported"):
                    bad.append(f"{key}: extraction status {ex.get('status')}")
                fr = row.get("full_read") or {}
                if fr.get("status") not in archive_extract.READ_STATUSES or not 0 <= fr.get("percent", -1) <= 100:
                    bad.append(f"{key}: full_read={fr.get('status')} pct={fr.get('percent')}")
                elif fr["status"] != "complete" and not fr.get("not_full"):
                    bad.append(f"{key}: {fr['status']} without the chapters not read in full")
                for nf in fr.get("note_files") or []:
                    if not (REPO / nf).is_file():
                        bad.append(f"{key}: missing note {nf}")
        self.assertFalse(bad, bad[:20])

    def test_conversion_map_registry_and_no_stale_pending_manuals(self):
        conv = (REPO / "docs/standards/CS2_CONVERSION_MAP.md").read_text(encoding="utf-8")
        for token in (
            "## 6.", "GB/T 18971-2025", "LB/T 034-2014", "GB 51143-2015", "MH 5001-2021",
            "JTS 165-2025", "NCHRP Report 672", "Land Value Tax", "项目参考概念",
        ):
            self.assertIn(token, conv)
        manuals = sorted((REPO / "docs/manual").glob("[0-9][0-9]-*.md"))
        self.assertEqual(len(manuals), 15)
        stale = re.compile(
            r"仍为 `pending`|待主控补登|待主控回填|未在本任务追加/更新转换卡|12\.5[–-]13 格|100 m（13 格）|"
            r"PENDING_REAUDIT|PENDING_FULLTEXT|待独立复核|待独立红队|待主控收口|待完成回填|"
            r"待办|待复核|待补图|未成文|当前不存在|再议审核状态"
        )
        bad = []
        index = (REPO / "docs/manual/INDEX.md").read_text(encoding="utf-8")
        current = next(l for l in index.splitlines() if l.startswith("> 当前审核状态"))
        self.assertIn("DRAFT", current)
        for p in manuals:
            text = p.read_text(encoding="utf-8")
            if stale.search(text):
                bad.append(p.name)
            status = [l for l in text.splitlines() if l.startswith("> 状态：")]
            if len(status) != 1 or "DRAFT" not in status[0]:
                bad.append(f"{p.name}: current status differs from INDEX")
            if "DRAFT" in "\n".join(l for l in text.splitlines() if not l.startswith("> 状态：")):
                bad.append(f"{p.name}: unexpected DRAFT outside status")
            self.assertGreaterEqual(len(text.splitlines()), 120, p.name)
        self.assertFalse(bad, bad)

    def test_paper_manifest_misfiled_archive_cleaned_and_gap_recorded(self):
        pman = json.loads((REPO / "docs/papers/sources.json").read_text(encoding="utf-8"))
        papers = pman.get("papers") or []
        self.assertGreaterEqual(len(papers), 66)
        self.assertFalse(any("Freight_Macroscopic_Fundamental_Diagram_1" in str(e.get("target_file") or "") for e in papers))
        self.assertFalse(any(e.get("mismatch_note") for e in papers))
        self.assertTrue(any(e.get("target_file") == "docs/papers/Adaptive_Deep_Q_Network_Traffic_Control_Fuad_2022_Sustainability.pdf" for e in papers))
        self.assertTrue(any("Freight" in str(g.get("topic") or "") for g in (pman.get("known_gaps") or [])))
        ledger = json.loads((REPO / "docs/standards/READING_LEDGER.json").read_text(encoding="utf-8"))
        self.assertEqual(set(ledger.get("papers") or {}), {p["target_file"] for p in papers})
        self.assertFalse(any("Freight_Macroscopic_Fundamental_Diagram_1" in k for k in (ledger.get("papers") or {})))
        law = [p for p in papers if p.get("doi") == "10.1109/WSC60868.2023.10407847"]
        self.assertEqual(len(law), 1)
        row = ledger["papers"][law[0]["target_file"]]
        note = "docs/papers/reading-notes/16-law-2023-simulation-experiments.md"
        self.assertEqual(row["sha256"], law[0]["sha256"])
        self.assertIn(note, row["full_read"]["note_files"])
        self.assertIn(law[0]["doi"], (REPO / note).read_text(encoding="utf-8"))


    def test_agent_books_bound_unique_and_exist_with_index(self):
        res = sync_agents.build(write=False)
        self.assertTrue(res["ok"], res["errors"][:10])
        index = (REPO / "docs/manual/INDEX.md").read_text(encoding="utf-8")
        seen = {}
        for name in sync_agents.PLANNER_NAMES:
            agent = sync_agents.parse_agent(REPO / "docs/agents" / f"{name}.md")
            book = str(agent.get("book") or "")
            self.assertTrue(book, f"{name}: missing book")
            self.assertTrue((REPO / "docs/manual" / book).is_file(), f"{name}: book missing {book}")
            self.assertNotIn(book, seen, f"{name}: duplicate book {book} (also {seen.get(book)})")
            seen[book] = name
            self.assertRegex(index, re.escape(f"| {book} | {name} |"))


if __name__ == "__main__":
    unittest.main()
