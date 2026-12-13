"""公開IRの文字層をページ単位で読む。原文は残し、検索用の選別は別の工程で行う。"""
from __future__ import annotations

from collections import Counter
import io
import math
import os
import re
import shutil
import subprocess
from contextlib import ExitStack
from statistics import median
import unicodedata

import pdfplumber
import pypdfium2 as pdfium

from source import check_pdf


def _clean(text):
    # 改行位置・全半角・句読点は維持。不可視の制御文字は検索を妨げない形にする。
    text = (text or '').replace('J\x02ICS', 'J-ICS').replace('\ufeff', '').replace('\u200b', '')
    return '\n'.join(re.sub(r'[\x00-\x08\x0e-\x1f\x7f]', ' ', line).strip()
                     for line in text.splitlines()).strip()


def _quality(text):
    compact = ''.join(text.split())
    if not compact:
        return -1
    bad = compact.count('\ufffd') + compact.count('(cid:') * 5
    bad += sum(1 for c in compact if unicodedata.category(c) in ('Co', 'Cs'))
    if bad > len(compact) * .01:
        return 0
    if len(compact) < 24 or sum(ch.isalpha() for ch in compact) < 8:
        return 1
    return 2


def _rows(layer, box):
    """PDFiumのテキスト範囲を、横に並んだ複数の断片を持つ行に束ねる。"""
    n = layer.count_rects()
    if not 8 <= n <= 9500:
        return []
    x0, y0, x1, y1 = box
    rects = []
    for i in range(n):
        a, b, c, d = layer.get_rect(i)
        if a < c and b < d and x0 <= (a+c)*.5 <= x1 and y0 <= (b+d)*.5 <= y1:
            rects.append((a, b, c, d))
    if not rects:
        return []
    tolerance = min((y1-y0)*.02, max(1, .48 * median(d-b for _, b, _, d in rects)))
    rows = []
    for rect in sorted(rects, key=lambda r: -(r[1]+r[3])):
        y = (rect[1]+rect[3])*.5
        if not rows or prev-y > tolerance:
            rows.append([])
            prev = y
        rows[-1].append(rect)
    return rows


def _gutter(rows, box):
    """両側に十分な幅の文章が複数行ある連続区間だけを二段組みとみなす。"""
    x0, y0, x1, y1 = box
    width = x1-x0
    best = None
    for fraction in (.5, .46, .54, .42, .58, .38, .62):
        x = x0 + fraction * width
        gap = width * .012
        start = left = right = 0
        for i in range(len(rows)+1):
            if i == len(rows) or any(a < x+gap and c > x-gap for a,b,c,d in rows[i]):
                score = min(left,right)
                if score >= 4 and (not best or score > best[0]):
                    best = score, x, start, i
                start = i+1
                left = right = 0
                continue
            for is_left in (True,False):
                side = [r for r in rows[i] if (r[2] <= x) == is_left]
                if side and max(r[2] for r in side)-min(r[0] for r in side) >= .165 * width:
                    if is_left:
                        left += 1
                    else:
                        right += 1
    if not best:
        return None
    _, x, first, stop = best
    band = rows[first:stop]
    # 水平方向で重なる複数行を確認する。上下で単にインデントが異なる場合は除外。
    if sum(any(r[2] <= x for r in line) and any(r[0] >= x for r in line) for line in band) < 3:
        return None
    top = max(r[3] for line in band for r in line)
    bottom = min(r[1] for line in band for r in line)
    above = min((r[1] for line in rows[:first] for r in line), default=y1)
    below = max((r[3] for line in rows[stop:] for r in line), default=y0)
    if above < top or below > bottom:
        return None
    return x, (bottom+below)*.5 if stop < len(rows) else y0, (top+above)*.5 if first else y1


def _columns(layer, box, original):
    """段組みを読み順に並べる。文字の増減が生じたら元の読み順を採用。"""
    rows = _rows(layer, box)
    gutter = _gutter(rows, box)
    if not gutter:
        return original
    x0,y0,x1,y1 = box
    x,lo,hi = gutter
    def read(*r):
        return _clean(layer.get_text_bounded(*r,errors='replace'))
    parts = [read(x0,lo,x,hi), read(x,lo,x1,hi)]
    # 金額列・グラフの目盛を独立した文章として読み替えない。
    if sum(len(v) for v in parts) < .45 * len(original):
        return original
    for part in parts:
        if sum(c.isalpha() for c in part) < .52 * len(part):
            return original
        if sum(sum(c.isalpha() for c in line) >= 12 for line in part.splitlines()) < 3:
            return original
    if sum(unicodedata.bidirectional(c) in ('AL','R') for c in original) > .5 * sum(c.isalpha() for c in original):
        parts.reverse()
    if hi < y1:
        parts.insert(0,read(x0,hi,x1,y1))
    if lo > y0:
        parts.append(read(x0,y0,x1,lo))
    combined = '\n\n'.join(p for p in parts if p)
    if Counter(''.join(combined.split())) != Counter(''.join(original.split())):
        return original
    return combined


