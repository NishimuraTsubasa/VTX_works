"""収集記録から参照用の更新一覧を作る。Excel 本体は不要。

assets/updates_template.xlsx の書式を使い、6 行目の見出しの下に明細を入れる。
実行中に外部ブックを開いたり、資料名を数式として評価したりしない。
"""
from __future__ import annotations

import datetime as dt
import io
import math
from pathlib import Path
import re
import unicodedata
from urllib.parse import quote, urlsplit, urlunsplit
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree as ET


TEMPLATE = Path(__file__).with_name("assets") / "updates_template.xlsx"
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
X = "{" + NS + "}"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
JST = dt.timezone(dt.timedelta(hours=9))
EPOCH = dt.datetime(1899, 12, 30)
FIRST = 7
MAX_LINKS = 65_530
EVENT_FIELDS = ("company", "change", "analysis", "title", "pdf", "old_pdf", "txt",
                "json", "url", "isin", "period", "category", "published_on", "at", "id")
CHECK_FIELDS = ("company", "status", "reason", "new", "revised", "unchanged", "isin")
LABELS = {"pdf": "PDF", "old_pdf": "旧PDF", "txt": "TXT", "json": "JSON", "url": "公式"}
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_EXCEL_ESCAPE = re.compile(r"_(?=[xX][0-9A-Fa-f]{4}_)")


def _plain(value):
    text = "" if value is None else str(value)
    text = _BAD.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    # Excel の 1 セルは UTF-16 で最大 32,767 単位。元の説明は管理記録に残る。
    if len(text) > 16_383:
        raw = text.encode("utf-16-le")
        if len(raw) > 65_534:
            text = raw[:65_532].decode("utf-16-le", "ignore") + "…"
    return text


def _serial(value):
    """日付・時刻を並べ替え可能な Excel 値へ変換。未確認の公表日は空欄。"""
    if not value:
        return None
    try:
        when = dt.datetime.fromisoformat(str(value).strip())
        if when.tzinfo is not None:
            when = when.astimezone(JST).replace(tzinfo=None)
        if when.year >= 1900:
            serial = (when - EPOCH).total_seconds() / 86_400
            return serial - int(when < dt.datetime(1900, 3, 1))
    except (ValueError, OverflowError):
        pass
    return _plain(value)


def _put(cell, value):
    # 未知の文字列は、先頭が =、+、-、@ などの場合も必ず文字列で書き込む。
    cell[:] = []
    cell.attrib.pop("t", None)
    if value is None or value == "":
        return
    if type(value) in (int, float) and math.isfinite(value):
        ET.SubElement(cell, X + "v").text = str(value)
        return
    cell.set("t", "inlineStr")
    t = ET.SubElement(ET.SubElement(cell, X + "is"), X + "t")
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t.text = _EXCEL_ESCAPE.sub("_x005F_", _plain(value))


def _target(field, path, isin):
    """公式HTTPSまたは同じ銘柄の所定ファイルだけをリンクにする。"""
    if not path or path != _plain(path) or "\\" in path or any(ord(c) < 32 for c in path):
        return ""
    if field == "url":
        try:
            uri = urlsplit(path)
            if (uri.scheme != "https" or not uri.hostname or uri.username is not None
                    or uri.port not in (443, None) or any(c.isspace() for c in uri.netloc)):
                return ""
            host = uri.hostname.encode("idna").decode("ascii")
            if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
                return ""
            target = urlunsplit(("https", host, quote(uri.path, safe="/%:@-._~!$&'()*+,;="),
                                 quote(uri.query, safe="=&?/%:@-._~!$'()*+,;"), ""))
        except (ValueError, UnicodeError):
            return ""
    else:
        ext = "pdf" if field == "old_pdf" else field
        parts = path.split("/")
        if (len(parts) != 4 or parts[:3] != ["Research", isin, ext.upper()]
                or not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin)
                or not parts[3].lower().endswith("." + ext)
                or parts[3].startswith((".", " ")) or re.search(r'[:*?"<>|%#]', parts[3])):
            return ""
        target = quote(path, safe="/")
    return target if len(target) <= 2048 else ""


def _height(values, widths):
    lines = 1
    for field, width in widths.items():
        text = values.get(field)
        if not text:
            continue
        size = 0
        for part in text.split("\n"):
            units = sum(2 if unicodedata.east_asian_width(c) in "WFA" else 1 for c in part)
            size += max(1, math.ceil(units / max(1, (width - 1) * 0.93)))
        lines = max(lines, size)
    return 14 if lines == 1 else min(408, 15 * lines + 2)


