"""架空の短い決算短信による24列の回帰試験。原本PDFやネットワークは不要。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from standard import extract_rows, publication


JAPAN = dict(issuer_id='JP123A', code='123A', name='テスト社', accounting='日本基準', fiscal_end_month=3)
IFRS = dict(JAPAN, accounting='IFRS', fiscal_end_month=12)
LINK = 'https://ir.example.org/test.pdf'


def document(text, method='pdfplumber', **fields):
    meta = dict(title='テスト短信', source_url=LINK)
    meta.update(fields)
    return {'document': meta, 'pages': [{'page': 1, 'method': method, 'text': text}]}


ANNUAL = """2025年12月期 決算短信〔ＩＦＲＳ〕（連結）
2026年2月12日
コ ー ド 番 号 123A
（百万円未満四捨五入）
１．2025年12月期の連結業績（2025年1月1日～2025年12月31日）
（１）連結経営成績
売上収益 営業利益 税引前利益 当期利益 親会社の所有者に帰属する当期利益 当期包括利益合計額
百万円 ％ 百万円 ％ 百万円 ％ 百万円 ％ 百万円 ％ 百万円 ％
2025年12月期 1,200 20.0 △ 20 － △15 － △10 － △12 － 3 －
2024年12月期 1,000 － 80 － 77 － 50 － 49 － 96 －
（２）連結財政状態
資産合計 資本合計 親会社の所有者に帰属する持分 親会社所有者帰属持分比率
百万円 百万円 百万円 ％
2025年12月期 1,800 620 600 33.3
2024年12月期 1,350 505 495 36.7
（３）連結キャッシュ・フローの状況
営業活動による 投資活動による 財務活動による 現金及び現金同等物
キャッシュ・フロー キャッシュ・フロー キャッシュ・フロー 期末残高
百万円 百万円 百万円 百万円
2025年12月期 150 △111 0 260
2024年12月期 137 22 △105 221
２．配当の状況
３．2026年12月期の連結業績予想
通期 9,999 － 777 － 555 －
"""


def quarterly(q):
    title, label, end, pub, profit = {
        1: ('第1四半期', '第1四半期', '6月30日', '8月1日', '四半期'),
        2: ('第２四半期（中間期）', '中間期', '9月30日', '11月1日', '中間'),
        3: ('第3四半期', '第3四半期', '12月31日', None, '四半期'),
    }[q]
    published = '2026年'+pub if pub else '2027年2月15日'
    return f"""2027年３月期 {title}決算短信〔日本基準〕（連結）
{published}
コード番号 123A
（百万円未満切捨て）
１．2027年3月期{title}の連結業績（2026年4月1日～2026年{end}）
（１）連結経営成績（累計）
親会社株主に帰属する
経常収益 経常利益
{profit}純利益
百万円 ％ 百万円 ％ 百万円 ％
2027年3月期{label} 1,234 10.8 180 10.0 159 8.7
（２）連結財政状態
総資産 純資産 自己資本比率
百万円 百万円 ％
2027年3月期{label} 3,000 820 26.0
（参考）自己資本 2027年3月期{label} 780百万円
３．2027年3月期の連結業績予想
通期 3,000 － 222 － 191 －
"""


class Standard(unittest.TestCase):
    def test_ifrs_cover_page_and_24_columns(self):
        doc = document(ANNUAL)
        doc['pages'][0]['page'] = 2
        doc['pages'].insert(0, {'page': 1, 'text': 'テスト社 決算要旨'})
        self.assertEqual(publication(doc), '2026-02-12')
        rows = extract_rows(doc, IFRS)
        self.assertEqual(len(rows), 8)
        self.assertEqual({r[3]: r[5] for r in rows}, {
            'REVENUE': 1200, 'OP_PROFIT': -20, 'NET_PARENT': -12,
            'TOTAL_ASSETS': 1800, 'PARENT_EQUITY': 600, 'CF_OPERATING': 150,
            'CF_INVESTING': -111, 'CF_FINANCING': 0,
        })
        self.assertEqual(next(r for r in rows if r[3] == 'NET_PARENT'), [
            'JP123A', '123A', 'テスト社', 'NET_PARENT', '親会社帰属利益', -12, '百万円', 'JPY',
            '2025-12-31', 'FY', '2025-01-01', '2025-12-31', '実績', '連結', '全社',
            'IFRS', '2026-02-12', '当初', '採用', '親会社の所有者に帰属する当期利益',
            'テスト短信', 2, LINK, '',
        ])
        self.assertTrue(all(len(r) == 24 and r[21] == 2 for r in rows))
        self.assertTrue(all(r[10] == '' for r in rows if r[3] in ('TOTAL_ASSETS', 'PARENT_EQUITY')))

    def test_japanese_quarterly_flow_and_stock(self):
        for q, tag, end in [(1,'Q1_YTD','06-30'),(2,'H1_YTD','09-30'),(3,'Q3_YTD','12-31')]:
            with self.subTest(q=q):
                rows = extract_rows(document(quarterly(q)), JAPAN)
                self.assertEqual(len(rows), 5)
                self.assertEqual({r[3]: r[5] for r in rows}, {
                    'ORD_REVENUE': 1234, 'ORD_PROFIT': 180, 'NET_PARENT': 159,
                    'TOTAL_ASSETS': 3000, 'PARENT_EQUITY': 780,
                })
                for r in rows:
                    start = '' if r[3] in ('TOTAL_ASSETS','PARENT_EQUITY') else '2026-04-01'
                    self.assertEqual(r[8:12], ['2027-03-31', tag, start, '2026-'+end])

    def test_japanese_business_keeps_two_profits(self):
        doc = quarterly(1).replace('経常収益 経常利益','売上高 営業利益 経常利益')
        doc = doc.replace('百万円 ％ 百万円 ％ 百万円 ％', '百万円 ％ '*4)
        doc = doc.replace('10.8 180','10.8 207 10.2 180')
        result = {r[3]: r[5] for r in extract_rows(document(doc), JAPAN)}
        self.assertEqual((result['REVENUE'],result['OP_PROFIT'],result['ORD_PROFIT']), (1234,207,180))
        self.assertNotIn('ORD_REVENUE', result)

    def test_retrospective_keeps_new_publication_date(self):
        doc = document(ANNUAL)
        doc['pages'].append({'page': 7, 'text': '前連結会計年度については遡及適用後の連結財務諸表です。'})
        rows = extract_rows(doc, IFRS)
        self.assertEqual(len(rows), 13)
        prior = [r for r in rows if r[17] == '遡及']
        self.assertEqual({r[3]: r[5] for r in prior}, {
            'REVENUE': 1000, 'OP_PROFIT': 80, 'NET_PARENT': 49, 'TOTAL_ASSETS': 1350, 'PARENT_EQUITY': 495,
        })
        self.assertTrue(all(r[8] == '2024-12-31' and r[16] == '2026-02-12' and '7頁' in r[23] for r in prior))

    def test_no_guessing_dates(self):
        no_date = ANNUAL.replace('2026年2月12日','')
        self.assertEqual(publication(document(no_date)), '')
        self.assertEqual(extract_rows(document(no_date), IFRS), [])
        self.assertEqual(len(extract_rows(document(no_date, published_on='2026-02-12'), IFRS)), 8)
        self.assertEqual(extract_rows(document(ANNUAL, published_on='2026-02-10'), IFRS), [])
        for bad in ('2026年2月31日','2025年11月30日'):
            self.assertEqual(extract_rows(document(ANNUAL.replace('2026年2月12日',bad)), IFRS), [])

    def test_invalid_scope_unit_period_issuer_or_text_layer(self):
        for old,new in [('連結）','非連結）'),('第1四半期決算短信','決算説明会'),
                        ('百万円未満','千円未満'),('6月30日','6月29日'),('4月1日','4月2日'),
                        ('1,234 10.8','1,234'),('1,234','12,34'),('親会社株主に帰属する','')]:
            with self.subTest(replacement=(old,new)):
                raw = quarterly(1)
                self.assertIn(old, raw)
                self.assertEqual(extract_rows(document(raw.replace(old,new)), JAPAN), [])
        for key,value in [('code','0000'),('issuer_id',''),('fiscal_end_month',9),('accounting','IFRS')]:
            self.assertEqual(extract_rows(document(quarterly(1)), dict(JAPAN, **{key:value})), [])
        for method in ('ocr','image_only'):
            self.assertEqual(extract_rows(document(ANNUAL, method), IFRS), [])

    def test_missing_values_never_become_zero_or_wrong_equity(self):
        no_equity = quarterly(2).split('（参考）')[0].replace('1,234 10.8','－ －')
        vals = {r[3]: r[5] for r in extract_rows(document(no_equity), JAPAN)}
        self.assertEqual(vals, {'ORD_PROFIT': 180, 'NET_PARENT': 159, 'TOTAL_ASSETS': 3000})

    def test_corrected_local_document(self):
        doc = document('(訂正)'+ANNUAL, source_url='', sha256='a'*64)
        rows = extract_rows(doc, IFRS)
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(r[17]=='訂正' and r[22]=='local:'+'a'*64 for r in rows))


if __name__ == '__main__':
    unittest.main()