def _scale(width,height):
    if min(width,height) <= 0 or not math.isfinite(width*height) or width*height < 1:
        raise ValueError('PDFページの大きさを確認してください')
    # 最大辺・総画素数・倍率をすべて制限する。画像はOCRの間だけメモリ内に置く。
    return min(250/72, math.sqrt(11_990_000/(width*height)), 4799/max(width,height))


def _ocr(page,cfg):
    exe = cfg.get('tesseract_path','tesseract')
    if not shutil.which(exe):
        raise ValueError('Tesseract が見つかりません')
    langs = cfg.get('ocr_languages','jpn+eng')
    scale = _scale(*page.get_size())
    bitmap = page.render(scale=scale,draw_annots=False)
    try:
        buf=io.BytesIO()
        with bitmap.to_pil() as img:
            img.save(buf,format='PNG')
    finally:
        bitmap.close()
    proc = subprocess.run([exe,'stdin','stdout','-l',langs],input=buf.getvalue(),
                          capture_output=True,timeout=90,check=False,
                          env=dict(os.environ,OMP_THREAD_LIMIT='1'))
    if proc.returncode:
        raise ValueError('Tesseract の言語設定とインストールを確認してください')
    return _clean(proc.stdout.decode('utf-8','replace'))


def _one(page,n,plumber,cfg):
    warnings=[]
    text=''
    method='pdfium'
    count=None
    try:
        layer=page.get_textpage()
        try:
            count=layer.count_chars()
            if count > 250_000:
                return dict(page=n,text='',method='unreadable',needs_review=True,
                            warnings=['ページの文字数が処理上限を超えています'])
            text=_clean(layer.get_text_bounded(errors='replace'))
            if len(text)>=140 and count<=25000 and page.get_rotation()==0:
                try:
                    updated=_columns(layer,page.get_bbox(),text)
                    if updated!=text:
                        method='pdfium_columns'
                        text=updated
                except Exception:
                    warnings.append('段組みの判定を省略しました')
        finally:
            layer.close()
    except Exception:
        warnings.append('PDFiumで文字層を取得できませんでした')
    quality=_quality(text)
    # 通常はPDFiumの文字層のみを読む。文字化けや取得不能のときだけ別方式で再取得。
    if quality <= 0 and count != 0:
        try:
            pl=plumber()[n-1]
            try:
                crop=pl.crop(pl.cropbox or pl.bbox,strict=False)
                candidate=_clean(crop.extract_text(x_tolerance=1.5,y_tolerance=3))
            finally:
                pl.close()
            if _quality(candidate)>quality and candidate:
                text,method,quality=candidate,'pdfplumber',_quality(candidate)
        except Exception:
            warnings.append('別方式で文字層を復元できませんでした')
    if quality < 2 and cfg.get('ocr') is True:
        try:
            value=_ocr(page,cfg)
            if value and (_quality(value),len(value)) > (quality,len(text)):
                text,method,quality=value,'ocr',_quality(value)
                warnings.append('OCR文字列のため原本と照合してください')
        except (ValueError,OSError,subprocess.SubprocessError,RuntimeError) as exc:
            warnings.append('OCRを実行できませんでした　'+str(exc)[:160])
    if not text:
        method='image_only' if count==0 else 'unreadable'
        warnings.append('抽出できる文字がありません。原本で確認してください')
    elif quality==0:
        warnings.append('文字化けの可能性があります')
    elif quality==1:
        warnings.append('文字が少ないページです')
    return dict(page=n,text=text,method=method,needs_review=bool(warnings),warnings=warnings)


def extract(data:bytes,cfg:dict)->list[dict]:
    """原本の全ページを1始まりの順で返す。読めないページも番号と確認理由を残す。"""
    if len(data)>int(cfg.get('max_pdf_mb',120))*1024**2:
        raise ValueError('PDFのファイルサイズが上限を超えています')
    check_pdf(data)
    try:
        doc=pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise ValueError('PDFを開けません。破損またはパスワード保護を確認してください') from exc
    result=[]
    with doc,ExitStack() as stack:
        if not 1 <= len(doc) <= int(cfg.get('text_max_pages',1500)):
            raise ValueError('PDFのページ数が範囲外です')
        pages=None
        def plumber():
            nonlocal pages
            if pages is None:
                pages=stack.enter_context(pdfplumber.open(io.BytesIO(data))).pages
                if len(pages)!=len(doc):
                    pages=[]
            return pages
        for idx in range(len(doc)):
            try:
                page=doc[idx]
                try:
                    row=_one(page,idx+1,plumber,cfg)
                finally:
                    page.close()
            except (pdfium.PdfiumError,RuntimeError,ValueError,OSError):
                row=dict(page=idx+1,text='',method='unreadable',needs_review=True,
                         warnings=['ページを開けません。原本で確認してください'])
            result.append(row)
    return result