def _fill_rows(writer, records, fields, widths, styles, links):
    # 明細を1行ずつ圧縮し、全履歴に相当するXMLツリーをメモリに展開しない。
    for n, record in enumerate(records, FIRST):
        values = {}
        for field in fields:
            raw = record.get(field)
            if field in ("published_on", "at"):
                values[field] = _serial(raw)
            elif field in ("new", "revised", "unchanged"):
                values[field] = raw if type(raw) is int and raw >= 0 else None
            else:
                values[field] = _plain(raw)
        row = ET.Element(X + "row", nsmap={"x": NS}, r=str(n),
                         ht=str(_height(values, widths)), customHeight="1")
        for j, (field, style) in enumerate(zip(fields, styles[(n - FIRST) % 2])):
            ref = chr(ord("B") + j) + str(n)
            value = values[field]
            if field in LABELS:
                target = _target(field, value, values["isin"])
                if not target:
                    value = ""
                elif len(links) < MAX_LINKS:
                    links.append((ref, target))
                    value = LABELS[field]
                else:
                    # 超過分はExcelのリンク数制限に従い、パスを文字列として保持。
                    style = styles[(n - FIRST) % 2][0]
            cell = ET.SubElement(row, X + "c", r=ref, s=style)
            _put(cell, value)
        writer.write(row)


def _sheet(out, part, raw, index, records, stamp):
    if len(records) > 1_048_576 - FIRST + 1:
        raise ValueError("更新履歴がExcelの行数上限を超えています。履歴を確認してください。")
    events = index != 3
    fields = EVENT_FIELDS if events else CHECK_FIELDS
    last = "P" if events else "H"
    end = max(FIRST, FIRST - 1 + len(records))
    tree = ET.fromstring(raw, ET.XMLParser(resolve_entities=False, no_network=True))
    data = tree.find(X + "sheetData")
    head = data.find(X + "row[@r='6']")
    if len(head) != len(fields):
        raise ValueError("更新一覧の雛形の列数が異なります")
    if events:
        count = sum(r.get("change") == "新着" for r in records)
        revs = sum(r.get("change") == "改訂" for r in records)
        empty = "取得した新着・改訂はありません" if index == 1 else "保存した更新履歴はありません"
        info = f"新着 {count:,} 件　改訂 {revs:,} 件" if records else empty
    else:
        info = f"対象 {len(records):,} 銘柄" if records else "対象の銘柄がありません"
    _put(data.find(".//" + X + "c[@r='B5']"), info)
    when_cell = "E3" if events else "D3"
    _put(data.find(".//" + X + f"c[@r='{when_cell}']"), _serial(stamp))
    # 会社名を残したまま右へスクロールできるよう、行見出しも固定。
    pane = tree.find(".//" + X + "pane")
    pane.attrib.update({"xSplit": "2", "topLeftCell": "C7", "activePane": "bottomRight"})
    styles = []
    for n in (FIRST, FIRST + 1):
        model = data.find(X + f"row[@r='{n}']")
        styles.append([c.get("s", "0") for c in model])
        if len(styles[-1]) != len(fields):
            raise ValueError("更新一覧の雛形の明細行が異なります")
        data.remove(model)
    sizes = {}
    for column in tree.findall(X + "cols/" + X + "col"):
        for n in range(int(column.get("min")), int(column.get("max")) + 1):
            sizes[n] = float(column.get("width"))
    wrap = {"company", "title", "period", "category", "reason", "status"}
    widths = {field: sizes[j] for j, field in enumerate(fields, 2) if field in wrap}
    for cf in tree.findall(X + "conditionalFormatting"):
        col = cf.get("sqref")[0]
        cf.set("sqref", f"{col}{FIRST}:{col}{end}")
    links = []
    with out.open(part, "w") as stream, ET.xmlfile(stream, encoding="UTF-8") as w:
        w.write_declaration()
        with w.element(tree.tag, nsmap={"x": NS, "r": REL}):
            for node in tree:
                if node is data:
                    with w.element(X + "sheetData"):
                        for header in data:
                            w.write(header)
                        _fill_rows(w, records, fields, widths, styles, links)
                    w.write(ET.Element(X + "autoFilter", ref=f"B6:{last}{end}"))
                else:
                    if node.tag == X + "pageMargins" and links:
                        with w.element(X + "hyperlinks"):
                            for i, (ref, _) in enumerate(links, 1):
                                with w.element(X + "hyperlink", {"ref": ref, "{" + REL + "}id": f"rId{i}"}):
                                    pass
                    w.write(node)
    if links:
        relpath = part.replace("worksheets/", "worksheets/_rels/") + ".rels"
        with out.open(relpath, "w") as stream, ET.xmlfile(stream, encoding="UTF-8") as w:
            w.write_declaration()
            with w.element("Relationships", nsmap={None: PKG}):
                for i, (_, target) in enumerate(links, 1):
                    with w.element("Relationship", Id=f"rId{i}", Type=REL + "/hyperlink",
                                   Target=target, TargetMode="External"):
                        pass


def build(latest: list[dict], history: list[dict], checks: list[dict], stamp: str) -> bytes:
    """最新の差分・新しい順の履歴・各銘柄の収集結果を1冊にまとめて返す。"""
    result = io.BytesIO()
    with ZipFile(TEMPLATE) as source, ZipFile(result, "w", ZIP_DEFLATED) as out:
        for part in source.namelist():
            match = re.fullmatch(r"xl/worksheets/sheet([123])\.xml", part)
            if match:
                i = int(match[1])
                _sheet(out, part, source.read(part), i, (latest, history, checks)[i - 1], stamp)
            else:
                out.writestr(part, source.read(part))
    return result.getvalue()
