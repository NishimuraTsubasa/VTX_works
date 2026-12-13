"""企業一覧の読込専用。Companies の値を検証し、許可リストを一括で返す。

会社名、公式URL、Approved の確認は呼び出し側で行う。
計算式を評価せず、外部ファイルやハイパーリンクの参照先は開かない。
"""
from __future__ import annotations

from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from lxml import etree as ET

from id_bridge import normalize_isin


FIELDS = ("ISIN", "Name", "Results_URL", "IR_URL", "Website", "Approved", "Code")
_CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
_LIMIT = 64 * 1024 * 1024


def _part(book: ZipFile, name: str):
    if book.getinfo(name).file_size > _LIMIT:
        raise ValueError("入力ブックのシートが大きすぎます。必要な列だけを雛形に値貼り付けしてください")
    parser = ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    root = ET.fromstring(book.read(name), parser=parser)
    if root.getroottree().docinfo.doctype:
        raise ValueError("外部定義のあるブックは使えません")
    return root


def _companies(book: ZipFile):
    """関係IDをたどる。先頭に移動した記入例や他社の作業シートは参照しない。"""
    names = set(book.namelist())
    if len(names) != len(book.infolist()):
        raise ValueError("入力ブックに同名の構成ファイルが複数あります")
    info = _part(book, "xl/workbook.xml")
    if info.find("{*}externalReferences") is not None or any(
        name.lower().startswith(("xl/externallinks/", "xl/vbaproject.")) for name in names
    ):
        raise ValueError("外部ブック参照やマクロを含まない .xlsx を使用してください")
    selected = [s for s in info.findall("{*}sheets/{*}sheet") if s.get("name") == "Companies"]
    if len(selected) != 1 or selected[0].get("state", "visible") != "visible":
        raise ValueError("表示されている Companies シートが1枚必要です")
    rid = next((value for name, value in selected[0].items() if name.endswith("}id")), "")
    rels = _part(book, "xl/_rels/workbook.xml.rels")
    match = [r for r in rels if rid and r.get("Id") == rid]
    if (len(match) != 1 or match[0].get("TargetMode", "Internal") != "Internal"
            or not match[0].get("Type", "").endswith("/worksheet")):
        raise ValueError("通常の Companies ワークシートを指定してください")
    target = match[0].get("Target", "")
    if not re.fullmatch(r"(?:/xl/)?worksheets/sheet[0-9]+\.xml", target):
        raise ValueError("Companies シートの参照先が不正です")
    sheet = _part(book, "xl/worksheets/" + target.split("/")[-1])
    data = sheet.find("{*}sheetData")
    if data is None or sheet.find("{*}mergeCells") is not None:
        raise ValueError("Companies シートはセルを結合せずに使用してください")
    if sheet.find(".//{*}f") is not None:
        raise ValueError("Companies シートには数式を使えません。値貼り付けしてください")
    strings = []
    if "xl/sharedStrings.xml" in names:
        strings = [_rich_text(s) for s in _part(book, "xl/sharedStrings.xml").findall("{*}si")]
    return data, strings


def _rich_text(node) -> str:
    # Excelのふりがな（rPh）の文字列は企業名に混ぜない。
    return (node.findtext("{*}t") or "") + "".join(
        r.text or "" for r in node.findall("{*}r/{*}t")
    )


def _value(cell, strings: list[str]) -> str:
    kind = cell.get("t", "n")
    if kind == "inlineStr":
        node = cell.find("{*}is")
        return _rich_text(node).strip() if node is not None else ""
    value = (cell.findtext("{*}v") or "").strip()
    if kind == "s":
        if not re.fullmatch("[0-9]{1,9}", value) or int(value) >= len(strings):
            raise ValueError(f"Companies {cell.get('r')} の文字列を読み込めません")
        return strings[int(value)].strip()
    if kind not in ("str", "n"):
        raise ValueError(f"Companies {cell.get('r')} を文字列で入力してください")
    return value


def _read(book: ZipFile) -> tuple[list[str], dict[str, dict[str, str]]]:
    data, strings = _companies(book)
    headers = {}
    rows = {}
    previous = 0
    for row in data.findall("{*}row"):
        position = row.get("r", "")
        if not re.fullmatch("[1-9][0-9]{0,6}", position) or not previous < int(position) <= 1048576:
            raise ValueError("Companies シートに不正な行番号があります")
        previous = n = int(position)
        seen, values = set(), {}
        for cell in row.findall("{*}c"):
            addr = _CELL.fullmatch(cell.get("r", ""))
            if not addr or addr[2] != position or addr[1] in seen:
                raise ValueError(f"Companies {n}行のセル番地が不正です")
            col = addr[1]
            seen.add(col)
            value = _value(cell, strings)
            if not value:
                continue
            if n == 1:
                if value not in FIELDS or value in headers.values():
                    raise ValueError(f"Companies {col}1 の列名が未対応か重複しています。雛形の列名をお使いください")
                headers[col] = value
            else:
                if col not in headers:
                    raise ValueError(f"Companies {col}{n} の列に見出しがありません")
                values[headers[col]] = value
        if headers.get("A") != "ISIN" or headers.get("B") != "Name":
            raise ValueError("Companies の A1 は ISIN、B1 は Name にしてください")
        if n == 1 or not values:
            continue
        if not values.get("ISIN"):
            raise ValueError(f"Companies {n}行の ISIN が空欄です")
        try:
            key = normalize_isin(values["ISIN"])
        except ValueError as exc:
            raise ValueError(f"Companies {n}行　{exc}") from exc
        if key in rows:
            raise ValueError(f"Companies {n}行の ISIN が重複しています　{key}")
        values["ISIN"] = key
        rows[key] = values
    if not headers:
        raise ValueError("Companies シートに列見出しがありません")
    return list(rows), rows


def workbook(path: Path) -> tuple[list[str], dict[str, dict[str, str]]]:
    """記載順のISINリストと、ISINをキーにした入力行を返す。エラー時は全体を中止する。"""
    path = Path(path)
    if path.suffix.lower() != ".xlsx":
        raise ValueError("企業一覧には .xlsx を使用してください")
    if not path.is_file():
        raise ValueError(f"企業一覧が見つかりません　{path}")
    try:
        with ZipFile(path) as book:
            return _read(book)
    except (ET.XMLSyntaxError, KeyError, BadZipFile, RuntimeError, EOFError, OSError) as exc:
        raise ValueError("企業一覧を読み込めません。標準の .xlsx 形式で保存し、閉じてから再実行してください") from exc
