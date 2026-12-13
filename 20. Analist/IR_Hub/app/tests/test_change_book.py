"""参照用 Excel。外部通信、Windows、インストール済みのExcelを必要としない。"""
from io import BytesIO
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import unquote
from zipfile import ZipFile

from lxml import etree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import change_book as cb

STAMP = "2026-12-14 10:01:23"
ISIN = "XSDEMO000012"
BASE = "Research/" + ISIN + "/"
DOC = dict(isin=ISIN, company="架空精機", change="改訂", title="中間決算 質疑応答",
           period="2026年12月期", category="決算説明会", at=STAMP, analysis="要再分析",
           id="abc987123456", published_on="2026-11-12", url="https://ir.example.org/d.pdf?x=5&y=6",
           pdf=BASE+"PDF/IR_説明 1.pdf", old_pdf=BASE+"PDF/IR_説明前.pdf",
           json=BASE+"JSON/IR_説明 1.json", txt=BASE+"TXT/IR_説明 1.txt")
CHECK = dict(isin=ISIN, company=DOC["company"], status="更新あり", reason="", new=0,
             revised=1, unchanged=3)


def read_book(latest=(), history=(), checks=()):
    with ZipFile(BytesIO(cb.build(list(latest), list(history), list(checks), STAMP))) as z:
        assert z.testzip() is None
        return {k: ET.fromstring(z.read(k)) for k in z.namelist()}


def cell(sheet, ref):
    return sheet.find(f".//{{*}}c[@r='{ref}']")


def value(sheet, ref):
    return "".join(cell(sheet, ref).itertext())


class ChangeBook(unittest.TestCase):
    def test_empty(self):
        book = read_book()
        self.assertEqual([s.get("name") for s in book["xl/workbook.xml"].findall(".//{*}sheet")],
                         ["今回の更新", "更新履歴", "収集状況"])
        for i in [1, 2, 3]:
            sheet = book[f"xl/worksheets/sheet{i}.xml"]
            self.assertIn("ありません", value(sheet, "B5"))
            self.assertEqual(sheet.find(".//{*}pane").get("topLeftCell"), "C7")
            self.assertIsNone(sheet.find("{*}hyperlinks"))
            self.assertIsNone(cell(sheet, "B7"))

    def test_new_revised_and_links(self):
        other = dict(DOC, change="新着", analysis="未分析", old_pdf="", id="000123456789", published_on="")
        book = read_book([DOC], [DOC, other], [CHECK])
        first, hist, checks = [book[f"xl/worksheets/sheet{i}.xml"] for i in [1, 2, 3]]
        self.assertIn("改訂 1 件", value(first, "B5"))
        self.assertEqual(value(first, "D7"), "要再分析")
        self.assertEqual(value(first, "K7"), ISIN)
        self.assertEqual(value(hist, "D8"), "未分析")
        self.assertEqual(value(hist, "P8"), "000123456789")
        self.assertEqual(value(hist, "N8"), "")
        self.assertEqual(value(checks, "E7"), "0")
        self.assertEqual(value(checks, "G7"), "3")
        self.assertIsNone(cell(checks, "G7").get("t"))
        self.assertEqual(float(value(first, "N7")), 46338)
        self.assertAlmostEqual(float(value(first, "O7")), 46370 + 36083 / 86400)
        self.assertEqual(value(first, "E3"), value(first, "O7"))
        rels = book["xl/worksheets/_rels/sheet2.xml.rels"]
        targets = {rel.get("Id"): unquote(rel.get("Target")) for rel in rels}
        links = {h.get("ref"): targets[h.get("{"+cb.REL+"}id")] for h in hist.find("{*}hyperlinks")}
        self.assertEqual(links["G7"], DOC["old_pdf"])
        self.assertEqual(links["F7"], DOC["pdf"])
        self.assertEqual(links["H7"], DOC["txt"])
        self.assertEqual(links["I7"], DOC["json"])
        self.assertNotIn("G8", links)
        self.assertEqual(links["J7"], DOC["url"])

    def test_history_expands_beyond_first_pair(self):
        hist = [dict(DOC, id=f"{i:012d}") for i in range(121)]
        book = read_book([], hist, [])
        sheet = book["xl/worksheets/sheet2.xml"]
        self.assertEqual(value(sheet, "P127"), "000000000120")
        self.assertEqual(sheet.find("{*}autoFilter").get("ref"), "B6:P127")
        self.assertEqual(sheet.find("{*}conditionalFormatting").get("sqref"), "C7:C127")
        self.assertEqual(len(sheet.find("{*}hyperlinks")), len(hist) * 5)
        self.assertIsNone(cell(book["xl/worksheets/sheet1.xml"], "P7"))

    def test_external_text_kept_inert(self):
        forged = dict(DOC, company="=1+9", title="</c>\x00<f>1+1</f>",
                      pdf=BASE+"PDF/../a.pdf", txt=BASE+"TXT/a.%54xt",
                      json="//server/file.json", url="file:///a.pdf", old_pdf=BASE+"PDF/a.cmd")
        book = read_book([forged])
        sheet = book["xl/worksheets/sheet1.xml"]
        self.assertEqual(value(sheet, "B7"), "=1+9")
        self.assertEqual(cell(sheet, "B7").get("t"), "inlineStr")
        self.assertEqual(value(sheet, "E7"), "</c><f>1+1</f>")
        self.assertIsNone(sheet.find(".//{*}f"))
        self.assertIsNone(sheet.find("{*}hyperlinks"))

    def test_excel_link_limit_keeps_paths_visible(self):
        with patch.object(cb, "MAX_LINKS", 1):
            sheet = read_book([DOC])["xl/worksheets/sheet1.xml"]
        self.assertEqual(len(sheet.find("{*}hyperlinks")), 1)
        self.assertEqual(value(sheet, "G7"), DOC["old_pdf"])
        self.assertEqual(value(sheet, "J7"), DOC["url"])


if __name__ == "__main__":
    unittest.main()
