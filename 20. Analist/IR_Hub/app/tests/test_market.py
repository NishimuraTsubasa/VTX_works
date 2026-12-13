"""実ファイルへの書き出し、履歴選択と企業数による表の伸縮を確認。"""
from datetime import date
from pathlib import Path
import sys,tempfile,unittest
from zipfile import ZipFile
from lxml import etree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import market
from sheetkit import X,read_table
COMPANY=['JP1234','1234','テスト会社','製造業',3,'日本基準','1件','JPY']
ROW=['JP1234','1234','テスト会社','NET_PARENT','親会社帰属利益',25,'百万円','JPY','2025-03-31','FY',
     '2024-04-01','2025-03-31','実績','連結','全社','日本基準','2025-05-10','当初','採用',
     '親会社株主に帰属する当期純利益','決算短信',1,'https://ir.example.org/sample.pdf','']
TODAY=date(2026,6,1)

def edited(**fields):
    r=ROW.copy()
    for col,val in fields.items():r[int(col[1:])]=val
    return r

class Comparison(unittest.TestCase):
    def value(self,rows,cutoff=TODAY):
        year,lead,series,season=market.snapshot(rows,[COMPANY],cutoff)
        return series(lead[0],'NET_PARENT')[-1]

    def test_edition(self):
        rows=[ROW,edited(c5=18,c16='2026-05-10',c17='遡及')]
        self.assertEqual(self.value(rows),(18,'2026-05-10',1))
        self.assertEqual(self.value(rows,date(2026,5,9)),(25,'2025-05-10',1))
        self.assertEqual(self.value(rows+[rows[1]]),('重複','2026-05-10',2))

    def test_scope(self):
        bad=[edited(**{k:v,'c5':999}) for k,v in [('c6','億円'),('c7','USD'),('c9','Q3_YTD'),
             ('c10',''),('c11','2025-02-28'),('c12','会社予想'),('c13','単体'),('c14','事業A'),
             ('c15','IFRS'),('c18','要確認')]]
        self.assertEqual(self.value([ROW,*bad]),(25,'2025-05-10',1))
        self.assertEqual(self.value(bad),('—','',0))
        self.assertEqual(market.delta(0,20),(20,'n.a.'))

    def test_export_and_resize(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)/'summary.xlsx'
            rows=[ROW,edited(c20='=4+1',c5=0,c10='',c3='TOTAL_ASSETS',c4='総資産')]
            for n in (1,2,20,23):
                co=[COMPANY]+[[f'JP{i}',str(i),str(i),*COMPANY[3:]] for i in range(1,n)]
                market.write(f,rows,co,TODAY)
                market._validate(f,rows,co)
                self.assertEqual(read_table(f,3),rows)
                with ZipFile(f) as z:
                    peer=ET.fromstring(z.read('xl/worksheets/sheet2.xml'))
                    annual=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
                    self.assertEqual(annual.find(f'.//{X}c[@r="F13"]/{X}v').text,'0')
                    last=9+n
                    self.assertIn('$C'+str(last),peer.find(f'.//{X}c[@r="D{last}"]/{X}f').text)
                    self.assertIsNone(peer.find(f'.//{X}c[@r="D{last+1}"]/{X}f'))
                    self.assertEqual(peer.find(f'.//{X}c[@r="F10"]/{X}v').text,'25')

    def test_half_year_only(self):
        row=edited(c9='H1_YTD',c11='2024-09-30',c16='2024-11-01')
        year,lead,series,season=market.snapshot([row],[COMPANY],TODAY)
        self.assertEqual((year,season),(2025,'H1_YTD'))
        self.assertEqual(series(lead[0],'NET_PARENT')[-1],(25,'2024-11-01',1))
        self.assertEqual(market.snapshot([row,ROW],[COMPANY],TODAY)[3],'FY')

    def test_no_rows(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'empty.xlsx'
            market.write(f,[],[COMPANY],TODAY)
            market._validate(f,[],[COMPANY])
