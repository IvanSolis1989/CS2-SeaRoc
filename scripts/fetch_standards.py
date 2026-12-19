#!/usr/bin/env python3
"""CS2-SeaRoc 标准/论文抓取与校验脚本（幂等，可重复运行）。

用法：
    python scripts/fetch_standards.py verify
    python scripts/fetch_standards.py papers
    python scripts/fetch_standards.py standards

说明：
- 标准原文档案以 `docs/standards/sources.json` 为单一清单：每项含完整原文文件名、字节数、SHA-256、页数/章节、来源 URL 与验证证据；
- `verify` 按清单校验本地完整原文（PDF 校验文件头/页数，HTML/TXT 校验大小与哈希），同时校验 papers 目录 PDF 可读性；
- 大体积完整原文与 PDF 只保存在本地、由 `.gitignore` 排除，不推送到公开仓库；
- 重新取得来源以清单中的来源页/URL 为准，不把摘要当原文；依赖：Python 3.10+、pypdf（pip install pypdf）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STANDARDS_DIR = ROOT / "docs" / "standards"
PAPERS_DIR = ROOT / "docs" / "papers"
STANDARDS_MANIFEST = STANDARDS_DIR / "sources.json"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# 既有官方公开直链：仅作为重取入口之一；完整档案以 sources.json 为准。
STANDARDS_PDF = {
    "CJJ37-2012_2016_城市道路工程设计规范.pdf": "https://upload.wikimedia.org/wikipedia/commons/d/d8/CJJ_37-2012_%E5%9F%8E%E5%B8%82%E9%81%93%E8%B7%AF%E5%B7%A5%E7%A8%8B%E8%AE%BE%E8%AE%A1%E8%A7%84%E8%8C%83%28%E7%94%B5%E5%AD%90%E7%89%88%29.pdf",
    "CJJ37-2012_城市道路工程设计规范_2012原版文本.pdf": "https://jtw.beijing.gov.cn/csdlyh/zlybz/202111/P020211109557720142032.pdf",
    "FHWA_Highway_Functional_Classification.pdf": "https://rosap.ntl.bts.gov/view/dot/72430/dot_72430_DS1.pdf",
    "FHWA_Access_Management_in_the_Vicinity_of_Intersections_FHWA-SA-10-002.pdf": "https://highways.dot.gov/sites/fhwa.dot.gov/files/2022-06/fhwasa10002.pdf",
}

PAPERS_PDF = {
    "Resilient_by_design_2024_arXiv2403.10636.pdf": "https://arxiv.org/pdf/2403.10636",
    "Topological_Structure_of_Urban_Street_Networks_2014_arXiv1308.1533.pdf": "https://arxiv.org/pdf/1308.1533",
    "Resilience_of_Self_Organised_and_Top_Down_Planned_Cities_2015_PLoS_ONE.pdf": "https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0141736&type=printable",
    "Comparative_Analysis_Topological_Structures_Urban_Street_Network_2017_IJGI.pdf": "https://www.mdpi.com/2220-9964/6/10/295/pdf",
    "Existence_of_urban_scale_MFD_2008_TRB.pdf": "https://infoscience.epfl.ch/bitstreams/bbc0520c-3c35-4649-a933-5f0aee5a175b/download",
    "Macroscopic_relations_urban_traffic_2010_TRB.pdf": "https://www.escholarship.org/uc/item/7qd590bv.pdf",
    "Optimal_Perimeter_Control_MFD_2012_IEEE_TITS.pdf": "https://infoscience.epfl.ch/bitstreams/fba2a57a-d2fe-41b0-8be8-18102ace386e/download",
    "Informational_Braess_Paradox_2018_Operations_Research.pdf": "https://arxiv.org/pdf/1601.02039",
    "Braess_paradox_generalised_traffic_network_2014_JAT.pdf": "https://arxiv.org/pdf/1207.3251",
    "Jobs_housing_balance_Beijing_commuting_2009_JTG.pdf": "https://pure.rug.nl/ws/files/144253475/Impact_of_the_jobs_housing_balance_on_urban_commuting_in_Beijing.pdf",
    "Jobs_housing_balance_vs_retail_housing_mixing_2006_JAPA.pdf": "https://escholarship.org/content/qt1s110395/qt1s110395.pdf?t=lan6f0",
    "Transit_Oriented_Development_Sustainability_2022_MDPI.pdf": "https://www.mdpi.com/2071-1050/14/9/5244/pdf",
    "Relationships_between_Urban_Form_and_Urban_Commuting_2017_MDPI_Sustainability.pdf": "https://www.mdpi.com/2071-1050/9/7/1150/pdf",
}


def download(url: str, out: Path, timeout: int = 90) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/pdf,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
        if not data.startswith(b"%PDF"):
            print(f"[SKIP] {out.name}: not a PDF ({resp.headers.get('content-type')})")
            return False
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        print(f"[OK]   {out.name} ({len(data):,} bytes)")
        return True
    except Exception as exc:  # noqa: BLE001 - 单次尝试，不重试
        print(f"[FAIL] {out.name}: {type(exc).__name__}: {str(exc)[:100]}")
        return False


def verify_standards() -> int:
    """按 sources.json 校验全部标准完整原文（字节数、SHA-256；PDF 加查页数可读性）。"""
    if not STANDARDS_MANIFEST.is_file():
        print(f"[BAD] missing manifest: {STANDARDS_MANIFEST}")
        return 1
    manifest = json.loads(STANDARDS_MANIFEST.read_text(encoding="utf-8"))
    all_sources = list(manifest.get("sources") or [])
    entries = list(all_sources) + list(manifest.get("supplemental_files") or [])
    try:
        from pypdf import PdfReader
    except Exception:  # noqa: BLE001
        PdfReader = None
    bad = 0
    gaps = [e for e in all_sources if str(e.get("status") or "").startswith("gap")]
    skipped = 0
    for entry in entries:
        tf = entry.get("target_file")
        status = str(entry.get("status") or "")
        if not tf or status.startswith("gap") or status == "excluded_superseded":
            skipped += 1
            continue
        p = ROOT / tf
        if not p.is_file():
            print(f"[MISSING] {tf}")
            bad += 1
            continue
        data = p.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if len(data) != entry.get("bytes") or sha != entry.get("sha256"):
            print(f"[BAD] {p.relative_to(ROOT)} bytes/sha256 mismatch")
            bad += 1
            continue
        fmt = str(entry.get("format") or "").lower()
        if fmt == "pdf":
            if not data.startswith(b"%PDF"):
                print(f"[BAD] {p.relative_to(ROOT)} missing %PDF header")
                bad += 1
                continue
            pages = None
            if PdfReader is not None:
                try:
                    pages = len(PdfReader(str(p)).pages)
                except Exception as exc:  # noqa: BLE001
                    print(f"[BAD] {p.relative_to(ROOT)} PDF unreadable: {exc}")
                    bad += 1
                    continue
            expected_pages = entry.get("page_count")
            if pages is not None and expected_pages and pages != expected_pages:
                print(f"[BAD] {p.relative_to(ROOT)} pages {pages} != {expected_pages}")
                bad += 1
                continue
            print(f"[OK] {p.name} | {len(data):,} B | {pages if pages is not None else '?'} pages | sha256 {sha[:12]}")
        else:
            print(f"[OK] {p.name} | {len(data):,} B | {fmt.upper() or 'TEXT'} | sha256 {sha[:12]}")
    checked = len(entries) - skipped
    print(f"standards verified={checked - bad}/{checked}, bad={bad}, skipped_gap_or_optional={skipped}, declared_gaps={len(gaps)}")
    for gap in gaps:
        reason = str(gap.get("validation_evidence") or gap.get("note") or "")
        print(f"[GAP] {gap.get('standard_id')}: {reason[:180]}")
    return 1 if bad else 0


def verify_pdfs(directory: Path) -> int:
    try:
        from pypdf import PdfReader  # 延迟导入，便于 --help 无需安装 pypdf
    except Exception:  # noqa: BLE001
        print("[BAD] pypdf not installed; pip install pypdf")
        return 1
    files = sorted(directory.glob("*.pdf"))
    bad = 0
    for pdf in files:
        try:
            reader = PdfReader(str(pdf))
            text = (reader.pages[0].extract_text() or "").replace("\n", " ")[:80]
            print(f"[PDF]  {pdf.name} | {pdf.stat().st_size:,} B | {len(reader.pages)} pages | {text}")
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print(f"[BAD]  {pdf.name}: {exc}")
    print(f"checked {len(files)} PDFs, bad={bad}")
    return 1 if bad else 0


def fetch_standards() -> int:
    print("标准完整原文清单见 docs/standards/sources.json；第三方镜像链接可能需从 source_page_url 获取。")
    ok = sum(download(url, STANDARDS_DIR / name) for name, url in STANDARDS_PDF.items())
    print(f"official/legacy standards PDFs fetched: {ok}/{len(STANDARDS_PDF)}")
    print("其余标准请按 sources.json 的 source_url/source_page_url 获取完整原文，再运行 verify 校验哈希。")
    return 0


def fetch_papers() -> int:
    ok = sum(download(url, PAPERS_DIR / name) for name, url in PAPERS_PDF.items())
    print(f"papers PDFs fetched: {ok}/{len(PAPERS_PDF)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["verify", "papers", "standards"], help="verify: 校验本地原文与清单；papers/standards: 抓取入口")
    args = parser.parse_args()
    if args.action == "verify":
        rc = verify_standards()
        rc |= verify_pdfs(PAPERS_DIR)
        return rc
    if args.action == "papers":
        return fetch_papers()
    return fetch_standards()


if __name__ == "__main__":
    sys.exit(main())
