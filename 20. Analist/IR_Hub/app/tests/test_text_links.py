"""各国の公開IRを想定した仮のHTML。通信は行わない。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import source
import text_links as t

HOST='ir.issuer.example'
URL='https://'+HOST+'/'
CO=dict(name='Example',source=dict(url=URL,allowed_hosts=[HOST]))


def link(href,label='PDF'):
    return f'<a href="{href}">{label}</a>'


class TextLinks(unittest.TestCase):
    def test_management_first(self):
        labels=['Annual Report 2026','FY2025 Q2 Results Presentation','FY2025 Q2 Earnings Call Transcript',
                'FY2025 Q2 Q&amp;A','Operating Outlook','Investor Day','Semi-annual report 2026']
        ignored=['Company Logo','Brand Presentation','Terms and conditions','Investor invitation','New Product Launch',
                 'Career Day','Press Release','Fixed Income Investor Presentation','FAQ','ESG Presentation','Proxy Statement']
        data=''.join(link(f'{n}.pdf',lab) for n,lab in enumerate(labels+ignored))
        rows=t.discover(CO,data.encode(),None)
        self.assertEqual(len(rows),len(labels))
        self.assertEqual([r['category'] for r in rows[:3]],[t.QA,t.TALK,t.BRIEF])
        self.assertEqual(rows[0]['fiscal_period'],'FY2025')
        self.assertEqual(rows[0]['quarter'],2)
        self.assertIsNone(rows[0]['fiscal_year'])
        self.assertEqual(rows[-1]['category'],t.RESULT)
        self.assertNotIn('published_on',rows[0])
        self.assertEqual(rows[0]['document_id'],source.digest((URL+'3.pdf').encode())[:20])

    def test_multilingual_navigation(self):
        for ir,results,pdf,category in [
            ('Investor Relations','Results and presentations','Management Discussion and Analysis',t.TALK),
            ('投資家情報','決算発表','中期経営計画',t.STRATEGY),
            ('投資人關係','財務資訊','法人說明會簡報',t.BRIEF),
            ('投资者关系','财务信息','业绩说明会文字实录',t.TALK),
            ('투자 정보','재무정보','실적 발표 질의응답',t.QA),
            ('Investoren','Finanzberichte','Präsentation zum Jahresabschluss',t.BRIEF),
            ('Relations investisseurs','Résultats annuels','Questions et réponses',t.QA),
            ('Inversionistas','Resultados financieros','Transcripción de resultados',t.TALK),
            ('Relações com Investidores','Central de Resultados','Apresentação de resultados',t.BRIEF)
        ]:
            with self.subTest(pdf=pdf):
                web=Mock()
                web.get.side_effect=[(link('/materials',results).encode(),{}),(link('a.pdf',pdf).encode(),{})]
                docs=t.discover(CO,link('/about',ir).encode(),web)
                self.assertEqual([c.args[0] for c in web.get.call_args_list],[URL+'about',URL+'materials'])
                self.assertEqual(docs[0]['category'],category)

    def test_section_headings(self):
        raw=f"""<h2>2027年3月期</h2><h3>第２四半期決算（2026年11月掲載）</h3>
                {link('a.pdf','決算説明会（スクリプト付き）')}
                <h3>第１四半期決算</h3>{link('b.pdf','質疑応答')}"""
        a,b=t.discover(CO,raw.encode(),None)
        self.assertEqual([(x['fiscal_year'],x['quarter'],x['category']) for x in (a,b)],
                         [(2026,2,t.TALK),(2026,1,t.QA)])
        self.assertIsNone(t.discover(dict(CO,fiscal_end_month=9),raw.encode(),None)[0]['fiscal_year'])

    def test_table_and_hidden_accordion(self):
        raw=f"""<div aria-hidden="true"><div id="event">投資家向け電話会議</div>
            <table aria-labelledby="event"><tr><th>資料</th><td>{link('one.pdf','質疑応答[PDF:1.5MB]')}</td></tr></table></div>
            <table><tr><th>2025 Results</th><th>Q3</th><th>Q4</th></tr>
            <tr><th>Management Comments</th><td>{link('b.pdf')}</td><td>{link('c.pdf')}</td></tr></table>"""
        rows=t.discover(CO,raw.encode(),None)
        self.assertEqual([(x['category'],x['quarter']) for x in rows],[(t.TALK,4),(t.TALK,3),(t.QA,None)])

    def test_daiichi_path(self):
        raw=f"""<h2>2027年3月期（2026年度）</h2><table class="table__matrix">
        <tr><th></th><th>第１四半期</th><th>第2四半期</th><th>第3四半期</th><th>第4四半期</th></tr>
        <tr><th>決算電話会議</th><td></td><td>{link('a.pdf','説明要旨')}{link('b.pdf','質疑応答')}</td><td></td><td></td></tr>
        <tr><th>決算・経営説明会</th><td colspan="4">{link('c.pdf','資料')}</td></tr></table>"""
        co=dict(name='企業',source={'url':'https://'+source.HOST+'/'})
        web=Mock()
        web.get.return_value=raw.encode(),{}
        rows=t.discover(co,link(source.SOURCE,'ダウンロードセンター').encode(),web)
        web.get.assert_called_once_with(source.SOURCE)
        self.assertEqual([(d['category'],d['quarter']) for d in rows],[(t.QA,2),(t.TALK,2),(t.BRIEF,None)])
        self.assertEqual(rows[0]['fiscal_year'],2026)
        self.assertIn('決算電話会議',rows[0]['title'])

    def test_off_site_and_admission(self):
        bad=['https://external.example/earnings.pdf','https://release.tdnet.info/example.pdf',
             'https://www2.jpx.co.jp/ir.pdf','/private.pdf?token=no','javascript:void(0)','logo.pdf']
        raw=''.join(link(k,'Q&amp;A') for k in bad)
        raw+=link('one.pdf','Annual report')+link('one.pdf#page=6','CEO message')
        docs=t.discover(CO,raw.encode(),None)
        self.assertEqual([(d['source_url'],d['category']) for d in docs],[(URL+'one.pdf',t.REPORT)])
        with self.assertRaises(ValueError):
            t.discover(dict(CO,source=dict(url=URL,allowed_hosts=[HOST,'other.example'])),raw.encode(),None)
        with self.assertRaises(ValueError):
            t.discover(CO,('<base href="https://cdn.example/">'+raw).encode(),None)
        web=Mock()
        web.get.side_effect=source.RateLimit('429')
        with self.assertRaises(source.RateLimit):t.discover(CO,link('/ir','IR').encode(),web)

    def test_caps(self):
        raw=''.join(link(f'{i}.pdf',f'FY{2000+i} Q4 earnings call transcript') for i in range(43))
        self.assertEqual(len(t.discover(CO,raw.encode(),None)),12)
        self.assertEqual(len(t.discover(CO,raw.encode(),None,backfill='all')),40)
        web=Mock()
        web.get.return_value=b'<p>none</p>',{}
        with self.assertRaises(ValueError):
            t.discover(CO,''.join(link(f'{n}/','Investor Day') for n in range(20)).encode(),web)
        self.assertEqual(web.get.call_count,5)


if __name__=='__main__':unittest.main()
