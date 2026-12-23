#!/usr/bin/env python3
"""CS2-SeaRoc 离线标准档案：扫描版 PDF 旋转/纠偏/精细 OCR + HTML 内嵌图表提取与 OCR。

子命令：
    python scripts/archive_ocr.py scan
    python scripts/archive_ocr.py ocr [--only 关键字] [--workers 8] [--dpi 200] [--force]
    python scripts/archive_ocr.py verify [--only 关键字] [--read-only]
    python scripts/archive_ocr.py html [--only 关键字] [--force]
    python scripts/archive_ocr.py verify-all [--only 关键字] [--read-only]

规则见 docs/standards/COLLATION_RULES.md。原始 PDF/HTML 永不修改；OCR/图表派生文本只保存在
本地 docs/standards/_ocr/ 与 docs/standards/_html_assets/（.gitignore 排除），sources.json 只记录
方法、校验统计与本地输出位置。依赖：PyMuPDF(fitz)、Pillow、opencv-python、numpy、
rapidocr_onnxruntime、beautifulsoup4。
verify-all 的范围是全卷 OCR 清单与 HTML 图片资产；单独保存的补页审计和文本层 PDF 不在此命令范围内。
"""
from __future__ import annotations

import os

# 控制多进程下 ONNX 线程数，避免 N 个 worker 再各自占满 32 核。
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_k, "1")

import argparse
import base64
import hashlib
import io
import json
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
STANDARDS_DIR = ROOT / "docs" / "standards"
SOURCES_MANIFEST = STANDARDS_DIR / "sources.json"
OCR_DIR = STANDARDS_DIR / "_ocr"
HTML_ASSET_DIR = STANDARDS_DIR / "_html_assets"
HTML_FILES = (
    "GBT51263-2017_轻轨交通设计标准.html",
    "GBT51327-2018_城市综合防灾规划标准.html",
    "GBT51346-2019_城市绿地规划标准.html",
    "GBT51402-2021_城市客运交通枢纽设计标准.html",
    "GB51143-2015_2021年版_防灾避难场所设计规范_全文.html",
)
# 已知双页拼版扫描件（物理页横向，左右各一页）。原始 PDF 不改动，仅在 OCR 时拆分。
SPREAD_LAYOUT = {
    "CJJ129-2009_城市快速路设计规程.pdf": "force",
}

WATERMARK_TERMS = (
    "住房城乡建设部信息公开",
    "住房和城乡建设部信息公开",
    "浏览专用",
    "免费标准网",
    "www.freebz.net",
    "www.bzfxw.com",
    "标准分享网",
    "无需注册",
    "即可下载",
    "免费下载",
)

_OCR = None
_ORI_OCR = None


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_sources() -> dict[str, Any]:
    return json.loads(SOURCES_MANIFEST.read_text(encoding="utf-8"))


def save_sources(data: dict[str, Any]) -> None:
    SOURCES_MANIFEST.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def strip_watermarks(text: str) -> str:
    out = text or ""
    for term in WATERMARK_TERMS:
        out = out.replace(term, "")
    return re.sub(r"[\s\u3000\u200b]+", "", out)


