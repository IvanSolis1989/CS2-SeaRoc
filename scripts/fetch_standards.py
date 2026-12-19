#!/usr/bin/env python3
"""CS2-SeaRoc 标准/论文抓取与校验脚本（幂等，可重复运行）。

用法：
    python scripts/fetch_standards.py verify
    python scripts/fetch_standards.py papers
    python scripts/fetch_standards.py standards

说明：
- 只下载公开可访问的 PDF，并在写入前校验 %PDF 文件头与 pypdf 可读性；
- 对已知返回 403/超时的官方标准站不做无限重试（最多一次尝试），缺失部分以
  docs/standards/*.md 的公开条文整理版替代，详见 docs/standards/README.md；
- 依赖：Python 3.10+、pypdf（pip install pypdf）。
"""
from __future__ import annotations

import argparse
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STANDARDS_DIR = ROOT / "docs" / "standards"
PAPERS_DIR = ROOT / "docs" / "papers"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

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

# 受反爬/TLS/链接失效影响，仅作记录，不在脚本中循环重试
BLOCKED_STANDARDS_MD = [
    "GB/T 51328-2018 城市综合交通体系规划标准",
    "GB 50180-2018 城市居住区规划设计标准",
    "GB/T 36670-2018 城市道路交通组织设计规范",
    "GB 50137-2011 城市用地分类与规划建设用地标准",
]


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


def verify(directory: Path) -> int:
    from pypdf import PdfReader  # 延迟导入，便于 --help 无需安装 pypdf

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
    ok = sum(download(url, STANDARDS_DIR / name) for name, url in STANDARDS_PDF.items())
    print(f"standards PDFs fetched: {ok}/{len(STANDARDS_PDF)}")
    print("compiled Markdown standards (source blocked/unavailable): " + "; ".join(BLOCKED_STANDARDS_MD))
    return 0


def fetch_papers() -> int:
    ok = sum(download(url, PAPERS_DIR / name) for name, url in PAPERS_PDF.items())
    print(f"papers PDFs fetched: {ok}/{len(PAPERS_PDF)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["verify", "papers", "standards"], help="verify: 校验现有 PDF；papers/standards: 下载")
    args = parser.parse_args()
    if args.action == "verify":
        rc = verify(STANDARDS_DIR)
        rc |= verify(PAPERS_DIR)
        return rc
    if args.action == "papers":
        return fetch_papers()
    return fetch_standards()


if __name__ == "__main__":
    sys.exit(main())
