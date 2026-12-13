"""同梱した海外3社の原本・公開JSON・会社別Excelをオフラインで再検証する。"""
import hashlib
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'app'))
import international
from sheetkit import read_table


# PDF原表から別途転記した6項目。抽出器の出力は期待値の計算に使わない。
CHECKS = ('TOTAL_ASSETS', 'NET_PARENT', 'REVENUE', 'CF_OPERATING', 'CF_INVESTING', 'CF_FINANCING')
# PDFのSHA-256先頭12桁 → 銘柄、決算期末年、期間、開示日、現地通貨の百万単位
SAMPLES = {
    '2d92b2a80e54': ('NVDA', 2024, 'FY', '2024-02-21', (65728, 29760, 60922, 28090, -10566, -13633)),
    '1c716d4fb428': ('NVDA', 2025, 'FY', '2025-02-26', (111601, 72880, 130497, 64089, -20421, -42359)),
    '89de999d7155': ('NVDA', 2026, 'FY', '2026-02-25', (206803, 120067, 215938, 102718, -52228, -48474)),
    'e642fe7fe7c7': ('NVDA', 2027, 'Q1_YTD', '2026-05-20', (259474, 58321, 81615, 50344, -26429, -21283)),
    '3dc2fd0f30c6': ('NVDA', 2027, 'H1_YTD', '2026-08-26', (320272, 118010, 177837, 74421, -35124, -27459)),
    '9a18609509e4': ('NVDA', 2027, 'Q3_YTD', '2026-11-17', (372188, 183297, 293681, 122675, -45864, -58327)),
    'a652cc7b1a41': ('BRK-B', 2023, 'FY', '2024-02-24', (1069978, 96223, 364482, 49196, -32663, -14405)),
    'a23ec32b25f0': ('BRK-B', 2024, 'FY', '2025-02-22', (1153881, 88995, 371433, 30592, -10287, -10360)),
    'd467c97f612f': ('BRK-B', 2025, 'FY', '2026-02-28', (1222176, 66968, 371444, 45969, -44487, 2233)),
    'f45f06196cfe': ('BRK-B', 2026, 'Q1_YTD', '2026-05-02', (1252271, 10106, 93675, 10438, -4308, 174)),
    'e643fa68c05b': ('BRK-B', 2026, 'H1_YTD', '2026-08-08', (1263071, 35773, 195483, 21653, -28644, -4109)),
    '1371ad3954de': ('BRK-B', 2026, 'Q3_YTD', '2026-11-07', (1303907, 57885, 301130, 33914, -30595, -14137)),
    '48fe59da384b': ('005930', 2023, 'FY', '2024-02-19', (455905980, 14473401, 258935494, 44137427, -16922817, -8593059)),
    '7c0b31d9926f': ('005930', 2024, 'FY', '2025-02-18', (514531948, 33621363, 300870903, 72982621, -85381702, -7797243)),
    '533412fef907': ('005930', 2025, 'FY', '2026-02-12', (566942110, 44260956, 333605938, 85315148, -68512206, -13478040)),
    '79ebff77d348': ('005930', 2026, 'Q1_YTD', '2026-05-15', (633339604, 47101190, 133873444, 40274106, -21456000, -5455268)),
    'a65ba9eed3ee': ('005930', 2026, 'H1_YTD', '2026-08-14', (759480516, 118370658, 305372914, 145355192, -90850006, -23340596)),
    '480d98656006': ('005930', 2026, 'Q3_YTD', '2026-11-16', (791841881, 193578792, 500626123, 243942116, -159519712, -47336733)),
}
BASIS = {
    'NVDA': ('USNVDA', 'USD', 'US GAAP'),
    'BRK-B': ('US_BRK', 'USD', 'US GAAP'),
    '005930': ('KR005930', 'KRW', 'K-IFRS'),
}
STOCK = {'TOTAL_ASSETS', 'TOTAL_LIABILITIES', 'TOTAL_EQUITY', 'PARENT_EQUITY', 'CASH_EQUIV', 'REDEEMABLE_NCI'}


def dates(code, year, season):
    if code == 'NVDA':
        start, end = {
            2024: ('2023-01-30', '2024-01-28'),
            2025: ('2024-01-29', '2025-01-26'),
            2026: ('2025-01-27', '2026-01-25'),
            2027: ('2026-01-26', '2027-01-31'),
        }[year]
        cut = {'FY': end, 'Q1_YTD': '2026-04-26', 'H1_YTD': '2026-07-26', 'Q3_YTD': '2026-10-25'}
        return start, end, cut[season]
    md = {'FY': '12-31', 'Q1_YTD': '03-31', 'H1_YTD': '06-30', 'Q3_YTD': '09-30'}
    return f'{year}-01-01', f'{year}-12-31', f'{year}-{md[season]}'


