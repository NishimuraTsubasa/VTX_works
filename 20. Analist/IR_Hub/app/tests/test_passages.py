"""原文の保持、テーマ検索、Q&Aの発言分離。試験には架空の原文だけを使う。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import passages as p

def enrich(*texts):
    return p.enrich([dict(page=i,method='pdfium',text=txt) for i,txt in enumerate(texts,1)])

class Passages(unittest.TestCase):
    def test_verbatim_and_headers(self):
        head='架空工業グループ 2027'
        a='原材料の仕入価格が上昇したため、\r\n利益率は低下しました。'
        b='次年度の設備投資は、国内の保守拠点の新設に優先配分します。'
        rows=enrich(head+'\n価格動向\n'+a+'\n1 / 2',head+'\n資本政策\n'+b+'\n2 / 2')
        self.assertEqual(rows[0]['heading'],'価格動向')
        self.assertEqual(rows[0]['passages'][0]['text'],a)
        self.assertIn('価格・コスト',rows[0]['topics'])
        self.assertIn('資本配分・株主還元',rows[1]['topics'])
        self.assertIn(head,rows[0]['text'])
        self.assertNotIn(head,rows[1]['passages'][0]['text'])
        for row in rows:
            self.assertTrue(all(x['text'] in row['text'] for x in row['passages']))

    def test_image_only(self):
        inp=[dict(page=1,text='',method='image_only',needs_review=True)]
        out=p.enrich(inp)
        self.assertFalse(out[0]['passages'])
        self.assertTrue(out[0]['needs_review'])
        self.assertNotIn('passages',inp[0])

    def test_financial_grid(self):
        rows=enrich('Cost of sales 1,769 1,234\nGross margin 52 48\nDividend per share $1.93 $1.08\n© 2026 Example Corp.',
                    '販売数量 5,503 4,500\n資本効率 10.1% 10.6%\n2026年3月期\n配当 3,004 3,055\n利益率 11,836 11,200')
        self.assertFalse(any(q['passages'] for q in rows))

    def test_qa_across_pages(self):
        rows=enrich('質疑応答\nＱ 顧客の解約率が増えた要因は何ですか。\nＡ （田中）\n一時的な価格改定が要因です。\n1',
                    '2\n一方、新規の契約数が回復しています。\nＱ 設備投資を増やしますか。\nＡ 計画を変更しません。',
                    '3\n[会社名略称] ABC：株式会社架空\n【免責事項】\n当社の株主還元予想は投資判断の根拠にしないでください。')
        roles=[(r['role'],r['qa']) for row in rows for r in row['passages']]
        self.assertEqual(roles,[('question',1),('answer',1),('answer',1),('question',2),('answer',2)])
        self.assertFalse(rows[-1]['passages'])

    def test_english_qa_and_appendix(self):
        rows=enrich('Questions and Answers\nQ1. What are the risks?\nA1. We see a slowdown in demand.\n'
                    'Q2. Higher pricing?\nA2. Not yet.\nAppendix\nWe will maintain our capital allocation strategy.')
        self.assertEqual([r['role'] for r in rows[0]['passages']],['question','answer','question','answer','narrative'])
        self.assertNotIn('qa',rows[0]['passages'][-1])

    def test_qa_company_name_and_end(self):
        rows=enrich('Ｑ 取引先への影響はありますか。\nＡ ABC社の案件については回答を差し控えます。\n以上\nご清聴ありがとうございました。')
        self.assertEqual([r['role'] for r in rows[0]['passages']],['question','answer'])
    def test_multiline_disclaimer(self):
        rows=enrich('Certain statements in this press release include our expectations for demand.\nInterest rates could impact results.',
                    'Uncertainties that could cause results to be materially different than expectations.\nDemand might be affected.')
        self.assertTrue(all(not x['passages'] for x in rows))
    def test_legal(self):
        rows=enrich('Outlook\nWe expect strong demand in the second half.\nForward-looking statements\n'
                    'We expect margins to vary with changed conditions.\nRisks may include many factors.',
                    '【免責事項】\n当社が提供する情報における利益予想や配当方針は保証されません。')
        self.assertEqual(len(rows[0]['passages']),1)
        self.assertFalse(rows[1]['topics'])

    def test_topics(self):
        for txt,label in [('Wachstum war vor allem durch die gestiegene Nachfrage bedingt.','需要・販売'),
                          ('Les prix des matières premières ont pesé sur les marges.','価格・コスト'),
                          ('我们预计下半年市场需求将逐步恢复。','見通し・計画'),
                          ('회사는 매출과 수요가 계속 증가할 것으로 예상합니다.','需要・販売'),
                          ('La demanda fue impulsada por el mercado local.','需要・販売'),
                          ('Os custos permaneceram estáveis no trimestre.','価格・コスト'),
                          ('Margins declined due to\nweaker demand and higher shipping costs.','業績の増減要因')]:
            with self.subTest(text=txt):self.assertIn(label,enrich(txt)[0]['topics'])

    def test_footnotes_not_answers(self):
        rows=enrich('a. Exhibits\n(A) 1 2 3\nQ1 2025 Financial Results\n'
                    'A strong market drove higher demand.\nWe expect strong orders next quarter.')
        self.assertTrue(all(r['role']=='narrative' for r in rows[0]['passages']))
        self.assertNotIn('質疑応答',rows[0]['topics'])

    def test_dedup_and_search(self):
        s='今後、海外事業で需要の回復を見込んでいます。'
        rows=enrich(s+'\n'+s,s)
        self.assertEqual(sum(len(r['passages']) for r in rows),1)
        self.assertEqual(rows[1]['text'],s)
        self.assertEqual(p.normalize('設 備 投\n資'), '設備投資')
        self.assertEqual(p.normalize('Ｇｕｉｄａｎｃｅ'), 'guidance')
        self.assertEqual(p.display_text('Forward\nlooking'), 'Forward looking')

if __name__=='__main__':unittest.main()
