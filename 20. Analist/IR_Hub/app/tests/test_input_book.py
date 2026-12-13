"""入力シートの試験。作業中の企業一覧に触れず、最小限のXMLで読み取りを検証する。"""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from input_book import workbook


class CompaniesBook(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "Companies.xlsx"

    def prepare(self, data="", extra="", title="Companies", attr="", refs="",
                target="worksheets/sheet2.xml", mode="", prefix=""):
        ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        meta = f'''<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets>
            <sheet name="記入例" sheetId="1" r:id="guide"/>
            <sheet name="{title}" sheetId="2" r:id="actual" {attr}/>
            </sheets>{refs}</workbook>'''
        links = f'''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
            <Relationship Id="guide" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/>
            <Relationship Id="actual" Type="{rel}/worksheet" Target="{target}" {mode}/>
            </Relationships>'''
        headers = f'''<row r="1"><c r="A1" t="str"><v>ISIN</v></c>
            <c r="B1" t="str"><v>Name</v></c>{extra}</row>'''
        with ZipFile(self.file, "w") as b:
            b.writestr("xl/workbook.xml", meta)
            b.writestr("xl/_rels/workbook.xml.rels", links)
            b.writestr("xl/sharedStrings.xml", f'<sst xmlns="{ns}"><si><t>005930</t></si></sst>')
            b.writestr("xl/worksheets/sheet1.xml",
                f'<worksheet xmlns="{ns}"><sheetData>{headers}{self.isin_row(2)}</sheetData></worksheet>')
            b.writestr("xl/worksheets/sheet2.xml",
                f'{prefix}<worksheet xmlns="{ns}"><sheetData>{headers}{data}</sheetData></worksheet>')

    @staticmethod
    def isin_row(n, key="JP3476480003", extra=""):
        return f'<row r="{n}"><c r="A{n}" t="str"><v>{key}</v></c>{extra}</row>'

    def test_scope(self):
        self.prepare('<row r="4"><c r="A4" s="1"/></row>')
        self.assertEqual(workbook(self.file), ([], {}))
        self.prepare(self.isin_row(2, "us67066g1040"))
        self.assertEqual(workbook(self.file),
                         (["US67066G1040"], {"US67066G1040": {"ISIN":"US67066G1040"}}))

    def test_held_listing_normalized_and_ordered(self):
        headers = '<c r="C1" t="str"><v>Code</v></c><c r="D1" t="str"><v>Approved</v></c>'
        row = self.isin_row(2, " KR7005930003 ", '''
            <c r="B2" t="inlineStr"><is><r><t>韓国</t></r><r><t>電子</t></r>
             <rPh sb="0" eb="2"><t>カンコク</t></rPh></is></c>
            <c r="C2" t="s"><v>0</v></c><c r="D2" t="str"><v>no</v></c>''')
        self.prepare(row + self.isin_row(7, "ＪＰ3476480003"), headers, target="/xl/worksheets/sheet2.xml")
        keys, rows = workbook(self.file)
        self.assertEqual(keys, ["KR7005930003", "JP3476480003"])
        self.assertEqual(rows[keys[0]], {"Name":"韓国電子", "Code":"005930", "Approved":"no", "ISIN":keys[0]})

    def test_reject_bad_keys(self):
        for data in [self.isin_row(2) + self.isin_row(3, "jp3476480003"),
                     self.isin_row(2, "JP3476480007"), self.isin_row(2, "8750"),
                     '<row r="3"><c r="B3" t="str"><v>会社</v></c></row>']:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.prepare(data)
                workbook(self.file)

    def test_ambiguous_structure(self):
        for kw in [{"title":"Other"}, {"attr":'state="hidden"'},
                   {"extra":'<c r="C1" t="str"><v>Name</v></c>'},
                   {"extra":'<c r="C1" t="str"><v>ISIN2</v></c>'},
                   {"data":self.isin_row(3,extra='<c r="D3" t="str"><v>yes</v></c>')},
                   {"data":self.isin_row(3,extra='<c r="A3" t="str"><v>new</v></c>')},
                   {"data":self.isin_row(3,extra='<c r="B2" t="str"><v>bad</v></c>')}]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.prepare(**kw)
                workbook(self.file)

    def test_reject_cached_formula_and_errors(self):
        for cell in ['<c r="B2" t="str"><f>LOWER(A2)</f><v>ABC</v></c>',
                     '<c r="B2" t="e"><v>#REF!</v></c>',
                     '<c r="B2" t="s"><v>-1</v></c>']:
            with self.subTest(cell=cell), self.assertRaises(ValueError):
                self.prepare(self.isin_row(2,extra=cell))
                workbook(self.file)

    def test_reject_external_reference(self):
        for kw in [{"refs":"<externalReferences/>"}, {"mode":'TargetMode="External"'},
                   {"target":"https://example.org/worksheet.xml"}, {"prefix":"<!DOCTYPE worksheet>"}]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.prepare(**kw)
                workbook(self.file)

    def test_reject_missing_and_broken_workbook(self):
        with self.assertRaises(ValueError):
            workbook(self.file)
        self.file.write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            workbook(self.file)
        with self.assertRaises(ValueError):
            workbook(self.file.with_suffix(".xlsm"))


if __name__ == "__main__":
    unittest.main()
