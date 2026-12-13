"""NVIDIA Earnings Release の米国会計基準の要約連結財務諸表。単独四半期列はQ1以外使わない。"""
from __future__ import annotations

from datetime import date, timedelta
import re
import unicodedata


# 公表日はNVIDIA Newsroomの各発表記事で確認。PDF本体には記載されていない。
# 金額の固定値は用いず、毎回、当該PDFの文字層の行と列から取得する。
_DATES = {
    '2d92b2a80e543012314ed95ab95a4bb11d4223295eab1f533272002dce96f1b6': '2024-02-21',
    '1c716d4fb428ad371801ecc2f71f4ec0d71d87e77649852d6d1449b37b0c8c9e': '2025-02-26',
    '89de999d7155649197672bf490c519607f1abbcdc96e2e4c6718bf6ecbb13564': '2026-02-25',
    'e642fe7fe7c7dd8cbe1ffaaaf325644edf6b843c9df1380a5fca94e6e8572b02': '2026-05-20',
    '3dc2fd0f30c6fb9b589a7db69f9f7d0d271ade57ae47967c9c9d10fa308991bd': '2026-08-26',
    '9a18609509e46dd846f7e1f9bc18445807f332314ff28c1d27b329082dab3813': '2026-11-17',
}
_Q = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4}
_TAG = {1: 'Q1_YTD', 2: 'H1_YTD', 3: 'Q3_YTD', 4: 'FY'}
_DURATION = {1:'Three', 2:'Six', 3:'Nine', 4:'Twelve'}
_MONTH = {1:'January', 4:'April', 7:'July', 10:'October'}
_TITLE = re.compile(r'^NVIDIA Announces Financial Results for (First|Second|Third|Fourth) '
                    r'Quarter (?:and )?(?:Full Year )?Fiscal (20\d{2})\b', re.I)
_PHASE = ('CONDENSED CONSOLIDATED STATEMENTS OF INCOME',
          'CONDENSED CONSOLIDATED BALANCE SHEETS',
          'CONDENSED CONSOLIDATED STATEMENTS OF CASH FLOWS',
          'RECONCILIATION OF GAAP TO NON-GAAP FINANCIAL MEASURES')
_AMOUNT = r'(?:\d{1,3}(?:,\d{3})+|\d+)'
_POINT = {'TOTAL_ASSETS','CASH_EQUIV','TOTAL_LIABILITIES','TOTAL_EQUITY','PARENT_EQUITY'}


def _clean(s):
    return ' '.join(unicodedata.normalize('NFKC', s or '').replace('’',"'").split())


def publication(doc:dict)->str:
    """照合済みの原本か明示された日付のみを利用。期末日を公表日に流用しない。"""
    meta = doc.get('document') or {}
    verified = _DATES.get(meta.get('sha256'),'')
    explicit = meta.get('published_on')
    if not explicit:
        return verified
    try:
        iso=date.fromisoformat(str(explicit)).isoformat()
    except ValueError:
        return ''
    return iso if not verified or verified == iso else ''


def _fye(year):
    # NVIDIA 2026 Form 10-K, Fiscal Year。1月最終日曜日、53週決算時の追加週はQ4。
    last=date(year,1,31)
    return last-timedelta(days=(last.weekday()+1)%7)


def _period(year,q):
    prev=_fye(year-1)
    return _fye(year) if q==4 else prev+timedelta(weeks=13*q)


