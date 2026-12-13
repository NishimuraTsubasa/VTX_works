"""一時フォルダと架空企業で起動から更新一覧の照合まで検証。外部通信なし。"""
from pathlib import Path
import io, json, shutil, sys, tempfile, unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from zipfile import ZipFile
from lxml import etree as ET

APP=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(APP))
import changes, input_book, research_sync, research_store, source, text_main
KEY='XSDEMO000012'
NAME='青岬精機株式会社（架空）'
HOST='https://ir.example.org/results/'
PDF=next((APP.parent/'examples/Research'/KEY/'PDF').glob('*第2四半期決算説明会_*.pdf'))
CO=dict(ISIN=KEY,Name=NAME,Approved='yes',Results_URL=HOST)
class Site:
    def __init__(self):self.file=PDF.read_bytes();self.calls=[];self.fail=False
    def get(self,url,pdf=False,validators=None):
        self.calls.append(url)
        assert self.check_robots and url in (HOST,HOST+'call.pdf')
        if self.fail:raise OSError('模擬障害')
        if not pdf:
            return b'<a href="call.pdf">FY2026 Q2 Earnings Call Transcript</a>',{'final_url':url}
        hdr={'etag':source.digest(self.file),'final_url':url}
        return (None if validators==hdr else self.file),hdr

