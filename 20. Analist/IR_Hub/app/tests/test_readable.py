"""公開用本文、国別テンプレート、企業とURLの検索の試験。外部に接続しない。"""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json,sys,unittest
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'app'))
from brief import build
from collector import ingest, import_items, verify, migrate_items
from issuers import load_companies,listing,validate_company
from main import find_url,menu
from storage import read,content,text_content
from standard import extract_rows

class Readable(unittest.TestCase):
    def setUp(self):
        self.catalog={c['code']:c for c in load_companies(ROOT/'config/examples.json')}
        self.registry=ROOT/'config/companies.json'
        self.companies=load_companies(self.registry)

    def test_publish_page(self):
        src='USD millions\nRevenue 24,652 24,539\n-5.0%\nChanges in cash flows'
        data={'issuer':{'code':'TEST','name':'Example'},'quality':{},
              'document':{'paths':{'pdf':'PDF/FY2025/Report.pdf'},'page_count':1,'title':'Report',
              'source_url':'','fiscal_period':'FY2025'},'pages':[{'page':1,'text':src,'method':'pdfium','fact_ids':['x']}]}
        result=build(data)
        self.assertEqual(content(result).decode().count('\n')>20,True)
        self.assertEqual(result['pages'][0]['text'],src)
        self.assertNotIn('fact_ids',str(result))
        self.assertIn('===== PDF p.1 / 1 =====\n'+src,text_content(result).decode())
        self.assertEqual(extract_rows(data,self.catalog['BRK-B']),[])

    def test_txt_missing_and_move(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        co=self.catalog['005930']
        cfg=read(ROOT/'config/settings.json')
        def apply(out):
            return ingest(out,co,cfg,import_items([ROOT/'app/tests/fixture.pdf'],co,cfg,2025),log=lambda *_:None)
        out=root/'out'
        apply(out)
        file=next(out.rglob('*.txt'));source=file.read_bytes()
        file.unlink()
        with self.assertRaises(ValueError):verify(out,co,cfg)
        apply(out)
        self.assertEqual(source,file.read_bytes())
        inbound=migrate_items(out,co,cfg)
        ingest(root/'moved',co,cfg,inbound,log=lambda *_:None)
        self.assertEqual(verify(root/'moved',co,cfg)['documents'],1)
        self.assertEqual(next((root/'moved').rglob('*.txt')).read_bytes(),source)

    def test_usa(self):
        base=b'<a href="qtrly/links2ndqtr26.html">2</a><a href="2025ar/linksannual25.html">2025</a>'
        class Stub:
            def get(self,url):
                if 'annual' in url:return b'<a href="2025ar.pdf">a</a><a href="202510-k.pdf">filing</a>',{}
                return b'<a href="2ndqtr26.pdf">file</a><a href="https://example.com/2ndqtr26.pdf">other</a>',{}
        rows=listing(self.catalog['BRK-B'],base,web=Stub())
        self.assertEqual([(d['fiscal_year'],d['quarter']) for d in rows],[(2026,2),(2025,4)])
        self.assertIn('/qtrly/2ndqtr26.pdf',rows[0]['source_url'])
        self.assertTrue(all('www.berkshirehathaway.com/' in d['source_url'] for d in rows))

    def test_kr(self):
        raw=b'<a href="https://images.samsung.com/2026_con_quarter02_all.pdf">Q2</a><a href="https://images.samsung.com/2026_sep_quarter02_all.pdf">Q2</a>'
        rows=listing(self.catalog['005930'],raw)
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['fiscal_year'],rows[0]['quarter']),(2026,2))

    def test_english_fy(self):
        company=validate_company({'name':'Example Inc.','code':'XYZ','issuer_id':'USXYZ','accounting':'US GAAP',
                'source':{'type':'links','url':'https://ir.example.org/','fy_label':'end'},'fiscal_end_month':9})
        d=listing(company,b'<a href="sample.pdf">FY 2026 Q2</a>')[0]
        self.assertEqual((d['fiscal_year'],d['quarter']),(2025,2))
        self.assertEqual(company['folder'],'XYZ_Example Inc')

    def test_url_lookup(self):
        for terms,expected in [(['サムスン'],'samsung.com/'),(['BRK.B'],'berkshirehathaway.com'),(['架空会社',''],'google.com/search?')]:
            stream=StringIO()
            with patch('builtins.input',side_effect=terms),patch('webbrowser.open') as browser,redirect_stdout(stream):
                find_url(self.companies,self.registry)
                browser.assert_not_called()
            self.assertIn(expected,stream.getvalue())

    def test_add_nonjp(self):
        with TemporaryDirectory() as tmp:
            reg=Path(tmp)/'companies.json'
            with patch('builtins.input',side_effect=['2','TEST','Test Inc.','9','US','','IT','US GAAP','']),redirect_stdout(StringIO()):
                menu([],reg,{},tmp)
            co=load_companies(reg)[0]
            self.assertEqual((co['issuer_id'],co['accounting'],co['source']['type']),('USTEST','US GAAP','local'))