def substantive_chars(text: str) -> str:
    s = strip_watermarks(text)
    return "".join(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", s))


# ---------------------------------------------------------------------------
# PDF text-layer scan
# ---------------------------------------------------------------------------

def pdf_text_profile(path: Path) -> dict[str, Any]:
    import fitz

    doc = fitz.open(str(path))
    page_rows = []
    substantive_pages = 0
    for i, page in enumerate(doc):
        raw = page.get_text("text") or ""
        sub = substantive_chars(raw)
        good = len(sub)
        if good >= 40:
            substantive_pages += 1
        page_rows.append(
            {
                "page": i + 1,
                "raw_chars": len(re.sub(r"\s+", "", raw)),
                "substantive_chars": good,
                "rotation": int(page.rotation),
                "width": round(page.rect.width),
                "height": round(page.rect.height),
            }
        )
    n = len(page_rows)
    needs_ocr = n - substantive_pages >= max(1, n // 2)
    doc.close()
    return {
        "physical_pages": n,
        "substantive_pages": substantive_pages,
        "image_only_pages": n - substantive_pages,
        "needs_ocr": needs_ocr,
        "pages": page_rows,
    }


def scan_pdfs(only: str | None = None, include_supplemental: bool = True) -> list[dict[str, Any]]:
    data = load_sources()
    entries = list(data.get("sources") or [])
    if include_supplemental:
        entries += list(data.get("supplemental_files") or [])
    rows = []
    seen = set()
    for e in entries:
        if str(e.get("format", "")).lower() != "pdf":
            continue
        rel = e.get("target_file") or ""
        if not rel or rel in seen:
            continue
        seen.add(rel)
        p = ROOT / rel
        if not p.is_file():
            continue
        if only and only.lower() not in rel.lower():
            continue
        prof = pdf_text_profile(p)
        ocr_manifest = OCR_DIR / p.stem / "manifest.json"
        rows.append(
            {
                "target_file": rel,
                "standard_id": e.get("standard_id", p.stem),
                "source_sha256": e.get("sha256"),
                "physical_pages": prof["physical_pages"],
                "substantive_pages": prof["substantive_pages"],
                "image_only_pages": prof["image_only_pages"],
                "needs_ocr": prof["needs_ocr"],
                "ocr_done": ocr_manifest.is_file(),
                "partial_image_pages": [
                    x["page"] for x in prof["pages"] if x["substantive_chars"] < 40
                ]
                if not prof["needs_ocr"]
                else [],
            }
        )
    return rows


def cmd_scan(args: argparse.Namespace) -> int:
    rows = scan_pdfs(args.only)
    for r in rows:
        flag = "NEEDS_OCR" if r["needs_ocr"] else "text-layer"
        print(
            f"[{flag:10}] {r['target_file']} | pages={r['physical_pages']} "
            f"substantive={r['substantive_pages']} ocr_done={r['ocr_done']} "
            f"partial={len(r['partial_image_pages'])}"
        )
    print(
        f"scanned={len(rows)} needs_ocr={sum(r['needs_ocr'] for r in rows)} "
        f"text_layer={sum(not r['needs_ocr'] for r in rows)}"
    )
    if args.json:
        write_json(Path(args.json), rows)
    return 0


# ---------------------------------------------------------------------------
# OCR worker
# ---------------------------------------------------------------------------

def _init_worker() -> None:
    global _OCR, _ORI_OCR
    # RapidOCR 的 ONNX SessionOptions 未显式设置线程数，默认会占满全部核；多进程下必须
    # 通过 InferenceSession 包装器限制每进程线程数，否则 N 个 worker 会互相争抢导致严重变慢。
    import rapidocr_onnxruntime.utils as rutils

    threads = max(1, int(os.environ.get("ARCHIVE_OCR_THREADS", "2")))
    orig_session = rutils.InferenceSession

    def patched_session(model, sess_options=None, **kwargs):
        if sess_options is not None:
            sess_options.intra_op_num_threads = threads
            sess_options.inter_op_num_threads = 1
        return orig_session(model, sess_options=sess_options, **kwargs)

    rutils.InferenceSession = patched_session
    from rapidocr_onnxruntime import RapidOCR

    # det_limit_type=max + det_limit_side_len=960：检测阶段缩放长边，识别仍用原分辨率裁片；
    # 实测比默认（max side 不设限）快 30–40% 且字符/置信度不降。
    base = {"det_model_path": "", "det_limit_side_len": 960, "det_limit_type": "max"}
    _OCR = RapidOCR(**base)
    _ORI_OCR = RapidOCR(use_angle_cls=False, **{**base, "det_limit_side_len": 768})


def _render_page(path: str, page_idx: int, dpi: int):
    import fitz
    import numpy as np

    doc = fitz.open(path)
    page = doc[page_idx]
    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3).copy()
    doc.close()
    return arr


def _box_dims(box) -> tuple[float, float]:
    xs = [float(p[0]) for p in box]
    ys = [float(p[1]) for p in box]
    return max(xs) - min(xs), max(ys) - min(ys)


def _quick_orientation_eval(pil_img) -> tuple[float, int, int, int]:
    """只用检测框几何 + 少量文字行识别判断方向，实测比整页 OCR 快约 10 倍。

    返回 (top_score, horizontal_boxes, vertical_boxes, recognized_chars)。
    """
    import numpy as np

    engine = _ORI_OCR
    arr = np.array(pil_img)
    img = engine.load_img(arr)
    dt_boxes, _ = engine.text_detector(img)
    if dt_boxes is None or len(dt_boxes) == 0:
        return 0.0, 0, 0, 0
    dt_boxes = engine.sorted_boxes(dt_boxes)
    horiz, vert = [], []
    for box in dt_boxes:
        w, h = _box_dims(box)
        if w >= 1.15 * max(h, 1.0):
            horiz.append((w * h, box))
        else:
            vert.append((w * h, box))
    # 取面积最大的若干横向文本框做少量识别，用于区分 0°/180°。
    picks = [box for _, box in sorted(horiz, key=lambda z: -z[0])[:6]]
    if not picks:
        return 0.0, len(horiz), len(vert), 0
    crops = engine.get_crop_img_list(img, np.stack(picks))
    rec_res, _ = engine.text_recognizer(crops)
    score = 0.0
    chars = 0
    for text, conf in rec_res:
        c = float(conf)
        ln = len(str(text).strip())
        if ln >= 1:
            chars += ln
            score += (c * c) * min(ln, 40)
    return score, len(horiz), len(vert), chars


def _pick_orientation(arr) -> tuple[int, dict[str, Any]]:
    """返回 PIL 逆时针旋转角度（0/90/180/270）与候选评分。"""
    from PIL import Image

    pil = Image.fromarray(arr)
    w, h = pil.size
    scale = min(1.0, 1000.0 / max(w, h))
    if scale < 1.0:
        pil = pil.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)

    def evaluate(angle: int) -> tuple[float, int, int, int]:
        im = pil.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255)) if angle else pil
        return _quick_orientation_eval(im)

    score0 = evaluate(0)
    stats: dict[str, Any] = {"0": score0}
    if score0[0] >= 25.0 and score0[1] >= 1 and score0[1] >= score0[2]:
        return 0, stats
    best_angle, best = 0, score0
    for ang in (180, 90, 270):
        sc = evaluate(ang)
        stats[str(ang)] = sc
        if sc[0] > best[0]:
            best_angle, best = ang, sc
    if best[0] < 15.0:
        return 0, stats
    return best_angle, stats


def _rotate_pil(arr, angle: int):
    from PIL import Image
    import numpy as np

    if angle % 360 == 0:
        return arr
    im = Image.fromarray(arr).rotate(angle, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    return np.array(im)


def _estimate_skew(arr) -> float:
    import cv2
    import numpy as np

    h, w = arr.shape[:2]
    scale = min(1.0, 850.0 / max(h, w))
    small = cv2.resize(arr, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA) if scale < 1 else arr
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    hh, ww = gray.shape
    margin = int(min(hh, ww) * 0.02)
    gray = gray[margin : hh - margin, margin : ww - margin]
    _, bw = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY_INV)
    if bw.mean() < 1.0:
        return 0.0
    center = (bw.shape[1] / 2.0, bw.shape[0] / 2.0)
    best_angle, best_score = 0.0, -1.0
    for ang in np.arange(-3.0, 3.01, 0.5):
        mat = cv2.getRotationMatrix2D(center, float(ang), 1.0)
        rot = cv2.warpAffine(bw, mat, (bw.shape[1], bw.shape[0]), flags=cv2.INTER_NEAREST, borderValue=0)
        rows = rot.sum(axis=1, dtype=np.float64)
        score = float(rows.var())
        if score > best_score:
            best_angle, best_score = float(ang), score
    a0 = best_angle
    for ang in np.arange(a0 - 0.4, a0 + 0.41, 0.1):
        mat = cv2.getRotationMatrix2D(center, float(ang), 1.0)
        rot = cv2.warpAffine(bw, mat, (bw.shape[1], bw.shape[0]), flags=cv2.INTER_NEAREST, borderValue=0)
        rows = rot.sum(axis=1, dtype=np.float64)
        score = float(rows.var())
        if score > best_score:
            best_angle, best_score = float(ang), score
    return round(best_angle, 2) if abs(best_angle) >= 0.4 else 0.0


def _split_spread(arr, layout: str):
    if layout != "force":
        return [("full", arr)]
    import numpy as np

    w = arr.shape[1]
    mid = w // 2
    return [("left", np.ascontiguousarray(arr[:, :mid])), ("right", np.ascontiguousarray(arr[:, mid:]))]


def _rotation_search(scores: dict[str, Any]) -> str:
    return "upright_early_exit" if set(scores) == {"0"} else "four_angles"


def _page_text(page: dict[str, Any], text: str) -> str:
    return (
        f"===== physical_page={page['physical_page']} logical_page={page['logical_page']} part={page['part']} ====="
        f" [rotation_ccw={page['rotation_ccw']}, skew_deg={page['skew_deg']}, blank={page['blank']}]\n"
        + ("[BLANK PAGE]\n" if page["blank"] else text + "\n")
    )


