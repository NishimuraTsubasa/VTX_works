"""共通の24列に変換し、対象会社・通貨・期間が合わない行を防ぐ。"""
from calendar import monthrange
from datetime import date,timedelta
from pathlib import Path
import hashlib,json
import standard,berkshire_fin,nvidia_fin,samsung_fin

EXTRA=[
    ['GROSS_PROFIT','売上総利益','PL','期間','開示会社','Gross profit。売上総利益の表示がある場合に収録。'],
    ['PRETAX_PROFIT','税引前利益','PL','期間','開示会社','連結利益に対する税金の控除前。持分法損益の表示区分は原本を確認。'],
    ['NET_INCOME','連結純利益','PL','期間','共通','非支配株主分を含む連結全体の利益。親会社帰属利益との合計は禁止。'],
    ['CASH_EQUIV','現金及び現金同等物','BS','時点','開示会社','合算開示で短期有価証券や使途制限付現金を分離できないときは空欄。'],
    ['TOTAL_LIABILITIES','負債合計','BS','時点','共通','流動・非流動を含む負債の合計。償還可能非支配持分の別掲に注意。'],
    ['TOTAL_EQUITY','資本合計','BS','時点','共通','非支配持分を含む連結資本。親会社持分と重複する。'],
    ['REDEEMABLE_NCI','償還可能非支配持分','BS','時点','開示会社','負債・資本の外に別掲された額に限定。未開示は空欄。'],
    ['CAPEX','設備等の取得支出','CF','期間','開示会社','支出は負数。貸与設備・無形資産の範囲が企業ごとに異なるため備考を確認。'],
    ['CF_OPERATING_CONTINUING','継続事業・営業活動CF','CF','期間','開示会社','非継続事業を除く営業活動CF。全社合計と分けて比較。'],
    ['CF_INVESTING_CONTINUING','継続事業・投資活動CF','CF','期間','開示会社','非継続事業を除く投資活動CF。全社合計と分けて比較。'],
    ['CF_FINANCING_CONTINUING','継続事業・財務活動CF','CF','期間','開示会社','非継続事業を除く財務活動CF。全社合計と分けて比較。'],
    ['REVENUE_AND_OPERATING_INCOME','収益・その他営業収入合計','PL','期間','開示会社','その他営業収入を含む合計。通常の売上収益と分けて比較。'],
]
NAMES={**standard.NAMES,**{row[0]:row[1] for row in EXTRA}}
PROFILES={
    'US_BRK':('BRK-B','USD','US GAAP',12,berkshire_fin),
    'KR005930':('005930','KRW','K-IFRS',12,samsung_fin),
    'USNVDA':('NVDA','USD','US GAAP',1,nvidia_fin),
}
BALANCE=set(standard.POINTS)|{k for k,n,t,*_ in EXTRA if t=='BS'}
CORE=('REVENUE','NET_PARENT','TOTAL_ASSETS','PARENT_EQUITY','CF_OPERATING','CF_INVESTING','CF_FINANCING')
EQUITY=Path(__file__).with_name('samsung_equity.json')

def version():
    return hashlib.sha256(b''.join(Path(m.__file__).read_bytes() for m in (berkshire_fin,nvidia_fin,samsung_fin))+Path(__file__).read_bytes()+EQUITY.read_bytes()).hexdigest()[:16]

def money(ident):
    if ident in PROFILES:return '百万',PROFILES[ident][1]
    return ('百万円','JPY') if ident.startswith('JP') else ('未設定','未設定')

def dates(ident,y,m,season):
    q={'Q1_YTD':1,'H1_YTD':2,'Q3_YTD':3,'FY':4}[season]
    if ident=='USNVDA':
        return nvidia_fin._fye(y),nvidia_fin._fye(y-1)+timedelta(days=1),nvidia_fin._period(y,q)
    def last(y,m):return date(y,m,monthrange(y,m)[1])
    yr,offset=divmod(y*12+m-1-(4-q)*3,12)
    return last(y,m),last(y-1,m)+timedelta(days=1),last(yr,offset+1)

def adapter(issuer):
    p=PROFILES.get(issuer.get('issuer_id'))
    if p and [issuer.get(k) for k in ['code','accounting','fiscal_end_month']]==[p[0],p[2],p[3]]:return p[4]

def publication(doc,issuer):
    module=adapter(issuer)
    return module.publication(doc) if module else ''

def source_date(doc,issuer):
    ident=issuer['issuer_id']
    if ident=='KR005930':
        d=doc['document']
        key=d.get('fiscal_year'),d.get('quarter')
        node=samsung_fin.FILINGS.get(key)
        if node and node[0]==d.get('published_on'):
            return (f'https://www.samsung.com/global/ir/reports-disclosures/public-disclosure-view.{node[1]}/'
                    if key[1]==4 else f'https://englishdart.fss.or.kr/dsbh001/main.do?rcpNo={node[1]}')
    if ident=='US_BRK' and doc['document'].get('published_on'):
        return 'https://www.berkshirehathaway.com/news/'+doc['document']['published_on'][:4]+'news.html'
    if ident=='USNVDA' and doc['document'].get('source_url'):
        return 'https://nvidianews.nvidia.com/news?q=earnings'
    return ''

