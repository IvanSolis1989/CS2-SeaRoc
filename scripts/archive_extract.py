#!/usr/bin/env python3
"""从完整原文/OCR/HTML 资产导出本地纯文本并生成全本阅读台账基线。

用法：
    python scripts/archive_extract.py
    python scripts/archive_extract.py --verify

输出：
- docs/standards/_extracted/<stem>.txt  （本地，不入 Git）
- docs/papers/_extracted/<stem>.txt     （本地，不入 Git）
- docs/standards/READING_LEDGER.json    （入库：提取与全本通读状态台账）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
STD_DIR = ROOT / "docs" / "standards"
PAPER_DIR = ROOT / "docs" / "papers"
STD_MANIFEST = STD_DIR / "sources.json"
PAPER_MANIFEST = PAPER_DIR / "sources.json"
STD_OUT = STD_DIR / "_extracted"
PAPER_OUT = PAPER_DIR / "_extracted"
LEDGER = STD_DIR / "READING_LEDGER.json"
# complete=有关章节全读；selective=选读；scan=只扫读。后两种必须列出没有全读的章节。
READ_STATUSES = ("complete", "selective", "scan")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def safe_name(s: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", s)[:160]


def extract_pdf_text(path: Path, out: Path) -> dict[str, Any]:
    import fitz

    doc = fitz.open(str(path))
    chunks = []
    substantive_pages = 0
    for i, page in enumerate(doc):
        txt = page.get_text("text") or ""
        cleaned = re.sub(r"\s+", "", txt)
        if len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", cleaned)) >= 40:
            substantive_pages += 1
        chunks.append(f"===== [PAGE {i + 1}/{doc.page_count}] =====\n{txt.strip()}\n")
    n = doc.page_count
    doc.close()
    out.write_text("\n".join(chunks), encoding="utf-8")
    return {
        "method": "pymupdf_text_layer",
        "format": "pdf",
        "units": n,
        "unit_kind": "pages",
        "substantive_units": substantive_pages,
        "chars": sum(len(x) for x in chunks),
        "output": str(out.relative_to(ROOT)).replace("\\", "/"),
    }


def extract_pdf_ocr(path: Path, out: Path) -> dict[str, Any] | None:
    stem = path.stem
    ocr_dir = STD_DIR / "_ocr" / stem
    if not (ocr_dir / "full_text.txt").is_file():
        return None
    m = json.loads((ocr_dir / "manifest.json").read_text(encoding="utf-8")) if (ocr_dir / "manifest.json").is_file() else {}
    text = (ocr_dir / "full_text.txt").read_text(encoding="utf-8")
    out.write_text(text, encoding="utf-8")
    return {
        "method": "archive_ocr_pdf",
        "format": "pdf",
        "units": m.get("logical_pages") or len(re.findall(r"===== physical_page=", text)),
        "unit_kind": "logical_pages",
        "substantive_units": m.get("nonblank_pages"),
        "chars": len(text),
        "output": str(out.relative_to(ROOT)).replace("\\", "/"),
        "ocr_manifest": str((ocr_dir / "manifest.json").relative_to(ROOT)).replace("\\", "/"),
    }


def extract_html(path: Path, out: Path) -> dict[str, Any]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "html.parser")  # lxml 会把中国政府网的页面截断
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    headings = [re.sub(r"\s+", " ", h.get_text(" ", strip=True)).strip() for h in soup.find_all(["h1", "h2", "h3", "h4"])]
    body = soup.get_text("\n", strip=True)
    # 合并内嵌图片 OCR 文本（若已提取）
    assets_dir = STD_DIR / "_html_assets" / path.stem
    asset_txt = ""
    am = assets_dir / "assets_manifest.json"
    if am.is_file():
        assets = json.loads(am.read_text(encoding="utf-8")).get("assets") or []
        verified_parts = ["\n===== HTML EMBEDDED IMAGES (VISUAL-REVIEWED VERIFIED TRANSCRIPTIONS) ====="]
        unverified_parts = ["\n===== HTML EMBEDDED IMAGES: UNVERIFIED OCR DRAFT (DO NOT CITE) ====="]
        for a in assets:
            if a.get("status") == "external_or_empty":
                continue
            head = (
                f"----- img_{int(a['index']):03d} | heading={a.get('heading','')} | prev={a.get('prev_text','')} | "
                f"visual_reviewed={a.get('visual_reviewed', False)} -----"
            )
            if a.get("visual_reviewed") and a.get("verified_transcription"):
                verified_parts.append(head + "\n" + str(a.get("verified_transcription")))
            elif a.get("ocr_text"):
                # OCR 初稿仅供检索/定位，不得冒充已视觉复核原文；单独隔离并显式标注。
                unverified_parts.append(head + "\n[UNVERIFIED_OCR_DO_NOT_CITE]\n" + str(a.get("ocr_text")))
        asset_txt = "\n".join(verified_parts)
        if len(unverified_parts) > 1:
            asset_txt += "\n" + "\n".join(unverified_parts) + "\n"
    text = body + ("\n" + asset_txt if asset_txt else "")
    out.write_text(text, encoding="utf-8")
    units = max(1, len(re.findall(r"<h[1-4]\b", path.read_text(encoding="utf-8", errors="ignore"), flags=re.I)))
    return {
        "method": "beautifulsoup_html_text+embedded_asset_ocr",
        "format": "html",
        "units": units,
        "unit_kind": "headings",
        "substantive_units": units,
        "chars": len(text),
        "headings": [h for h in headings if h][:80],
        "output": str(out.relative_to(ROOT)).replace("\\", "/"),
    }


def extract_txt(path: Path, out: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    out.write_text(text, encoding="utf-8")
    pages = len(re.findall(r"===== .*?page|^#{1,3} ", text, flags=re.M | re.I))
    return {
        "method": "txt_copy",
        "format": "txt",
        "units": max(1, pages),
        "unit_kind": "pages_or_sections",
        "substantive_units": max(1, pages),
        "chars": len(text),
        "output": str(out.relative_to(ROOT)).replace("\\", "/"),
    }


def process_entry(e: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    sid = str(e.get("standard_id") or e.get("title") or "")
    tf = str(e.get("target_file") or "")
    base = {
        "source_id": sid,
        "target_file": tf,
        "status_declared": e.get("status"),
    }
    if not tf or e.get("status") == "gap":
        base.update({"extraction": {"method": "gap", "status": "gap"}, "full_read": {"status": "gap"}})
        return base
    p = ROOT / tf
    if not p.is_file():
        base.update({"extraction": {"method": "missing", "status": "missing_file"}})
        return base
    base["bytes"] = p.stat().st_size
    base["sha256"] = sha256_file(p)
    fmt = str(e.get("format") or p.suffix.lstrip(".")).lower()
    out = out_dir / (safe_name(p.stem) + ".txt")
    try:
        if fmt == "pdf":
            # 优先用已完成的 OCR（无可用文字层），否则用 PyMuPDF 文字层
            ocr = extract_pdf_ocr(p, out)
            if ocr is not None:
                ex = ocr
                ex["status"] = "extracted_ocr"
            else:
                ex = extract_pdf_text(p, out)
                ratio = (ex.get("substantive_units") or 0) / max(1, ex.get("units") or 1)
                if ratio < 0.5:
                    ex["status"] = "needs_ocr"
                else:
                    ex["status"] = "extracted_text_layer"
        elif fmt in ("html", "htm", "xml"):
            ex = extract_html(p, out)
            ex["status"] = "extracted_html"
        elif fmt == "txt":
            ex = extract_txt(p, out)
            ex["status"] = "extracted_txt"
        else:
            ex = {"method": "unsupported", "status": "unsupported"}
    except Exception as exc:  # noqa: BLE001
        ex = {"method": "error", "status": "error", "error": f"{type(exc).__name__}: {exc}"}
    base["extraction"] = ex
    base["full_read"] = {"status": "pending", "note_files": [], "coverage_units": [], "percent": 0}
    return base


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--verify", action="store_true", help="校验台账引用及本地可用原文的大小和 SHA-256")
    args = ap.parse_args()
    if args.verify and not LEDGER.is_file():
        print(f"missing reading ledger: {LEDGER}")
        return 1
    if args.verify and LEDGER.is_file():
        led = json.loads(LEDGER.read_text(encoding="utf-8"))
        bad = []
        checked = 0
        for group in ("standards", "papers"):
            for k, row in (led.get(group) or {}).items():
                checked += 1
                ex = row.get("extraction") or {}
                if ex.get("status") == "gap":
                    continue
                source = ROOT / (row.get("target_file") or "")
                if source.is_file():
                    if source.stat().st_size != row.get("bytes"):
                        bad.append(f"{k}: source bytes mismatch")
                    if sha256_file(source) != row.get("sha256"):
                        bad.append(f"{k}: source sha256 mismatch")
                if ex.get("output") and not (ROOT / ex["output"]).is_file():
                    bad.append(f"{k}: missing extracted output {ex['output']}")
                if ex.get("status") in ("needs_ocr", "error", "missing_file", "unsupported", "pending"):
                    bad.append(f"{k}: extraction status {ex.get('status')}")
                fr = row.get("full_read") or {}
                if fr.get("status") not in READ_STATUSES:
                    bad.append(f"{k}: full_read status={fr.get('status')} (reading must be registered before manual citation)")
                elif fr["status"] != "complete" and not fr.get("not_full"):
                    bad.append(f"{k}: full_read status={fr['status']} without the list of chapters not read in full")
                for nf in fr.get("note_files") or []:
                    if not (ROOT / nf).is_file():
                        bad.append(f"{k}: missing reading note {nf}")
        conv_path = STD_DIR / "CS2_CONVERSION_MAP.md"
        if not conv_path.is_file():
            bad.append("docs/standards/CS2_CONVERSION_MAP.md missing")
        else:
            conv_text = conv_path.read_text(encoding="utf-8")
            for token in ("## 6.", "GB/T 18971-2025", "LB/T 034-2014", "GB 51143-2015", "MH 5001-2021", "JTS 165-2025", "NCHRP Report 672", "Land Value Tax"):
                if token not in conv_text:
                    bad.append(f"CS2_CONVERSION_MAP missing conversion registry marker: {token}")
        print(f"ledger entries checked={checked}; bad={len(bad)}")
        for b in bad[:40]:
            print("  -", b)
        return 1 if bad else 0

    old_ledger: dict[str, Any] = {}
    if LEDGER.is_file():
        try:
            old_ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
        except Exception:
            old_ledger = {}

    def preserve_progress(row: dict[str, Any], group: str, key: str) -> None:
        prev = (old_ledger.get(group) or {}).get(key) or {}
        # A reading conclusion applies only to the exact source bytes reviewed.
        if row.get("extraction", {}).get("status") != "gap" and (
            not row.get("sha256") or row["sha256"] != prev.get("sha256")
        ):
            return
        if isinstance(prev.get("full_read"), dict):
            row["full_read"] = prev["full_read"]
        if isinstance(prev.get("conversion"), dict):
            row["conversion"] = prev["conversion"]
        if prev.get("notes"):
            row["notes"] = prev["notes"]

    std_man = json.loads(STD_MANIFEST.read_text(encoding="utf-8"))
    std_entries = list(std_man.get("sources") or []) + list(std_man.get("supplemental_files") or [])
    # 主条目优先；supplemental 不覆盖同 target_file
    seen = set()
    standards = {}
    STD_OUT.mkdir(parents=True, exist_ok=True)
    for e in std_entries:
        tf = e.get("target_file") or f"gap::{e.get('standard_id')}"
        if tf in seen:
            continue
        seen.add(tf)
        row = process_entry(e, STD_OUT)
        key = e.get("target_file") or f"gap::{e.get('standard_id')}"
        preserve_progress(row, "standards", key)
        standards[key] = row
        ex = row.get("extraction", {})
        print(f"[{ex.get('status','?'):20}] {e.get('standard_id')} | {ex.get('units','?')} units | {ex.get('chars','?')} chars")

    papers = {}
    if PAPER_MANIFEST.is_file():
        pman = json.loads(PAPER_MANIFEST.read_text(encoding="utf-8"))
        PAPER_OUT.mkdir(parents=True, exist_ok=True)
        for e in pman.get("papers") or []:
            row = process_entry(e, PAPER_OUT)
            tf = e.get("target_file") or str(e.get("title"))
            preserve_progress(row, "papers", tf)
            papers[tf] = row
            ex = row.get("extraction", {})
            print(f"[{ex.get('status','?'):20}] {str(e.get('title',''))[:60]} | {ex.get('units','?')} pages | {ex.get('chars','?')} chars")

    ledger = {
        "schema_version": 1,
        "generated_at": now(),
        "rules": {
            "full_read_required": "full_read 按章节如实登记：complete=有关章节全读，selective=选读，scan=扫读；percent 是全读字数占比，not_full 列出没有全读的章节，cited_extra 是手册引用前另外核对过的段落。没读过的章节不得用来支撑手册条款。",
            "notes_dir": "docs/standards/reading-notes/ 与 docs/papers/reading-notes/",
            "conversion_map": "docs/standards/CS2_CONVERSION_MAP.md",
            "collation_rules": "docs/standards/COLLATION_RULES.md",
        },
        "standards": standards,
        "papers": papers,
    }
    write_json(LEDGER, ledger)
    st_counts: dict[str, int] = {}
    for group in (standards, papers):
        for row in group.values():
            s = row.get("extraction", {}).get("status", "?")
            st_counts[s] = st_counts.get(s, 0) + 1
    print("extraction status counts:", st_counts)
    print(f"ledger written: {LEDGER.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