def _join_page_texts(texts: list[str]) -> str:
    return "\n".join(text.strip() + "\n" for text in texts)


def _line_text(lines: list[dict[str, Any]]) -> str:
    return "\n".join(line["text"] for line in lines)


def _ocr_lines(res) -> list[dict[str, Any]]:
    if not res:
        return []
    items = []
    for box, txt, conf in res:
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        items.append(
            {
                "bbox": [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)],
                "cx": (min(xs) + max(xs)) / 2.0,
                "cy": (min(ys) + max(ys)) / 2.0,
                "h": max(1.0, max(ys) - min(ys)),
                "text": str(txt),
                "conf": round(float(conf), 4),
            }
        )
    items.sort(key=lambda z: (z["cy"], z["cx"]))
    med_h = sorted(z["h"] for z in items)[len(items) // 2] if items else 12.0
    tol = max(6.0, med_h * 0.6)
    rows: list[list[dict[str, Any]]] = []
    row_cy: list[float] = []
    for it in items:
        placed = False
        for k in range(len(rows) - 1, -1, -1):
            if abs(it["cy"] - row_cy[k]) <= tol:
                rows[k].append(it)
                row_cy[k] = sum(z["cy"] for z in rows[k]) / len(rows[k])
                placed = True
                break
        if not placed:
            rows.append([it])
            row_cy.append(it["cy"])
    out = []
    for row in rows:
        row.sort(key=lambda z: z["cx"])
        # 合并同一行内相邻文本；保留分栏间隙为空格。
        text = " ".join(z["text"] for z in row)
        out.append(
            {
                "text": text,
                "conf": round(sum(z["conf"] for z in row) / len(row), 4),
                "bbox": [
                    min(z["bbox"][0] for z in row),
                    min(z["bbox"][1] for z in row),
                    max(z["bbox"][2] for z in row),
                    max(z["bbox"][3] for z in row),
                ],
            }
        )
    return out


def _process_page_arrays(arrays: list[tuple[str, Any]], meta: dict[str, Any]) -> list[dict[str, Any]]:
    """对已拆分/渲染的 logical page 图像做定向、纠偏、精细 OCR。"""
    summaries = []
    for part, arr in arrays:
        phys = meta["physical_page"]
        logical = meta["logical_base"] + meta["part_offset"]
        rot, rot_stats = _pick_orientation(arr)
        if rot:
            arr = _rotate_pil(arr, rot)
        gray = (0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2])
        ink_ratio = float((gray < 205).mean())
        skew = _estimate_skew(arr) if ink_ratio >= 0.0015 else 0.0
        if skew:
            arr = _rotate_pil(arr, skew)
        res, _ = _OCR(arr)
        lines = _ocr_lines(res)
        text = _line_text(lines)
        sub = substantive_chars(text)
        # 仅站点/机关水印或极低墨迹的半页也按空白处理（正文页墨迹占比通常 >0.5%）。
        blank = ink_ratio < 0.0012 and len(sub) < 20
        confs = [x["conf"] for x in lines]
        page_id = f"{logical:04d}"
        pdir = Path(meta["out_dir"]) / "pages"
        pdir.mkdir(parents=True, exist_ok=True)
        physical_rot = meta["physical_rotation_ccw"]
        physical_scores = meta["physical_rotation_scores"]
        page_obj = {
            "physical_page": phys,
            "logical_page": logical,
            "part": part,
            "rotation_ccw": rot,
            "rotation_scores": {k: list(v) for k, v in rot_stats.items()},
            "rotation_search": _rotation_search(rot_stats),
            "physical_rotation_ccw": physical_rot,
            "physical_rotation_scores": {k: list(v) for k, v in physical_scores.items()},
            "physical_rotation_search": _rotation_search(physical_scores),
            "effective_rotation_ccw": (physical_rot + rot) % 360,
            "skew_deg": skew,
            "ink_ratio": round(ink_ratio, 6),
            "blank": blank,
            "chars": len(re.sub(r"\s+", "", text)),
            "substantive_chars": len(sub),
            "line_count": len(lines),
            "mean_conf": round(sum(confs) / len(confs), 4) if confs else 0.0,
            "min_conf": round(min(confs), 4) if confs else 0.0,
            "lines": lines,
        }
        (pdir / f"page_{page_id}.txt").write_text(_page_text(page_obj, text), encoding="utf-8")
        write_json(pdir / f"page_{page_id}.json", page_obj)
        summaries.append({k: v for k, v in page_obj.items() if k not in {"lines", "rotation_scores", "physical_rotation_scores"}})
    return summaries


def _process_chunk(task: dict[str, Any]) -> list[dict[str, Any]]:
    pdf_path = task["pdf_path"]
    layout = task["layout"]
    dpi = task["dpi"]
    sums = []
    for phys_idx in range(task["start"], task["end"]):
        arr = _render_page(pdf_path, phys_idx, dpi)
        # 先对整页定方向，再按双页拼版拆分；左右半页各自再校正一次方向（代价低，防止半页歪斜）。
        full_rot, full_scores = _pick_orientation(arr)
        if full_rot:
            arr = _rotate_pil(arr, full_rot)
        parts = _split_spread(arr, layout)
        for off, (part, subarr) in enumerate(parts):
            meta = {
                "physical_page": phys_idx + 1,
                "logical_base": phys_idx * len(parts) + 1,
                "part_offset": off,
                "out_dir": task["out_dir"],
                "physical_rotation_ccw": full_rot,
                "physical_rotation_scores": full_scores,
            }
            sums += _process_page_arrays([(part, subarr)], meta)
    return sums


def build_ocr_tasks(entries: list[dict[str, Any]], opts: argparse.Namespace) -> list[dict[str, Any]]:
    tasks = []
    for e, path in entries:
        stem = path.stem
        out_dir = OCR_DIR / stem
        layout = SPREAD_LAYOUT.get(path.name, "none")
        import fitz

        doc = fitz.open(str(path))
        n = doc.page_count
        doc.close()
        for start in range(0, n, opts.chunk):
            tasks.append(
                {
                    "target_file": e["target_file"],
                    "pdf_path": str(path),
                    "out_dir": str(out_dir),
                    "layout": layout,
                    "dpi": opts.dpi,
                    "start": start,
                    "end": min(n, start + opts.chunk),
                }
            )
    return tasks


