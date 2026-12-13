"""公開済みの旧版だけを使う移行・手元取込のテスト。通信しない。"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'app'))
from collector import import_items, ingest, migrate_items, verify
from extract import extract_document
from issuers import validate_company
from source import digest
from storage import Repository, paths, read, save

PDF=Path(__file__).with_name('fixture.pdf')

class Migration(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.cfg=read(ROOT/'config/settings.json')
        self.co=validate_company(dict(code='T1',name='試験社A'))
        self.other=validate_company(dict(code='T2',name='試験社B'))

    def make_v3(self,co,web=False):
        item,data,origin=next(import_items([PDF],co,self.cfg,2025,4,'参考','資料','2026-05-01'))
        if web:
            origin='web'
            url='https://ir.example.org/material.pdf'
            item.update(source_url=url,document_id=digest(url.encode())[:20])
        doc=extract_document(data,item,co,self.cfg)
        pair=paths(item,set())
        doc['document'].update(paths=pair,origin=origin,pdf_from_json='../../'+pair['pdf'])
        base=self.root/'Output'/co['folder']
        pdf=base/pair['pdf'];pdf.parent.mkdir(parents=True)
        pdf.write_bytes(data)
        save(base/pair['json'],doc)
        return base,pdf,(item,data,origin)

    def test_select_by_code(self):
        base,_,row=self.make_v3(self.co)
        second,_,webrow=self.make_v3(self.other,web=True)
        for path in (self.root,self.root/'Output',base,base/'JSON',base/'JSON/FY2025'):
            with self.subTest(path=path):
                self.assertEqual(list(migrate_items(path,self.co,self.cfg)),[row])
        self.assertEqual(list(migrate_items(self.root,self.other,self.cfg)),[webrow])
        self.assertEqual(list(migrate_items(second,self.co,self.cfg)),[])

    def test_changed_pdf(self):
        base,pdf,_=self.make_v3(self.co)
        pdf.write_bytes(pdf.read_bytes()+b'\n% changed')
        with self.assertRaisesRegex(ValueError,'ハッシュ'):
            list(migrate_items(base,self.co,self.cfg))

    def test_bad_path(self):
        base,_,_=self.make_v3(self.co)
        p=next(base.glob('JSON/*/*.json'))
        doc=read(p)
        doc['document']['paths']['pdf']='../another.pdf'
        save(p,doc)
        with self.assertRaisesRegex(ValueError,'パス'):
            list(migrate_items(base,self.co,self.cfg))

    def test_publication(self):
        for bad in ('2026-02-29','20261201','2026/05/01',''):
            with self.subTest(value=bad),self.assertRaisesRegex(ValueError,'公表日'):
                list(import_items([PDF],self.co,self.cfg,published=bad))
        item,_,_=next(import_items([PDF],self.co,self.cfg))
        self.assertNotIn('published_on',item)

    def test_reimport(self):
        for company,web in [(self.co,False),(self.other,True)]:
            base,_,(item,_,_)=self.make_v3(company,web=web)
            out=self.root/'v4'
            def add(items):
                return ingest(out,company,self.cfg,items,log=lambda *_:None)
            self.assertEqual(add(migrate_items(base,company,self.cfg)),{'new':1})
            self.assertEqual(add(migrate_items(base,company,self.cfg)),{'skip':1})
            self.assertEqual(add(import_items([PDF],company,self.cfg,published='2026-05-02')),{'rebuilt':1})
            r=Repository(out,company,self.cfg).load()
            self.assertEqual(r.records[item['document_id']]['item'],dict(item,published_on='2026-05-02'))
            self.assertEqual(verify(out,company,self.cfg)['documents'],1)

if __name__=='__main__':unittest.main()
