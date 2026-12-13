"""同期、企業の分離、変更・復旧とExcelの検証。全件オフライン。"""
import sys
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'app'))
from collector import sync, ingest, import_items, verify, rebuild
from storage import read, Repository, file_hash
from issuers import validate_company

PDF=Path(__file__).with_name('fixture.pdf').read_bytes()

def quiet(*_):pass

class Mirror:
    def __init__(self):
        self.docs={'a':PDF}
        self.hits=[]
    def get(self,url,pdf=False,validators=None):
        if not pdf:
            return ''.join(f'<li><a href="{k}.pdf">2027年3月期 第2四半期 決算短信</a></li>' for k in self.docs).encode(),{}
        self.hits.append(url)
        return self.docs[Path(url).stem],{}

class Flow(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name);self.out=self.base/'Output'
        self.cfg=read(ROOT/'config/settings.json')
        self.a=validate_company(dict(code='T1',name='試験社A',source={'type':'links','url':'https://ir.example.org/'}))
        self.b=validate_company(dict(code='T2',name='試験社B',fiscal_end_month=12))
        self.file=self.base/'資料.pdf';self.file.write_bytes(PDF)
        self.web=Mirror()
    def run_sync(self,**kwargs):
        return sync(self.out,self.a,self.cfg,web=self.web,log=quiet,**kwargs)
    def add(self,c,fy=2026,**kw):
        it=import_items([self.file],c,self.cfg,fy=fy,**kw)
        return ingest(self.out,c,self.cfg,it,log=quiet)
    def repo(self,c):
        return Repository(self.out,c,self.cfg).load()
    def check(self,c,count):
        self.assertEqual(verify(self.out,c,self.cfg)['documents'],count)
        files=[p for p in (self.out/c['folder']).rglob('*') if p.is_file()]
        self.assertEqual(len(files),3*count+bool(count))
        self.assertTrue(all(p.suffix in ('.pdf','.json','.txt','.xlsx') for p in files))
        for j in [p for p in files if p.suffix=='.json']:
            d=read(j)
            self.assertEqual(d['issuer']['code'],c['code'])
            self.assertIn('\n  "issuer": {',j.read_text(encoding='utf-8'))
            txt=j.parent/d['document']['txt_from_json']
            self.assertEqual(txt.stem,j.stem)
            text=txt.read_text(encoding='utf-8-sig')
            for pg in d['pages']:self.assertIn(pg['text'],text)
            pdf=j.parent/d['document']['pdf_from_json']
            self.assertEqual(pdf.stem,j.stem)
            self.assertEqual(file_hash(pdf),d['document']['sha256'])
    def test_separate_companies(self):
        for c in [self.a,self.b]:
            self.assertEqual(self.add(c),{'new':1})
            self.assertEqual(self.add(c),{'skip':1})
            self.check(c,1)
        self.assertEqual([next(self.repo(c).docs())['document']['fiscal_period'] for c in [self.a,self.b]],['2027年3月期','2026年12月期'])
        self.file.write_bytes(PDF+b'\n% another')
        self.add(self.a);self.check(self.a,2);self.check(self.b,1)
    def test_reclassification(self):
        self.add(self.b,fy=None)
        self.add(self.b,fy=2025,quarter=4,title='=2+2')
        self.check(self.b,1)
        r=self.repo(self.b)
        self.assertEqual(len(list((r.base/'PDF/FY2025').glob('Q4*.pdf'))),1)
        with ZipFile(r.xlsx) as z:
            self.assertNotIn(b'<x:f>',z.read('xl/worksheets/sheet1.xml'))
    def test_integrity_and_recovery(self):
        self.add(self.b)
        r=self.repo(self.b)
        shutil.rmtree(r.admin)
        self.check(self.b,1)
        self.assertEqual(self.add(self.b),{'skip':1})
        j=next(r.base.rglob('*.json'));j.write_text('{}')
        with self.assertRaises(ValueError):verify(self.out,self.b,self.cfg)
        rebuild(self.out,self.b,self.cfg);self.check(self.b,1)
    def test_revisions(self):
        self.run_sync(preview=True)
        self.assertFalse(self.repo(self.a).statefile.exists())
        self.assertEqual(self.run_sync()['counts'],{'new':1})
        self.assertEqual(self.run_sync()['counts'],{'skip':1})
        self.assertEqual(len(self.web.hits),1)
        self.web.docs['a']=b'incomplete'
        self.assertEqual(len(self.run_sync(refresh=True)['errors']),1)
        self.check(self.a,1)
        self.web.docs['a']=PDF+b'\n%revision'
        self.assertEqual(self.run_sync()['counts'],{'revised':1})
        self.check(self.a,1)
        self.assertEqual(next((self.repo(self.a).admin/'history').rglob('*.pdf')).read_bytes(),PDF)
    def test_web_after_local(self):
        self.add(self.a)
        self.assertEqual(self.run_sync()['counts'],{'rebuilt':1})
        self.assertEqual(self.add(self.a),{'skip':1})
        self.check(self.a,1)
        self.assertEqual(next(self.repo(self.a).docs())['document']['origin'],'web')
    def test_only_new_and_backfill(self):
        self.cfg['initial_import']='new_only'
        self.assertEqual(self.run_sync()['selected'],0)
        self.web.docs['b']=PDF+b'\n%second'
        self.assertEqual(self.run_sync()['counts'],{'new':1})
        self.check(self.a,1)
        self.assertEqual(self.run_sync(backfill='2026')['counts'],{'new':1,'skip':1})
        self.check(self.a,2)

if __name__=='__main__':unittest.main()