def _select_ocr_entries(only: str | None, include_text_pdf: bool = False, force: bool = False):
    data = load_sources()
    entries = list(data.get("sources") or []) + list(data.get("supplemental_files") or [])
    selected = []
    seen = set()
    for e in entries:
        if str(e.get("format", "")).lower() != "pdf":
            continue
        rel = e.get("target_file") or ""
        if not rel or rel in seen:
            continue
        seen.add(rel)
        p = ROOT / rel
        if not p.is_file():
            continue
        if only and only.lower() not in rel.lower() and only.lower() not in str(e.get("standard_id", "")).lower():
            continue
        if not include_text_pdf:
            prof = pdf_text_profile(p)
            if not prof["needs_ocr"]:
                continue
        if not force:
            mfile = OCR_DIR / p.stem / "manifest.json"
            if mfile.is_file():
                try:
                    m = json.loads(mfile.read_text(encoding="utf-8"))
                    if m.get("source_sha256") == sha256_file(p) and m.get("status") == "complete":
                        print(f"[SKIP] {rel}: OCR manifest already complete (use --force to redo)")
                        continue
                except Exception:
                    pass
        selected.append((e, p))
    return selected


def cmd_ocr(args: argparse.Namespace) -> int:
    entries = _select_ocr_entries(args.only, include_text_pdf=args.include_text, force=args.force)
    if not entries:
        print("no PDFs selected for OCR")
        return 0
    os.environ["ARCHIVE_OCR_THREADS"] = str(max(1, args.threads))
    tasks = build_ocr_tasks(entries, args)
    workers = max(1, min(args.workers, len(tasks)))
    print(
        f"OCR docs={len(entries)} tasks={len(tasks)} workers={workers} dpi={args.dpi} "
        f"threads_per_worker={args.threads}",
        flush=True,
    )
    started = time.time()
    results_by_doc: dict[str, list[dict[str, Any]]] = {e["target_file"]: [] for e, _ in entries}
    # Task list 与 entries 顺序一一对应（build_ocr_tasks 按 entries 顺序、每 chunk 个物理页生成）。
    task_targets = []
    for e, path in entries:
        import fitz

        d = fitz.open(str(path))
        n = d.page_count
        d.close()
        for _ in range(0, n, args.chunk):
            task_targets.append(e["target_file"])
    done = 0
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker) as pool:
        futs = {pool.submit(_process_chunk, t): i for i, t in enumerate(tasks)}
        for fut in as_completed(futs):
            idx = futs[fut]
            target = task_targets[idx]
            try:
                sums = fut.result()
            except Exception as exc:  # noqa: BLE001
                print(f"[ERROR] task {idx} {target}: {type(exc).__name__}: {exc}", flush=True)
                raise
            results_by_doc[target].extend(sums)
            done += 1
            if done % 10 == 0 or done == len(tasks):
                elapsed = time.time() - started
                print(f"progress tasks={done}/{len(tasks)} elapsed={elapsed:.1f}s", flush=True)

    data = load_sources()
    by_target = {e["target_file"]: e for e in (data.get("sources") or []) + (data.get("supplemental_files") or [])}
    for e, path in entries:
        target = e["target_file"]
        sums = sorted(results_by_doc[target], key=lambda z: z["logical_page"])
        out_dir = OCR_DIR / path.stem
        write_json(out_dir / "manifest.json", {"status": "partial", "target_file": target})
        pages = []
        page_texts = []
        for s in sums:
            pages.append(s)
            pfile = out_dir / "pages" / f"page_{s['logical_page']:04d}.txt"
            page_texts.append(pfile.read_text(encoding="utf-8"))
        full_text = _join_page_texts(page_texts)
        (out_dir / "full_text.txt").write_text(full_text, encoding="utf-8")
        nonblank = [p for p in pages if not p["blank"]]
        weighted_conf = (
            sum(p["mean_conf"] * max(1, p["substantive_chars"]) for p in nonblank)
            / max(1, sum(max(1, p["substantive_chars"]) for p in nonblank))
            if nonblank
            else 0.0
        )
        low_conf = [p["logical_page"] for p in nonblank if p["mean_conf"] < 0.75 or p["substantive_chars"] < 20]
        mean_chars = sum(p["substantive_chars"] for p in nonblank) / max(1, len(nonblank))
        # 页码依据来源 physical pages 与 layout
        import fitz

        d = fitz.open(str(path))
        physical_pages = d.page_count
        d.close()
        layout = SPREAD_LAYOUT.get(path.name, "none")
        doc_manifest = {
            "status": "complete",
            "target_file": target,
            "standard_id": e.get("standard_id", path.stem),
            "stem": path.stem,
            "source_sha256": sha256_file(path),
            "source_bytes": path.stat().st_size,
            "physical_pages": physical_pages,
            "logical_pages": len(pages),
            "nonblank_pages": len(nonblank),
            "blank_pages": [p["logical_page"] for p in pages if p["blank"]],
            "total_chars": sum(p["chars"] for p in nonblank),
            "substantive_chars": sum(p["substantive_chars"] for p in nonblank),
            "mean_chars_per_page": round(mean_chars, 1),
            "mean_confidence_weighted": round(weighted_conf, 4),
            "min_page_confidence": round(min((p["mean_conf"] for p in nonblank), default=0.0), 4),
            "low_confidence_or_sparse_pages": low_conf,
            "rotated_pages": [
                {"logical_page": p["logical_page"], "rotation_ccw": p["effective_rotation_ccw"]}
                for p in pages
                if p["effective_rotation_ccw"]
            ],
            "deskewed_pages": [
                {"logical_page": p["logical_page"], "skew_deg": p["skew_deg"]}
                for p in nonblank
                if abs(p["skew_deg"]) >= 0.4
            ],
            "layout": layout,
            "dpi": args.dpi,
            "ocr_engine": "RapidOCR (PP-OCRv3 det/rec + cls), PyMuPDF render, physical-page and part orientation (upright early exit or four angles), projection deskew",
            "rotation_evidence_version": 1,
            "created_at": _now(),
            "pages": pages,
        }
        write_json(out_dir / "manifest.json", doc_manifest)
        entry = by_target.get(target)
        if entry is not None:
            entry["ocr"] = {
                "status": "complete",
                "source_sha256": doc_manifest["source_sha256"],
                "method": doc_manifest["ocr_engine"],
                "dpi": args.dpi,
                "layout": layout,
                "physical_pages": physical_pages,
                "logical_pages": len(pages),
                "nonblank_pages": len(nonblank),
                "total_substantive_chars": doc_manifest["substantive_chars"],
                "mean_confidence_weighted": doc_manifest["mean_confidence_weighted"],
                "min_page_confidence": doc_manifest["min_page_confidence"],
                "low_confidence_pages": low_conf,
                "rotated_page_count": len(doc_manifest["rotated_pages"]),
                "deskewed_page_count": len(doc_manifest["deskewed_pages"]),
                "output_dir": str(out_dir.relative_to(ROOT)).replace("\\", "/"),
                "manifest": str((out_dir / "manifest.json").relative_to(ROOT)).replace("\\", "/"),
                "auto_verified": False,
                "spot_check_verified": False,
            }
            save_sources(data)
        print(
            f"[OK] {path.name}: logical={len(pages)} nonblank={len(nonblank)} chars={doc_manifest['substantive_chars']} "
            f"conf={weighted_conf:.3f} lowconf={len(low_conf)}",
            flush=True,
        )
    print(f"OCR finished elapsed={time.time() - started:.1f}s")
    return 0


