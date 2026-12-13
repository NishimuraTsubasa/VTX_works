"""PDF 1件を、原本の出典に戻れる単一のJSONオブジェクトへ変換する。"""
from __future__ import annotations

import io
import json
import logging
import math
from pathlib import Path
import re
import subprocess

import pdfplumber
import pypdfium2 as pdfium

from analysis_ir import analyse_page, assemble, load_profile
from source import check_pdf, digest

HOME = Path(__file__).resolve().parent
EXTRACTOR_VERSION = 3
OPTIONS = dict(extract_tables=True, check_digits=False, ocr=False,
               ocr_languages="jpn+eng", tesseract_path="tesseract")
MODULES = ("extract.py", "analysis_ir.py", "numbers_ir.py", "discovery.py",
           "layouts.py", "verify_numbers.py", "../requirements.txt")
logging.getLogger("pdfminer").setLevel(logging.ERROR)


def signature(cfg):
    """保存先・スケジュール変更では再抽出しない。抽出規則や対象設定の変更時は必ず再抽出。"""
    files = [HOME / name for name in MODULES]
    files.extend(sorted((HOME / "profiles").glob("*.json")))
    manifest = [(p.name, digest(p.read_bytes().replace(b"\r\n", b"\n"))) for p in files]
    opts = {key: cfg.get(key, default) for key, default in OPTIONS.items()}
    return digest(json.dumps([EXTRACTOR_VERSION, manifest, opts], sort_keys=True).encode())[:16]


def clean(text, n, landscape):
    rows = []
    for line in (text or "").replace("J\x02ICS", "J-ICS").splitlines():
        s = re.sub(r"[\x00-\x1f\x7f\u200b\ufeff]", "", line).strip()
        if not s or re.fullmatch(r"Copyright\s*©.*", s, re.I):
            continue
        if "コンテンツは誤りを含む可能性があります" in s and len(s) < 50:
            continue
        if landscape and s == str(n):
            continue
        rows.append(s)
    return "\n".join(rows)


def weak(text):
    s = re.sub(r"\s", "", text)
    return (len(s) < 24 or s.count("\ufffd") > max(1, len(s) * .02)
            or s.count("(cid:") > 2)


def raster(page, dpi):
    """数値の画素照合またはOCR用。レンダリング結果はメモリ内だけで使う。"""
    w, h = page.get_size()
    if min(w, h) <= 0 or not math.isfinite(w * h):
        raise ValueError("PDFページの寸法が不正です")
    scale = min(dpi / 72, math.sqrt(22_000_000 / (w * h)), 6800 / max(w, h))
    bitmap = page.render(scale=scale, draw_annots=False)
    try:
        return bitmap.to_pil().copy()
    finally:
        bitmap.close()


def find_tables(layout):
    bx, by, _, _ = layout.bbox
    for table in layout.find_tables():
        if len(table.rows) < 2 or len(table.columns) < 2:
            continue
        rows = table.extract(x_tolerance=1.2, y_tolerance=3)
        if sum(bool(s and s.strip()) for r in rows for s in r) < 4:
            continue
        x0, y0, x1, y1 = table.bbox
        yield {
            "cells": [list(row.cells) for row in table.rows],
            "bbox_ratio": [(x0 - bx) / layout.width, (y0 - by) / layout.height,
                           (x1 - bx) / layout.width, (y1 - by) / layout.height],
            "rows": rows,
        }


