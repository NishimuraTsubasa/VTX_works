"""日本語の連結決算短信にある決算サマリーを24列の数値明細に変換する。

文字層で会社コード・会計基準・期間・単位・見出し・列数を確認できる表のみ対象。
来期予想や決算説明会の数値、OCRによる推定は採用しない。
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
import re
import unicodedata

NAMES = {
    'REVENUE': '売上収益等', 'OP_PROFIT': '営業利益', 'NET_PARENT': '親会社帰属利益',
    'TOTAL_ASSETS': '総資産', 'PARENT_EQUITY': '親会社持分・自己資本',
    'CF_OPERATING': '営業活動CF', 'CF_INVESTING': '投資活動CF', 'CF_FINANCING': '財務活動CF',
    'ORD_REVENUE': '経常収益', 'ORD_PROFIT': '経常利益',
}
POINTS = ('TOTAL_ASSETS', 'PARENT_EQUITY')
SEASON = {1:'Q1_YTD', 2:'H1_YTD', 3:'Q3_YTD', 4:'FY'}
JPDATE = r'(20\d{2})年(\d{1,2})月(\d{1,2})日'
TOP = re.compile(r'^(?:\(訂正(?:・数値データ訂正)?\))?(20\d{2})年(\d{1,2})月期'
                 r'(第[123]四半期(?:\(中間期\))?|中間期)?決算短信[〔【\[](日本基準|IFRS)[〕】\]]\(連結\)')
INTEGER = r'(?:\d{1,3}(?:,\d{3})+|\d+)'
MINUS = '△▲−-'
DASH = {'―','—','–','-'}


def _clean(text):
    return unicodedata.normalize('NFKC',text or '').replace('\u200b','').replace('\ufeff','')


def _flat(txt):
    return re.sub(r'\s+','',_clean(txt))


def _iso(s):
    try:
        return date.fromisoformat(str(s)).isoformat()
    except (ValueError,TypeError):
        return ''


def _front(doc):
    for pos,p in enumerate((doc.get('pages') or [])[:3],1):
        if p.get('method') in ('ocr','image_only'):
            continue
        text=_clean(p.get('text'))
        head=_flat(text[:320])
        m=TOP.match(head)
        if m:
            return p.get('page',pos),text,m
    return None


def publication(doc:dict)->str:
    """ヘッダーで特定できる公表日を優先し、明示された日付のみを補助的に使う。"""
    explicit=_iso((doc.get('document') or {}).get('published_on'))
    front=_front(doc)
    if front:
        _,_,m=front
        dt=re.match(JPDATE,m.string[m.end():])
        if dt:
            try:
                return date(*map(int,dt.groups())).isoformat()
            except ValueError:
                return ''
    return explicit


def _value(token):
    if token in DASH:
        return None
    if not re.fullmatch(r'[+△▲−-]?'+INTEGER,token):
        raise ValueError('金額の表記が不明')
    return int(token.lstrip('+△▲−-').replace(',',''))*(-1 if token[0] in MINUS else 1)


def _row(lines,label):
    """空白を保って当該決算期の1行を取り出す。EPSや比率欄との混同を避ける。"""
    for i,line in enumerate(lines):
        if _flat(line).startswith(label):
            p=0
            for ch in label:
                while p<len(line) and line[p].isspace():
                    p+=1
                if p>=len(line) or line[p]!=ch:
                    return '',[]
                p+=1
            tokens=re.sub(r'([△▲−])\s+(?=\d)',r'\1',line[p:]).split()
            header=[s for s in lines[:i] if not re.match(r'20\d{2}年\d{1,2}月期',_flat(s))]
            return _flat(''.join(header)),tokens
    return '',[]


def _income(lines,label,basis):
    header,t=_row(lines,label)
    count=header.count('百万円%')
    if not (count and len(t)==count*2 and header.endswith('百万円%'*count)):
        return {}
    if not all(v in DASH or re.fullmatch(r'[+△▲−-]?[0-9,]+(?:\.\d+)?',v) for v in t[1::2]):
        return {}
    try:
        a=[_value(v) for v in t[::2]]
    except ValueError:
        return {}
    revenue=re.search(r'(営業収益|売上収益|売上高|売上収入)営業利益',header)
    if basis=='日本基準' and '親会社株主に帰属する' in header:
        title=re.search(r'(当期|中間|四半期)純利益',header)
        if not title:
            return {}
        if count==3 and '経常収益経常利益' in header:
            out={'ORD_REVENUE':(a[0],'経常収益'),'ORD_PROFIT':(a[1],'経常利益')}
        elif count==4 and revenue and '営業利益経常利益' in header:
            out={'REVENUE':(a[0],revenue[1]),'OP_PROFIT':(a[1],'営業利益'),'ORD_PROFIT':(a[2],'経常利益')}
        else:
            return {}
        out['NET_PARENT']=(a[-1],'親会社株主に帰属する'+title[0])
        return out
    if basis=='IFRS' and count==6 and revenue and '税引前' in header and '包括利益' in header:
        if '親会社の所有者に' not in header:
            return {}
        title=re.search(r'(当期|中間|四半期)利益',header)
        if title and '帰属する' in header:
            return {'REVENUE':(a[0],revenue[1]),'OP_PROFIT':(a[1],'営業利益'),
                    'NET_PARENT':(a[4],'親会社の所有者に帰属する'+title[0])}
    return {}


def _balance(lines,label,basis):
    h,t=_row(lines,label)
    n=3 if basis=='IFRS' else 2
    if not re.search('百万円'*n+'%(?:円銭)?$',h) or h.count('百万円')!=n or len(t)!=n+1+int(h.endswith('円銭')):
        return {}
    try:
        a=[_value(v) for v in t[:n]]
    except ValueError:
        return {}
    if basis=='IFRS' and '資産合計資本合計' in h and '親会社の所有者に' in h and '帰属する持分' in h:
        return {'TOTAL_ASSETS':(a[0],'資産合計'),'PARENT_EQUITY':(a[2],'親会社の所有者に帰属する持分')}
    if basis=='日本基準' and '総資産純資産自己資本比率' in h:
        out={'TOTAL_ASSETS':(a[0],'総資産')}
        footer=_flat(''.join(lines)).partition('(参考)自己資本')[2]
        match=re.search(re.escape(label)+r'([△▲−-]?'+INTEGER+')百万円',footer)
        if match:
            out['PARENT_EQUITY']=(_value(match[1]),'自己資本')
        return out
    return {}


def _cash(lines,label):
    h,t=_row(lines,label)
    if (len(t)!=4 or not h.endswith('百万円'*4)
            or not re.search('営業活動による.*投資活動による.*財務活動による.*現金及び現金同等物',h)
            or h.replace('・','').count('キャッシュフロー')!=3):
        return {}
    try:
        return {k:(_value(t[i]),name+'活動によるキャッシュ・フロー')
                for i,(k,name) in enumerate([('CF_OPERATING','営業'),('CF_INVESTING','投資'),('CF_FINANCING','財務')])}
    except ValueError:
        return {}


def _month_end(y,m):
    return date(y,m,monthrange(y,m)[1])


def _terms(front,issuer):
    page,text,m=front
    y,month=int(m[1]),int(m[2])
    q={'':4,'中間期':2}.get(m[3] or '')
    if not q:
        q=int(m[3][1])
    basis=m[4]
    if not (1<=month<=12 and month==issuer.get('fiscal_end_month')):
        return
    stated=issuer.get('accounting')
    if stated not in ('',None,'未設定','不明','要確認',basis):
        return
    body=_flat(text)
    code=re.search(r'コード番号[:：]?([A-Z0-9]{4})(?!\d)',body)
    if not code or code[1]!=str(issuer.get('code','')):
        return
    if not re.search('百万円未満(?:切捨|切り捨|四捨五入)',body):
        return
    reporting=re.search(r'の連結業績\('+JPDATE+r'[~〜～-]'+JPDATE+r'\)',body)
    if not reporting:
        return
    try:
        a,b=date(*map(int,reporting.groups()[:3])),date(*map(int,reporting.groups()[3:]))
    except ValueError:
        return
    end=_month_end(y,month)
    index=y*12+month-1-3*(4-q)
    if b!=_month_end(index//12,index%12+1) or a!=_month_end(y-1,month)+timedelta(days=1):
        return
    return page,text,y,month,q,basis,end,a,b


def _matrix(text,y,month,q,basis):
    lines=[s.strip() for s in text.splitlines() if s.strip()]
    def head(pattern):
        return next((i for i,s in enumerate(lines) if re.match(pattern,_flat(s))),len(lines))
    pl=head(r'\(1\)連結経営成績')
    bs=head(r'\(2\)連結財政状態')
    cf=head(r'\(3\)連結キャッシュ・?フロー')
    stop=head(r'2[.、]配当|\(4\)|[23][.、].*業績予想')
    if pl>=bs or bs>=stop:
        return {}
    label=f'{y}年{month}月期'
    options={1:['第1四半期'],2:['中間期','第2四半期','第2四半期(中間期)'],3:['第3四半期'],4:['']}[q]
    for ext in sorted(options,key=len,reverse=True):
        values=_income(lines[pl+1:bs],label+ext,basis)
        if values:
            values.update(_balance(lines[bs+1:min(cf,stop)],label+ext,basis))
            if cf<stop:
                values.update(_cash(lines[cf+1:stop],label+ext))
            return values
    return {}


def extract_rows(doc:dict,issuer:dict)->list[list]:
    """標準形式以外や、会社・日付を照合できない場合は空配列を返す。"""
    front=_front(doc)
    terms=_terms(front,issuer) if front else None
    if not terms:
        return []
    page,text,y,month,q,basis,fy,a,b=terms
    d=doc.get('document') or {}
    pub=publication(doc)
    if not pub or pub<b.isoformat() or (_iso(d.get('published_on')) and _iso(d['published_on'])!=pub):
        return []
    src=d.get('source_url') or ('local:'+d['sha256'] if d.get('sha256') else '')
    if not src or not issuer.get('issuer_id') or not issuer.get('name'):
        return []
    title=d.get('title') or text.splitlines()[0]
    edition='訂正' if '訂正' in _flat(text[:30]) or '訂正' in title else '当初'
    rows=[]
    def add(fiscal,left,right,values,revision,note=''):
        for k,(v,label) in values.items():
            if v is not None:
                rows.append([issuer['issuer_id'],str(issuer['code']),issuer['name'],k,NAMES[k],v,
                             '百万円','JPY',fiscal.isoformat(),SEASON[q],'' if k in POINTS else left.isoformat(),
                             right.isoformat(),'実績','連結','全社',basis,pub,revision,'採用',label,title,page,src,note])
    current=_matrix(text,y,month,q,basis)
    if not current:
        return []
    add(fy,a,b,current,edition)
    if q==4:
        for i,p in enumerate(doc['pages'],1):
            if p.get('method') not in ('ocr','image_only') and re.search(
                '前連結会計年度については遡及適用後の連結財務諸表',_flat(p.get('text'))):
                prev=_month_end(y-1,month)
                start=_month_end(y-2,month)+timedelta(days=1)
                prior=_matrix(text,y-1,month,q,basis)
                note=f"会計方針変更。{y}年{month}月期短信の比較欄とPDF{p.get('page',i)}頁。"
                add(prev,start,prev,{k:v for k,v in prior.items() if not k.startswith('CF_')},'遡及',note)
                break
    return rows