# ---------------------------------------------------------------------------
# OCR verification
# ---------------------------------------------------------------------------

def _valid_rotation_stage(page: dict[str, Any], prefix: str = "") -> bool:
    scores = page.get(prefix + "rotation_scores")
    angle = page.get(prefix + "rotation_ccw")
    if not isinstance(scores, dict) or set(scores) not in ({"0"}, {"0", "90", "180", "270"}):
        return False
    if not all(isinstance(score, list) and len(score) == 4
               and all(type(value) in (float, int) for value in score) for score in scores.values()):
        return False
    upright = scores["0"]
    early = upright[0] >= 25 and upright[1] >= 1 and upright[1] >= upright[2]
    if early != (set(scores) == {"0"}):
        return False
    best_angle = max(scores, key=lambda key: (scores[key][0], -(0, 180, 90, 270).index(int(key))))
    expected_angle = int(best_angle) if scores[best_angle][0] >= 15 else 0
    return type(angle) is int and angle == expected_angle and page.get(prefix + "rotation_search") == _rotation_search(scores)


def _verify_page_evidence(mfile: Path, pages: list[dict[str, Any]],
                          expected: list[tuple[int, str]], rotation_version: Any,
                          issues: list[str]) -> list[str]:
    directory = mfile.parent / "pages"
    texts = []
    physical_stages = {}
    expected_names = {f"page_{i:04d}{suffix}" for i in range(1, len(expected) + 1) for suffix in (".txt", ".json")}
    extra = sorted({p.name for p in directory.glob("page_*")} - expected_names)
    if extra:
        issues.append(f"unexpected page artifacts: {extra[:10]}")
    for logical, (physical, part) in enumerate(expected, 1):
        label = f"page {logical}"
        identity = {"logical_page": logical, "physical_page": physical, "part": part}
        summary = pages[logical - 1] if logical <= len(pages) else {}
        if any(summary.get(k) != v for k, v in identity.items()):
            issues.append(f"{label}: expected physical_page={physical}, part={part} in logical order")
        try:
            page = json.loads((directory / f"page_{logical:04d}.json").read_text(encoding="utf-8"))
            text = (directory / f"page_{logical:04d}.txt").read_text(encoding="utf-8")
            body = _line_text(page["lines"])
            if (text != _page_text(page, body) or len(page["lines"]) != page["line_count"]
                    or len(re.sub(r"\s+", "", body)) != page["chars"]
                    or len(substantive_chars(body)) != page["substantive_chars"]):
                issues.append(f"{label}: page txt/JSON disagree")
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            issues.append(f"{label}: unreadable page txt/JSON: {exc}")
            continue
        texts.append(text)
        if any(page.get(k) != v for k, v in identity.items()) or any(page.get(k) != v for k, v in summary.items()):
            issues.append(f"{label}: page JSON/manifest disagree")
        if rotation_version == 1 or "physical_rotation_ccw" in page:
            if not _valid_rotation_stage(page) or not _valid_rotation_stage(page, "physical_"):
                issues.append(f"{label}: invalid two-stage rotation evidence")
                continue
            physical_stage = (page["physical_rotation_ccw"], page["physical_rotation_scores"])
            if physical_stages.setdefault(physical, physical_stage) != physical_stage:
                issues.append(f"{label}: physical rotation evidence disagrees across parts")
            if page.get("effective_rotation_ccw") != (page["physical_rotation_ccw"] + page["rotation_ccw"]) % 360:
                issues.append(f"{label}: effective rotation disagrees with both recorded stages")
    return texts


def verify_ocr_manifest(mfile: Path) -> tuple[bool, list[str], dict[str, Any]]:
    m = json.loads(mfile.read_text(encoding="utf-8"))
    issues: list[str] = []
    warnings: list[str] = []
    src = ROOT / m["target_file"]
    pages = m.get("pages") or []
    layout = SPREAD_LAYOUT.get(src.name, "none")
    if m.get("layout") != layout:
        issues.append(f"layout differs from source configuration ({layout})")
    expected = []
    if not src.is_file():
        issues.append(f"source missing: {m['target_file']}")
    elif sha256_file(src) != m.get("source_sha256"):
        issues.append("source sha256 changed")
    else:
        import fitz

        with fitz.open(str(src)) as doc:
            physical_pages = doc.page_count
        parts = ("left", "right") if layout == "force" else ("full",)
        expected = [(physical, part) for physical in range(1, physical_pages + 1) for part in parts]
        if m.get("physical_pages") != physical_pages:
            issues.append(f"physical_pages differs from source PDF ({physical_pages})")
        if len(pages) != len(expected) or m.get("logical_pages") != len(expected):
            issues.append(f"expected {len(expected)} logical pages from PDF; manifest declares {m.get('logical_pages')} with {len(pages)} rows")
    rotation_version = m.get("rotation_evidence_version")
    if rotation_version is None:
        warnings.append("legacy OCR: physical-page rotation and scores were not recorded; part rotation alone cannot establish final orientation")
    elif rotation_version != 1:
        issues.append(f"unsupported rotation evidence version: {rotation_version}")
    page_texts = _verify_page_evidence(mfile, pages, expected, rotation_version, issues) if expected else []
    full = mfile.parent / "full_text.txt"
    if not full.is_file():
        issues.append("full_text.txt missing")
    else:
        text = full.read_text(encoding="utf-8")
        if expected and len(page_texts) == len(expected) and text != _join_page_texts(page_texts):
            issues.append("full_text.txt disagrees with ordered page txt")
        compact_text = text.replace(" ", "")
        # 标准号数字应至少出现一次（封面/页眉）；住建部公开正文等无封面扫描件
        # 可能确实不含封面标准号，此时若标题核心汉字已出现则降为 warning。
        nums = re.findall(r"\d{4,5}", str(m.get("standard_id", "")))
        title = str(m.get("title") or "")
        src_data = load_sources()
        all_entries = list(src_data.get("sources") or []) + list(src_data.get("supplemental_files") or [])
        for entry in all_entries:
            if entry.get("target_file") == m.get("target_file") and entry.get("title"):
                title = str(entry.get("title") or title)
                break
        if not title:
            for entry in all_entries:
                if entry.get("standard_id") == m.get("standard_id") and entry.get("title"):
                    title = str(entry.get("title") or title)
                    break
        title_cjk = "".join(re.findall(r"[\u4e00-\u9fff]", title))
        compact_nospace = re.sub(r"\s+", "", text)
        ngrams = [title_cjk[i : i + 4] for i in range(0, max(0, len(title_cjk) - 3))]
        title_found = any(g and g in compact_nospace for g in ngrams)
        for num in nums:
            if num not in compact_text:
                if title_found:
                    warnings.append(f"standard number token {num} absent from OCR text (source scan has no cover; title keyword present)")
                else:
                    issues.append(f"standard number token {num} not found in OCR text")
        if len(substantive_chars(text)) < max(50, m.get("logical_pages", 0) * 20):
            issues.append("too few substantive chars")
    empty_nonblank = [
        p["logical_page"]
        for p in pages
        if not p.get("blank") and p.get("substantive_chars", 0) < 10
    ]
    if empty_nonblank:
        warnings.append(f"sparse nonblank pages with <10 chars: {empty_nonblank[:15]}")
    low_conf = m.get("low_confidence_or_sparse_pages") or m.get("low_confidence_pages") or []
    info = {
        "manifest": str(mfile.relative_to(ROOT)).replace("\\", "/"),
        "standard_id": m.get("standard_id"),
        "logical_pages": m.get("logical_pages"),
        "nonblank_pages": m.get("nonblank_pages"),
        "blank_pages": len(m.get("blank_pages") or []),
        "substantive_chars": m.get("substantive_chars"),
        "mean_confidence_weighted": m.get("mean_confidence_weighted"),
        "min_page_confidence": m.get("min_page_confidence"),
        "low_confidence_pages": low_conf,
        "rotated_pages": len(m.get("rotated_pages") or []),
        "rotation_evidence_version": rotation_version,
        "deskewed_pages": len(m.get("deskewed_pages") or []),
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
    }
    return (not issues), issues, info