def extract_rows(doc,issuer):
    mod=adapter(issuer)
    if mod is None:return []
    d=doc.get('document') or {}
    if d.get('issuer_id',issuer['issuer_id'])!=issuer['issuer_id']:return []
    rows=mod.extract_rows(doc,issuer)
    if not rows:return []
    key=issuer['issuer_id']; unit,ccy=money(key)
    seen=set()
    for r in rows:
        if len(r)!=24 or r[:2]!=[key,issuer['code']] or r[6:8]!=[unit,ccy] or r[15]!=issuer['accounting']:
            raise ValueError('企業・会計基準・単位または通貨が一致しません')
        if r[3] not in NAMES or r[3] in seen or type(r[5]) not in (int,float) or not 1<=r[21]<=len(doc['pages']):
            raise ValueError('指標、値または出典ページが不正です')
        seen.add(r[3])
        end,start,cut=dates(key,int(r[8][:4]),issuer['fiscal_end_month'],r[9])
        if (r[8]!=end.isoformat() or r[10]!=('' if r[3] in BALANCE else start.isoformat()) or
            r[11]!=cut.isoformat() or r[12:15]!=['実績','連結','全社'] or r[16]<r[11] or
            (d.get('published_on') and r[16]!=d['published_on'])):
            raise ValueError('対象期間または開示日を確認してください')
    vals={r[3]:r[5] for r in rows}
    if all(k in vals for k in ('TOTAL_LIABILITIES','TOTAL_EQUITY','TOTAL_ASSETS')):
        if vals['TOTAL_ASSETS']!=vals['TOTAL_LIABILITIES']+vals['TOTAL_EQUITY']+vals.get('REDEEMABLE_NCI',0):
            raise ValueError('貸借対照表の残高が一致しません')
    return rows

def prepare_pages(doc,data,issuer):
    """横向きの英語財務諸表は座標から行を再構成。逆向きの語順を本文に残さない。"""
    if issuer.get('issuer_id')!='KR005930':return
    # 2024年英語版の持分変動表はグリフが輪郭化されており、通常のテキスト抽出では読めない。
    # 照合したPDFと同一の場合に限り、検索用の転記を補う。財務三表の抽出には使わない。
    reviewed=json.loads(EQUITY.read_text(encoding='utf-8'))
    if doc['document']['sha256']==reviewed['sha256'] and hashlib.sha256(data).hexdigest()==reviewed['sha256']:
        for n,value in reviewed['pages'].items():
            page=doc['pages'][int(n)-1]
            page.update(text=value,method='verified_transcript',needs_review=True,
                        heading='Consolidated statements of changes in equity')
        doc['document']['transcript_note']='PDF p.11〜14 は輪郭化された持分変動表を検索用に転記。数値の採用には使用しません。'
    targets=[p for p in doc['pages'] if 'seiraidisbus' in p['text'][:100]]
    if not targets:return
    import io,pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for p in targets:
            sheet=pdf.pages[p['page']-1]
            words=sheet.extract_words(line_dir_rotated='ltr',char_dir_rotated='btt')
            lines=[];x=None
            for w in words:
                if x is None or abs(x-w['x0'])>2.8:
                    lines.append([]);x=w['x0']
                lines[-1].append(w['text'])
            text='\n'.join(' '.join(row) for row in lines)
            if text.startswith(samsung_fin.COMPANY):
                p.update(text=text,method='pdfplumber',needs_review=True)
                if 'heading' in p:p['heading']=text.splitlines()[1][:110]
            sheet.close()

def financials(doc,issuer):
    """資料単位の機械可読データ。金額とその出典を1回ずつ収録する。"""
    rows=extract_rows(doc,issuer)
    if not rows:
        return {'status':'needs_review','reason':'公表日、原本形式、連結範囲、期間と単位の確認が必要です。'}
    r=rows[0]
    first=next((v[10] for v in rows if v[10]),None)
    values={'status':'standardized','currency':r[7],'scale':1000000,'accounting':r[15],
            'scope':'consolidated','basis':'actual','year_end':r[8],'period':r[9],
            'flow_start':first,'period_end':r[11],'PL':{},'BS':{},'CF':{}}
    for v in rows:
        key=v[3]
        kind='BS' if key in BALANCE else 'CF' if key.startswith('CF_') or key=='CAPEX' else 'PL'
        item={'value':v[5],'page':v[21],'label':v[19]}
        if v[23]:
            note=v[23]
            if issuer['issuer_id']=='KR005930' and '。' in note and note.startswith(('韓国DART','Samsung公式')):
                note=('有形固定資産の取得による支出のみ。' if key=='CAPEX' else '')
            if issuer['issuer_id']=='US_BRK' and note.startswith('PDF署名日と発表日を照合。'):
                note=note.partition('。')[2].partition('。')[2]
            if note:item['note']=note
        values[kind][key]=item
    return values