class International(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = {}
        issuers = json.loads((ROOT / 'config' / 'companies.json').read_text(encoding='utf-8'))['companies']
        for issuer in issuers:
            code = issuer['code']
            if code not in BASIS:
                continue
            folder = ROOT / 'Output' / issuer['folder']
            for path in folder.glob('JSON/FY202[3-7]/*.json'):
                obj = json.loads(path.read_text(encoding='utf-8'))
                prefix = obj['document']['sha256'][:12]
                if prefix in SAMPLES:
                    if prefix in cls.samples:
                        raise AssertionError(f'同梱資料の重複 {path}')
                    cls.samples[prefix] = (issuer, folder, obj)
        if not cls.samples:
            raise unittest.SkipTest('海外3社の同梱サンプルがないため対象外')

    def test_pdf_json_excel(self):
        self.assertEqual(set(self.samples), set(SAMPLES))
        self.assertEqual(len(self.samples), 18)
        books = {}
        count = 0
        for prefix, (issuer, folder, obj) in self.samples.items():
            code, year, season, released, expected = SAMPLES[prefix]
            with self.subTest(code=code, year=year, season=season):
                meta = obj['document']
                if meta['sha256'].startswith('7c0b31d9926f'):
                    self.assertEqual([p['page'] for p in obj['pages'] if p['method']=='verified_transcript'],[11,12,13,14])
                    self.assertTrue(all(p['text'] for p in obj['pages']))
                self.assertEqual(issuer['code'], code)
                with (folder / meta['paths']['pdf']).open('rb') as pdf:
                    self.assertEqual(hashlib.file_digest(pdf, 'sha256').hexdigest(), meta['sha256'])
                self.assertEqual(international.publication(obj, issuer), released)
                self.assertEqual(meta['published_on'], released)
                if code not in books:
                    books[code] = read_table(folder / f'{code}.xlsx')
                rows = [r for r in books[code] if r[22] == meta['source_url']]
                self.assertCountEqual(rows, international.extract_rows(obj, issuer))
                self.assertEqual(obj['financials'],international.financials(obj,issuer))
                fin=obj['financials']
                self.assertEqual((fin['scale'],fin['currency']),(1000000,rows[0][7]))
                self.assertEqual({k:v['value'] for block in ('PL','BS','CF') for k,v in fin[block].items()},
                                 {v[3]:v[5] for v in rows})
                self.assertFalse(any('seiraidisbus' in p['text'][:100] for p in obj['pages']))
                count += len(rows)
                values = {r[3]: r[5] for r in rows}
                self.assertEqual(len(values), len(rows))
                self.assertEqual(tuple(values[m] for m in CHECKS), expected)
                self.assertLess(values['CAPEX'], 0)
                self.assertEqual(values['TOTAL_ASSETS'], values['TOTAL_LIABILITIES']
                                 + values['TOTAL_EQUITY'] + values.get('REDEEMABLE_NCI', 0))
                metrics = set(CHECKS) | {'PARENT_EQUITY', 'TOTAL_LIABILITIES', 'TOTAL_EQUITY',
                                         'NET_INCOME', 'PRETAX_PROFIT', 'CAPEX'}
                if code != 'BRK-B':
                    metrics.update(('GROSS_PROFIT', 'OP_PROFIT'))
                    if (code, year) != ('NVDA', 2025):
                        metrics.add('CASH_EQUIV')
                elif year == 2023:
                    metrics.add('REDEEMABLE_NCI')
                self.assertEqual(set(values), metrics)
                ident, currency, accounting = BASIS[code]
                start, end, cut = dates(code, year, season)
                for row in rows:
                    self.assertEqual(len(row), 24)
                    self.assertEqual(row[:2], [ident, code])
                    self.assertEqual(row[6:12], ['百万', currency, end, season,
                                     '' if row[3] in STOCK else start, cut])
                    self.assertEqual(row[12:19], ['実績', '連結', '全社', accounting, released, '当初', '採用'])
                    self.assertTrue(1 <= row[21] <= len(obj['pages']))
        self.assertEqual(count, 252)


if __name__ == '__main__':
    unittest.main()