def cmd_verify(args: argparse.Namespace) -> int:
    data = load_sources()
    entries = {e["target_file"]: e for e in (data.get("sources") or []) + (data.get("supplemental_files") or [])}
    expected = {
        OCR_DIR / Path(target).stem / "manifest.json": entry
        for target, entry in entries.items()
        if isinstance(entry.get("ocr"), dict) and entry["ocr"].get("status") == "complete"
        and (not args.only or any(args.only.lower() in str(value).lower() for value in (target, entry.get("standard_id"))))
    }
    read_only = getattr(args, "read_only", False)
    changed = False
    total = ok = 0
    for mfile in sorted(set(OCR_DIR.glob("*/manifest.json")) | expected.keys()):
        try:
            m = json.loads(mfile.read_text(encoding="utf-8"))
            if not isinstance(m, dict):
                raise ValueError("manifest must be a JSON object")
        except (OSError, ValueError) as exc:
            if mfile in expected or not args.only or args.only.lower() in mfile.parent.name.lower():
                total += 1
                print(f"[BAD] {mfile}: unreadable manifest: {exc}")
            continue
        if mfile not in expected and args.only and args.only.lower() not in str(m.get("target_file", "")).lower() and args.only.lower() not in str(m.get("standard_id", "")).lower():
            continue
        total += 1
        if m.get("status") != "complete" or (mfile in expected and m.get("target_file") != expected[mfile]["target_file"]):
            print(f"[BAD] {mfile}: incomplete manifest or source identity mismatch")
            continue
        try:
            passed, issues, info = verify_ocr_manifest(mfile)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as exc:
            print(f"[BAD] {mfile}: invalid OCR evidence: {exc}")
            continue
        ok += int(passed)
        if not read_only:
            write_json(mfile.parent / "verification.json", {**info, "verified_at": _now()})
        print(
            f"[{'OK' if passed else 'BAD'}] {m.get('standard_id')} pages={info['logical_pages']} "
            f"blank={info['blank_pages']} chars={info['substantive_chars']} conf={info['mean_confidence_weighted']} "
            f"lowconf={len(info['low_confidence_pages'])} issues={len(issues)}"
        )
        for issue in issues:
            print("    -", issue)
        for warning in info.get("warnings") or []:
            print("    ~", warning)
        e = entries.get(m.get("target_file"))
        if not read_only and e is not None and isinstance(e.get("ocr"), dict):
            if e["ocr"].get("auto_verified") != passed:
                e["ocr"]["auto_verified"] = passed
                e["ocr"]["verified_at"] = _now()
                changed = True
    if changed:
        save_sources(data)
    print(f"verified OCR docs={ok}/{total}")
    return 0 if ok == total else 1


# ---------------------------------------------------------------------------
# HTML embedded images / tables
# ---------------------------------------------------------------------------

def _clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _html_images(path: Path) -> list[Any]:
    """中国政府网的页面中途就有 </html>，lxml 会丢掉后面的正文，所以用 html.parser。"""
    from bs4 import BeautifulSoup

    return BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "html.parser").find_all("img")