def _tables(doc,q,fy):
    pages=doc.get('pages') or []
    raw=[(p.get('page',n),_clean(line)) for n,p in enumerate(pages,1)
         if p.get('method') not in ('image_only','ocr')
         for line in p.get('text','').splitlines() if line.strip()]
    # 包括利益、調整項目、非GAAPの調整表は対象外。
    def find(title):
        hits=[i for i,(_,line) in enumerate(raw) if line.upper()==title]
        return hits[0] if len(hits)==1 else -1
    a,b,c,e=map(find,_PHASE)
    if not (0<a<b<c<e):
        return
    for i in (a,b,c):
        if raw[i-1][1].upper()!='NVIDIA CORPORATION':
            return
    tables=raw[a+1:b],raw[b+1:c],raw[c+1:e]
    for j,lines in enumerate(tables):
        balance=j==1
        first=_period(fy,q)
        comparator=_fye(fy-1) if balance else _period(fy-1,q)
        dates=[first,comparator]*(1 if balance or q==1 else 2)
        period='Three Months Ended'+(' '+_DURATION[q]+' Months Ended' if q>1 else '')
        yearline=' '.join(str(d.year) for d in dates)
        header=[]
        for _,line in lines[:10]:
            if line==yearline:
                break
            header.append(line)
        else:
            return
        h=' '.join(header)
        if not h.startswith('(In millions') or (not balance and period not in h):
            return
        # PDFにより、月・日・年が別々の行に配置される。
        if re.findall(r'[A-Za-z]+',h if balance else h.split(period,1)[1])[-len(dates):]!=[_MONTH[d.month] for d in dates]:
            return
        if re.findall(r'\b\d+\b',h)!=[str(d.day) for d in dates]:
            return
    return tables


def _line(lines,pattern,count,index):
    """数値列の数が見出しと一致する行を一意に特定。値が印字された頁を保持する。"""
    rx=re.compile('^('+pattern+r')\s+(.+)$',re.I)
    valid=re.compile(r'(?:\('+_AMOUNT+r'\)|'+_AMOUNT+r'|[-—–])')
    hits=[]
    for i,(page,line) in enumerate(lines):
        check=rx.fullmatch(line)
        if not check:
            continue
        label,rest=check.groups()
        tokens=rest.replace('$',' ').split()
        if len(tokens)!=count or not all(valid.fullmatch(v) for v in tokens):
            continue
        v=tokens[index]
        if v in ('-','—','–'):
            continue
        n=int(v.strip('()').replace(',',''))
        hits.append((-n if v.startswith('(') else n,label,page))
    return hits[0] if len(hits)==1 else None


def _join(lines):
    """原表の複数行ラベルと金額の並びを復元する。"""
    out=[]
    i=0
    while i<len(lines):
        page,s=lines[i]
        if i+1<len(lines) and re.fullmatch(r'[\d,]+ [\d,]+',s) and lines[i+1][1]=='Total liabilities':
            out.append((page,'Total liabilities '+s))
            i+=2
            continue
        if re.match(r'^Purchases? related to property and equipment',s):
            # FY2025、2027Q2では "intangible assets" が金額行の下側に回り込む。
            start=i
            for width in range(1,4):
                span=lines[i:i+width]
                if len(span)<width:
                    break
                merged=' '.join(line for _,line in span)
                label=' '.join(re.findall(r'[a-zA-Z]+',merged))
                if re.fullmatch('Purchases? related to property and equipment and intangible assets',label):
                    amounts=[(n,re.sub(r'[a-zA-Z]+','',line).strip()) for n,line in span if re.search(r'\d',line)]
                    if len(amounts)==1:
                        out.append((amounts[0][0],label+' '+amounts[0][1]))
                        i+=width
                        break
            if i!=start:
                continue
        out.append((page,s))
        i+=1
    return out