def text_and_tables(page, n, layout_page, opts, warnings, reviewed):
    w, h = page.get_size()
    ordered = positioned = ""
    layout, boxes = None, []
    try:
        layer = page.get_textpage()
        try:
            ordered = clean(layer.get_text_bounded(), n, w > h)
        finally:
            layer.close()
    except Exception as exc:
        warnings.append(f"PDFium文字抽出に失敗　{str(exc)[:120]}")
    if layout_page is not None:
        try:
            # スライド外の色見本や作業用テキストを除く。
            layout = layout_page.crop(layout_page.cropbox or layout_page.bbox,
                                      strict=False).dedupe_chars()
            if w <= h or weak(ordered):
                positioned = clean(layout.extract_text(x_tolerance=1.2, y_tolerance=3), n, w > h)
            if opts["extract_tables"] and not reviewed:
                boxes.extend(find_tables(layout))
        except Exception as exc:
            warnings.append(f"座標・罫線表の処理に失敗　{str(exc)[:150]}")
    if (not weak(ordered) and w > h) or (weak(positioned) and len(ordered) > len(positioned)):
        text, method = ordered, "pdfium"
    else:
        text, method = positioned, "pdfplumber"
    if weak(text) and not weak(ordered):
        text, method = ordered, "pdfium"
    if weak(text) and opts["ocr"] and not reviewed:
        try:
            buf = io.BytesIO()
            raster(page, 260).save(buf, format="PNG")
            result = subprocess.run([opts["tesseract_path"], "stdin", "stdout", "-l",
                                     opts["ocr_languages"]], input=buf.getvalue(),
                                    capture_output=True, timeout=120, check=False)
            if result.returncode:
                raise RuntimeError(result.stderr.decode("utf-8", "replace")[:220])
            candidate = clean(result.stdout.decode("utf-8", "replace"), n, w > h)
            if candidate and (len(candidate) > len(text) or not weak(candidate)):
                text, method = candidate, "ocr"
        except Exception as exc:
            warnings.append(f"OCR失敗　{str(exc)[:240]}")
    if not text:
        method = "image_only"
    return text, method, layout, boxes


def extract_document(data: bytes, item: dict, issuer: dict, cfg: dict) -> dict:
    """ファイルの入出力は呼出側で行う。本文・数値・出典・照合結果を1オブジェクトにまとめる。"""
    check_pdf(data)
    opts = {key: cfg.get(key, default) for key, default in OPTIONS.items()}
    entity = {
        "code": str(issuer["code"]), "name": issuer["name"],
        "aliases": list(issuer.get("aliases") or []),
        "fiscal_end_month": issuer.get("fiscal_end_month"),
    }
    ref = dict(item, sha256=digest(data), bytes=len(data), extractor=signature(cfg))
    profile = load_profile(ref["sha256"], entity["code"])
    ref["published_on"] = profile["as_of"] if profile else item.get("published_on")
    if profile:
        ref["presentation_title"] = profile["title"]
    pages, sources, facts, entities, problems = [], [], [], [], []
    with pdfium.PdfDocument(data) as pdf:
        ref["page_count"] = len(pdf)
        if not len(pdf):
            raise ValueError("空のPDFです")
        if profile and len(profile["pages"]) != len(pdf):
            raise ValueError("照合用のプロファイルと原本のページ数が異なります")
        layout = None
        try:
            try:
                layout = pdfplumber.open(io.BytesIO(data))
                if len(layout.pages) != len(pdf):
                    raise ValueError("PDFiumとPDFMinerのページ数が異なります")
            except Exception as exc:
                if layout:
                    layout.close()
                    layout = None
                problems.append(f"座標抽出を省略しPDFiumで処理　{str(exc)[:180]}")
            for idx in range(len(pdf)):
                n, warnings = idx + 1, []
                page = pdf[idx]
                ll = layout.pages[idx] if layout is not None else None
                try:
                    text, method, pp, boxes = text_and_tables(page, n, ll, opts, warnings, bool(profile))
                    context, refs, vals, names = analyse_page(
                        ref, entity, n, page, pp, boxes, text, profile, opts, warnings, raster)
                    review = ((weak(text) and not profile) or method in ("ocr", "image_only")
                              or bool(warnings) or any(s["review_required"] for s in refs))
                    pages.append(dict(page=n, **context, text=text, method=method,
                                      size_pt=list(page.get_size()), needs_review=review,
                                      warnings=warnings))
                    sources.extend(refs)
                    facts.extend(vals)
                    entities.extend(names)
                    problems.extend(f"p.{n}　{w}" for w in warnings)
                finally:
                    if ll is not None:
                        ll.close()
                    page.close()
        finally:
            if layout is not None:
                layout.close()
    return assemble(entity, ref, pages, sources, facts, entities, problems, bool(profile), opts)