class Integration(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)/'仮の 作業先'
        self.root.mkdir()
        self.output=self.root/'output'
        self.report=self.output/'Updates.xlsx'
        self.state=self.root/'state/research/state.json'
        self.settings=self.root/'config/settings.json'
        shutil.copytree(APP.parent/'config',self.root/'config')
        self.mock(patch.object(text_main,'ROOT',self.root))
        self.mock(patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('外部接続')))
        cm=redirect_stdout(io.StringIO());cm.__enter__();self.addCleanup(cm.__exit__,None,None,None)
        self.site=Site()
        self.request=self.mock(patch('source.Web.get',side_effect=self.site.get))
        self.site.check_robots=True
        self.rows={KEY:CO}
        self.book=self.mock(patch.object(input_book,'workbook',side_effect=self.contents))
    def mock(self,p):
        obj=p.start();self.addCleanup(p.stop);return obj
    def contents(self,path):
        self.assertEqual(path,self.root/'input/Companies.xlsx')
        return list(self.rows),self.rows
    def runcli(self,*args,rc=0):
        self.assertEqual(text_main.cli(list(args)),rc)
    def data(self):return json.loads(self.state.read_text('utf8'))
    def lines(self,i):
        with ZipFile(self.report) as z:
            data=ET.fromstring(z.read(f'xl/worksheets/sheet{i}.xml')).find('{*}sheetData')
            return [' '.join(r.itertext()) for r in data if int(r.get('r'))>=7]
    def listed(self):
        return json.loads((self.output/'Research/index.json').read_text('utf8'))['documents']
    def test_delta_and_review(self):
        self.runcli('preview')
        self.assertEqual(self.site.calls,[HOST])
        self.assertFalse(self.report.exists())
        self.runcli('sync')
        self.assertIn('未分析',self.lines(1)[0])
        self.assertIn('新着',self.lines(2)[0])
        self.runcli('sync')
        self.assertEqual(self.lines(1),[])
        self.assertEqual(len(self.lines(2)),1)
        self.assertEqual(self.site.calls.count(HOST+'call.pdf'),1)
        self.runcli('sync','--refresh')
        self.assertEqual(self.lines(1),[])
        self.site.file+=b'\n% revision\n'
        self.runcli('sync','--refresh')
        curr=self.lines(1)
        self.assertEqual(len(curr),1)
        self.assertIn('改訂',curr[0]);self.assertIn('要再分析',curr[0])
        self.assertEqual(len(self.lines(2)),2)
        self.assertEqual(len(list(self.output.rglob('*.pdf'))),2)
        self.assertEqual(len(self.listed()),1)
        event=self.data()['events'][-1]
        self.assertNotEqual(event['previous'],event['sha256'])
        self.runcli('review',event['id'])
        self.assertIn('分析済み',self.lines(1)[0])
        self.runcli('report');self.assertIn('分析済み',self.lines(1)[0])
        self.runcli('review','--undo',event['id'])
        self.assertIn('要再分析',self.lines(2)[0])
        self.runcli('rebuild');self.runcli('verify')
        self.assertEqual(len(self.listed()),1);self.assertEqual(len(self.lines(2)),2)
    def test_filter_empty_and_no_fallback(self):
        self.runcli('sync')
        self.site.calls.clear()
        self.rows.clear()
        self.runcli('sync','--refresh')
        self.assertEqual(self.site.calls,[])
        self.assertEqual(self.listed(),[])
        self.assertFalse(any(self.lines(i) for i in (1,2,3)))
        self.assertEqual(len(list(self.output.rglob('*.pdf'))),1)
        for argv in [('local','--isin',KEY,str(PDF)),('search','利益','--isin',KEY),
                     ('finance','--isin',KEY),('brief','--isin',KEY)]:
            with self.assertRaises(ValueError):self.runcli(*argv)
        self.rows[KEY]=dict(CO,Approved='no')
        self.runcli('sync')
        self.assertEqual(self.site.calls,[]);self.assertIn('停止中',self.lines(3)[0])
        self.assertEqual(len(self.lines(2)),1)
        self.rows[KEY]=dict(CO,Approved='')
        self.runcli('sync',rc=2)
        self.assertEqual(self.site.calls,[]);self.assertIn('要確認',self.lines(3)[0])
    def test_partial_errors_and_missing_book(self):
        self.site.fail=True
        self.runcli('sync',rc=2)
        self.assertIn('模擬障害',self.lines(3)[0])
        old=self.report.read_bytes(); self.site.calls.clear()
        self.book.side_effect=ValueError('企業一覧なし')
        with self.assertRaises(ValueError):self.runcli('sync')
        self.assertEqual(old,self.report.read_bytes());self.assertEqual(self.site.calls,[])
    def test_local_and_repair(self):
        local=self.root/'同一名.pdf'
        local.write_bytes(PDF.read_bytes())
        arg=['local','--isin',KEY,'--period','FY2026 Q2','--published','2026-11-06',str(local)]
        self.runcli(*arg); self.runcli(*arg)
        self.assertEqual(self.lines(1),[])
        self.runcli('brief','--isin',KEY,'--query','解約率','--as-of','2026-11-06')
        md=next(self.output.rglob('*.md')).read_text('utf8')
        self.assertIn('質問',md);self.assertIn('回答',md);self.assertIn('#page=4',md)
        self.runcli('search','解約率')
        self.assertFalse(self.site.calls)
        p=next(self.output.rglob('*.txt'))
        p.unlink()
        with self.assertRaises(ValueError):self.runcli('verify')
        self.runcli('rebuild')
        self.assertTrue(p.is_file())
        local.write_bytes(PDF.read_bytes()+b'\n% modified\n')
        self.runcli(*arg)
        self.assertIn('改訂',self.lines(1)[0])
        self.assertEqual(len(self.listed()),1)
        self.assertEqual(len(self.lines(2)),2)
    def test_excel_lock(self):
        with patch.object(changes,'write',side_effect=PermissionError()):
            with self.assertRaisesRegex(RuntimeError,'メニュー11'):self.runcli('sync')
        self.assertTrue(self.state.exists())
        self.assertEqual(len(self.data()['events']),1)
        self.runcli('sync')
        self.assertIn('新着',self.lines(1)[0])
        self.runcli('sync')
        self.assertFalse(self.lines(1))
        self.assertEqual(len(self.lines(2)),1)
    def test_block_other_hosts(self):
        for url in ('https://www.jpx.co.jp/','https://www.release.tdnet.info/','http://ir.example.org/','https://localhost/'):
            self.rows[KEY]=dict(CO,Results_URL=url)
            self.runcli('sync',rc=2)
        self.assertFalse(self.site.calls)
        with self.assertRaises(ValueError):
            st=research_store.Archive(self.output,{},allowed=[])
            research_sync.collect(st,dict(isin=KEY,source={'url':HOST}))
        self.assertFalse(self.site.calls)