def extract_rows(doc:dict,issuer:dict)->list[list]:
    from international import NAMES
    if (issuer.get('issuer_id')!='USNVDA' or issuer.get('code')!='NVDA'
            or issuer.get('accounting')!='US GAAP' or issuer.get('fiscal_end_month')!=1
            or not issuer.get('name') or not doc.get('pages')):
        return []
    first=doc['pages'][0]
    if first.get('method') in ('image_only','ocr'):
        return []
    lead=_clean(first.get('text'))
    m=_TITLE.match(lead)
    pub=publication(doc)
    if not m or not pub or 'NASDAQ: NVDA' not in lead.upper():
        return []
    q,fy=_Q[m[1].lower()],int(m[2])
    fy_end=_fye(fy)
    left=_fye(fy-1)+timedelta(days=1)
    end=_period(fy,q)
    if not end<=date.fromisoformat(pub)<=end+timedelta(days=100):
        return []
    if f'{m[1]} quarter ended {_MONTH[end.month]} {end.day}, {end.year}'.lower() not in lead.lower():
        return []
    meta=doc.get('document') or {}
    src=meta.get('source_url') or ('local:'+meta['sha256'] if meta.get('sha256') else '')
    if not src or (meta.get('quarter') and meta['quarter']!=q):
        return []
    tables=_tables(doc,q,fy)
    if not tables:
        return []
    pl,bs,cf=map(_join,tables)
    n,ix=(2,0) if q==1 else (4,2)
    def p(label):return _line(pl,label,n,ix)
    def b(label):return _line(bs,label,2,0)
    def c(label):return _line(cf,label,n,ix)
    vals={'REVENUE':p('Revenue'),'GROSS_PROFIT':p('Gross profit'),'OP_PROFIT':p('Operating income'),
          'PRETAX_PROFIT':p('Income before income tax'),'NET_INCOME':p('Net income'),
          'TOTAL_ASSETS':b('Total assets'),'TOTAL_LIABILITIES':b('Total liabilities'),
          'TOTAL_EQUITY':b("Shareholders' equity"),
          'CAPEX':c('Purchases? related to property and equipment and intangible assets')}
    for key,kind in [('CF_OPERATING','operating'),('CF_INVESTING','investing'),('CF_FINANCING','financing')]:
        vals[key]=c(r'Net cash (?:provided by|used in)(?: \((?:provided by|used in)\))? '+kind+' activities')
    # 時価証券や制限付現金の合算値を現金同等物として登録しない。
    cash=b('Cash and cash equivalents')
    cash_close=c('Cash and cash equivalents at end of period')
    if cash and cash_close and cash[0]!=cash_close[0]:
        return []
    vals['CASH_EQUIV']=cash or cash_close
    # 列の取り違えを検出。PLとCFの利益一致、財政状態、CF小計の整合性を確認する。
    checks=[(vals['TOTAL_ASSETS'],vals['TOTAL_LIABILITIES'],vals['TOTAL_EQUITY']),
            (vals['REVENUE'],p('Cost of revenue'),vals['GROSS_PROFIT']),
            (vals['GROSS_PROFIT'],p('Total operating expenses'),vals['OP_PROFIT']),
            (vals['PRETAX_PROFIT'],p(r'Income tax expense(?: \(benefit\))?'),vals['NET_INCOME']),
            (c(r'Change in cash(?: and cash equivalents|, cash equivalents, and restricted cash)'),
             vals['CF_OPERATING'],vals['CF_INVESTING'],vals['CF_FINANCING'])]
    if any(all(group) and group[0][0]!=sum(k[0] for k in group[1:]) for group in checks):
        return []
    net=c('Net income')
    if net and vals['NET_INCOME'] and net[0]!=vals['NET_INCOME'][0]:
        return []
    if vals['CAPEX'] and vals['CAPEX'][0]>0:
        return []
    notes={'CAPEX':'有形固定資産・無形資産の取得支出（負値）。元本返済額は含めない。'}
    if not any(re.search(r'non[- ]?controlling|minority interest',x,re.I) for _,x in pl+bs):
        if all(checks[0]) and net and vals['NET_INCOME']:
            for key,alias in [('NET_PARENT','NET_INCOME'), ('PARENT_EQUITY','TOTAL_EQUITY')]:
                vals[key]=vals[alias]
                notes[key]='非支配持分の別掲なし。比較用に'+alias+'と同額を使用。合算不可。'
    title=meta.get('title') or m[0]
    return [[issuer['issuer_id'],issuer['code'],issuer['name'],key,NAMES[key],item[0],'百万','USD',
             fy_end.isoformat(),_TAG[q],'' if key in _POINT else left.isoformat(),end.isoformat(),
             '実績','連結','全社','US GAAP',pub,'当初','採用',item[1],title,item[2],src,notes.get(key,'')]
            for key,item in vals.items() if item is not None]