def extract_html_images(html_path: Path, only: str | None = None, force: bool = False) -> int:
    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR

    stem = html_path.stem
    out_dir = HTML_ASSET_DIR / stem
    manifest_path = out_dir / "assets_manifest.json"
    html_sha = sha256_file(html_path)
    if manifest_path.is_file() and not force:
        old = json.loads(manifest_path.read_text(encoding="utf-8"))
        if old.get("source_sha256") == html_sha:
            print(f"[SKIP] {html_path.name}: assets manifest already complete (use --force)")
            return 0
    imgs = _html_images(html_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    ocr = RapidOCR()
    assets = []
    full_lines = []
    # 解析 HTML 的来源主域名，供相对路径外链图片下载（如 /Web/uploads/...）。
    source_entry = None
    for item in list(load_sources().get("sources") or []) + list(load_sources().get("supplemental_files") or []):
        if item.get("target_file") == str(html_path.relative_to(ROOT)).replace("\\", "/"):
            source_entry = item
            break
    base_origin = ""
    if source_entry:
        from urllib.parse import urlparse

        su = str(source_entry.get("source_url") or source_entry.get("source_page_url") or "")
        pu = urlparse(su)
        if pu.scheme and pu.netloc:
            base_origin = f"{pu.scheme}://{pu.netloc}"
    for idx, img in enumerate(imgs, 1):
        src = img.get("src", "")
        raw = None
        mime = "image/png"
        download_note = ""
        if src.startswith("data:"):
            header, b64 = src.split(",", 1)
            mime = header.split(";")[0].replace("data:", "") or "image/png"
            raw = base64.b64decode(b64)
        elif src and (src.startswith("http://") or src.startswith("https://") or src.startswith("/")) and base_origin:
            import urllib.request
            from urllib.parse import urljoin

            url = src if src.startswith("http") else urljoin(base_origin + "/", src)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": base_origin + "/"})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read()
                    mime = (resp.headers.get("content-type") or "image/jpeg").split(";")[0]
                download_note = url
            except Exception as exc:  # noqa: BLE001
                assets.append({"index": idx, "status": "external_or_empty", "src": src[:200], "error": str(exc)[:120]})
                continue
        else:
            assets.append({"index": idx, "status": "external_or_empty", "src": src[:200]})
            continue
        pil = Image.open(io.BytesIO(raw))
        ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(mime, ".png")
        fname = f"img_{idx:03d}{ext}"
        fpath = out_dir / fname
        fpath.write_bytes(raw)
        # 上下文：最近标题、图前文字（题注常在图前）与紧邻后文。
        h = img.find_previous(["h1", "h2", "h3", "h4"])
        head = _clean_text(h.get_text(" ", strip=True))[:120] if h else ""
        prev = ""
        for s in img.find_all_previous(string=True, limit=5):
            x = _clean_text(str(s))
            if x:
                prev = x[:160]
                break
        nxt = ""
        for s in img.find_all_next(string=True, limit=4):
            x = _clean_text(str(s))
            if x:
                nxt = x[:160]
                break
        # OCR 用 RGB numpy 或临时路径
        if max(pil.size) < 1200:
            scale = 2.0 if max(pil.size) < 700 else 1.5
            ocr_img = pil.convert("RGB").resize((int(pil.width * scale), int(pil.height * scale)), Image.Resampling.LANCZOS)
            ocr_path = out_dir / f".tmp_ocr_{idx:03d}.png"
            ocr_img.save(ocr_path)
            res, _ = ocr(str(ocr_path))
            ocr_path.unlink(missing_ok=True)
        else:
            res, _ = ocr(str(fpath))
        lines = _ocr_lines(res)
        text = _line_text(lines)
        (out_dir / f"img_{idx:03d}.txt").write_text(text + "\n", encoding="utf-8")
        confs = [x["conf"] for x in lines]
        obj = {
            "index": idx,
            "file": fname,
            "relative_file": str(fpath.relative_to(ROOT)).replace("\\", "/"),
            "mime": mime,
            "format": pil.format,
            "source_download_url": download_note or None,
            "width": pil.width,
            "height": pil.height,
            "bytes": len(raw),
            "sha256": sha256_bytes(raw),
            "heading": head,
            "prev_text": prev,
            "next_text": nxt,
            "mean_conf": round(sum(confs) / len(confs), 4) if confs else 0.0,
            "min_conf": round(min(confs), 4) if confs else 0.0,
            "line_count": len(lines),
            "chars": len(re.sub(r"\s+", "", text)),
            "ocr_text": text,
            "ocr_lines": lines,
            "ocr_status": "completed" if text.strip() else "empty",
            "visual_reviewed": False,
            "verified_transcription": None,
        }
        if not text.strip():
            obj["ocr_empty_reason"] = "Initial OCR ran on the extracted image and returned no text."
        write_json(out_dir / f"img_{idx:03d}.json", obj)
        assets.append(obj)
        full_lines.append(f"===== img_{idx:03d} | heading={head} | prev={prev} =====\n{text}\n")
        print(
            f"[IMG] {stem[:20]} #{idx:02d} {pil.width}x{pil.height} chars={obj['chars']} "
            f"conf={obj['mean_conf']:.2f} prev={prev[:45]}",
            flush=True,
        )
    manifest = {
        "status": "complete",
        "html_file": str(html_path.relative_to(ROOT)).replace("\\", "/"),
        "source_sha256": html_sha,
        "img_count": len(imgs),
        "assets": assets,
        "created_at": _now(),
        "note": "OCR 为机器初稿；带表格/公式/关键指标的图片必须视觉复核并在 assets 条目填写 verified_transcription。",
    }
    write_json(manifest_path, manifest)
    (out_dir / "full_ocr_text.txt").write_text("\n".join(full_lines), encoding="utf-8")
    print(f"[OK] {html_path.name}: extracted/OCR {len(assets)} images -> {out_dir.relative_to(ROOT)}")
    return 0


def cmd_html(args: argparse.Namespace) -> int:
    files = []
    for rel in HTML_FILES:
        if args.only and args.only.lower() not in rel.lower():
            continue
        p = STANDARDS_DIR / rel
        if p.is_file():
            files.append(p)
    if not files:
        print("no HTML files matched")
        return 0
    for f in files:
        extract_html_images(f, args.only, args.force)
    return 0


def _verify_image_evidence(directory: Path, asset: dict[str, Any], image_sha: str,
                           retry: dict[str, Any] | None, issues: list[str]) -> None:
    index = asset["index"]
    label = f"asset {index}"
    try:
        record = json.loads((directory / f"img_{index:03d}.json").read_text(encoding="utf-8"))
        text = (directory / f"img_{index:03d}.txt").read_text(encoding="utf-8")
        fields = ("index", "file", "sha256", "ocr_text", "ocr_lines", "chars", "line_count")
        if record.get("sha256") != image_sha or any(record[key] != asset[key] for key in fields):
            issues.append(f"{label}: OCR JSON/image/manifest disagree")
        ocr_text = _line_text(record["ocr_lines"])
        if (text != ocr_text + "\n" or record["ocr_text"] != ocr_text
                or record["line_count"] != len(record["ocr_lines"])
                or record["chars"] != len(re.sub(r"\s+", "", ocr_text))):
            issues.append(f"{label}: OCR txt and JSON output disagree")
        if record.get("ocr_status", "completed" if ocr_text.strip() else "empty") != ("completed" if ocr_text.strip() else "empty"):
            issues.append(f"{label}: initial OCR status disagrees with saved output")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        issues.append(f"{label}: unreadable OCR txt/JSON: {exc}")
        return
    transcription = asset.get("verified_transcription")
    reviewed = asset.get("visual_reviewed") is True and isinstance(transcription, str) and bool(transcription.strip())
    review_sha = asset.get("reviewed_image_sha256")
    if asset.get("visual_reviewed") and not reviewed:
        issues.append(f"{label}: visual review lacks independent transcription")
    if review_sha is not None and review_sha != image_sha:
        issues.append(f"{label}: transcription image hash mismatch")
    if not ocr_text.strip():
        reason = asset.get("ocr_empty_reason")
        if not isinstance(reason, str) or not reason.strip() or not reviewed or review_sha != image_sha:
            issues.append(f"{label}: empty initial OCR lacks a reason and hash-bound visual transcription")
    if retry is not None:
        retry_lines = retry["lines"]
        retry_text = _line_text(retry_lines)
        padded_text = [_line_text(attempt["lines"]).strip() for attempt in retry.get("padded_attempts", [])]
        if (retry.get("source_sha256") != image_sha
                or retry.get("original_size") != [record["width"], record["height"]]
                or retry.get("text") != retry_text
                or not retry.get("engine")):
            issues.append(f"{label}: OCR retry evidence disagrees with original image or recorded lines")
        elif not retry_text.strip() and not any(padded_text) and not reviewed:
            issues.append(f"{label}: OCR retry is empty and lacks visual transcription")


def _verify_html_manifest(mfile: Path, manifest: dict[str, Any],
                          expected_source: Path | None) -> list[str]:
    issues = []
    src = ROOT / manifest["html_file"]
    if (manifest["status"] != "complete" or (expected_source is not None and src != expected_source)
            or not src.is_file() or sha256_file(src) != manifest.get("source_sha256")):
        return ["source HTML missing/changed or manifest incomplete"]
    images = _html_images(src)
    assets = manifest["assets"]
    if len(images) != manifest["img_count"] or len(assets) != len(images):
        issues.append("asset count differs from source HTML")
    if [a["index"] for a in assets] != list(range(1, len(images) + 1)):
        issues.append("asset indices must independently cover the source HTML in order")
    retry_path = mfile.parent / "ocr_scale_retry.json"
    retries = {}
    if retry_path.exists():
        for row in json.loads(retry_path.read_text(encoding="utf-8")):
            index = row["index"]
            if index in retries or index not in range(1, len(images) + 1):
                issues.append(f"duplicate or unknown OCR retry asset: {index}")
            retries[index] = row
    for asset, image in zip(assets, images):
        index = asset["index"]
        if asset.get("status") == "external_or_empty":
            issues.append(f"asset {index} not embedded")
            continue
        filename = asset["file"]
        fp = mfile.parent / filename
        if filename != fp.name or fp.stem != f"img_{index:03d}" or fp != ROOT / asset["relative_file"] or not fp.is_file():
            issues.append(f"asset {index} missing or has an invalid file identity")
            continue
        image_sha = sha256_file(fp)
        img_src = image.get("src", "")
        if image_sha != asset["sha256"]:
            issues.append(f"asset {index} image hash mismatch")
        if img_src.startswith("data:"):
            if sha256_bytes(base64.b64decode(img_src.split(",", 1)[1])) != image_sha:
                issues.append(f"asset {index} image does not match embedded HTML data")
        _verify_image_evidence(mfile.parent, asset, image_sha, retries.get(index), issues)
    if assets and not any(a.get("visual_reviewed") is True for a in assets):
        issues.append("no image has visual_reviewed/verified_transcription (key tables must be visually verified)")
    return issues


def verify_html_assets(only: str | None = None) -> tuple[int, int]:
    total = ok = 0
    expected = {
        HTML_ASSET_DIR / Path(name).stem / "assets_manifest.json": STANDARDS_DIR / name
        for name in HTML_FILES if (STANDARDS_DIR / name).is_file() and (not only or only.lower() in name.lower())
    }
    for mfile in sorted(set(HTML_ASSET_DIR.glob("*/assets_manifest.json")) | expected.keys()):
        try:
            m = json.loads(mfile.read_text(encoding="utf-8"))
            if mfile not in expected and only and only.lower() not in str(m.get("html_file", "")).lower():
                continue
            issues = _verify_html_manifest(mfile, m, expected.get(mfile))
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            if mfile in expected or not only or only.lower() in mfile.parent.name.lower():
                print(f"[BAD] {mfile}: unreadable HTML evidence: {exc}")
                total += 1
            continue
        assets = m.get("assets") or []
        reviewed = sum(1 for a in assets if a.get("visual_reviewed") is True)
        total += 1
        ok += int(not issues)
        print(
            f"[{'OK' if not issues else 'BAD'}] {mfile.parent.name} imgs={len(assets)} "
            f"visual_reviewed={reviewed}/{len(assets)} issues={len(issues)}"
        )
        for i in issues[:5]:
            print("    -", i)
        unreviewed = len(assets) - reviewed
        if unreviewed:
            print(f"    ~ {unreviewed} images only OCR draft; do not cite unless verified_transcription exists")
    return ok, total


def cmd_verify_all(args: argparse.Namespace) -> int:
    print("verify-all scope: full-volume OCR manifests and HTML image assets; separate sparse-page audits are excluded")
    rc = cmd_verify(args)
    ok, total = verify_html_assets(args.only)
    print(f"verified HTML asset manifests={ok}/{total}")
    return rc if rc else (0 if ok == total else 1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    p_scan = sub.add_parser("scan", help="扫描 PDF 文本层，列出需要 OCR 的文件")
    p_scan.add_argument("--only", help="按文件名/标准号子串过滤")
    p_scan.add_argument("--json", help="输出扫描结果 JSON")
    p_scan.set_defaults(func=cmd_scan)

    p_ocr = sub.add_parser("ocr", help="对无可用文本层的扫描 PDF 进行定向/纠偏/精细 OCR")
    p_ocr.add_argument("--only", help="按文件名/标准号子串过滤")
    p_ocr.add_argument("--workers", type=int, default=12)
    p_ocr.add_argument("--threads", type=int, default=2, help="每个 OCR worker 的 ONNX 线程数")
    p_ocr.add_argument("--chunk", type=int, default=4, help="每个任务处理的物理页数")
    p_ocr.add_argument("--dpi", type=int, default=200)
    p_ocr.add_argument("--force", action="store_true")
    p_ocr.add_argument("--include-text", action="store_true", help="连已有文本层的 PDF 也重做 OCR（一般不需要）")
    p_ocr.set_defaults(func=cmd_ocr)

    p_ver = sub.add_parser("verify", help="校验 OCR 输出完整性与覆盖")
    p_ver.add_argument("--only", help="按文件名/标准号子串过滤")
    p_ver.add_argument("--read-only", action="store_true", help="只检查和输出诊断，不更新本地回执与来源清单")
    p_ver.set_defaults(func=cmd_verify)

    p_html = sub.add_parser("html", help="提取 HTML 内嵌图片并 OCR")
    p_html.add_argument("--only", help="按 HTML 文件名子串过滤")
    p_html.add_argument("--force", action="store_true")
    p_html.set_defaults(func=cmd_html)

    p_all = sub.add_parser("verify-all", help="校验全卷 PDF OCR 清单与 HTML 图片资产")
    p_all.add_argument("--only", help="按文件名/标准号子串过滤")
    p_all.add_argument("--read-only", action="store_true", help="只检查和输出诊断，不更新本地回执与来源清单")
    p_all.set_defaults(func=cmd_verify_all)

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
