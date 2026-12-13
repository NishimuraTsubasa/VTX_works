"""共通のExcelテーブル。日付は1900年基準、空欄は空欄のまま保持する。"""
from datetime import date,timedelta
from pathlib import Path
from zipfile import ZipFile
import json,math,re
from lxml import etree as ET

X='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
SPEC=json.loads(Path(__file__).with_name('cols.json').read_text(encoding='utf-8'))
HEADERS=SPEC['headers']
DATES=(8,10,11,16)
EPOCH=date(1899,12,30)

def serial(v):
    if not v:return None
    return ((date.fromisoformat(v) if isinstance(v,str) else v)-EPOCH).days

def col(n):
    s=''
    while n:n,r=divmod(n-1,26);s=chr(65+r)+s
    return s

def clean(s):return re.sub('[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]','',str(s))[:32760]
def dump(x):return ET.tostring(x,encoding='UTF-8',xml_declaration=True)
def put(c,v):
    for k in list(c):c.remove(k)
    if isinstance(v,(int,float)) and math.isfinite(v):
        c.set('t','n'); ET.SubElement(c,X+'v').text=str(v)
    elif v is not None and v!='':
        c.set('t','inlineStr');ET.SubElement(ET.SubElement(c,X+'is'),X+'t').text=clean(v)
    else:c.attrib.pop('t',None)

def cache(c,val):
    if c.find(X+'f') is None:
        put(c,val);return
    for k in c.findall(X+'v'):c.remove(k)
    c.set('t','n' if isinstance(val,(float,int)) else 'str')
    ET.SubElement(c,X+'v').text=clean(val)

def resize(data,n):
    t=ET.fromstring(data)
    ref=re.sub('[0-9]+$',str(6+max(n,1)),t.get('ref'))
    t.set('ref',ref);t.find(X+'autoFilter').set('ref',ref)
    return dump(t)

def fill(data,rows,kind='facts',company=None):
    if len(rows)>1048570:raise ValueError('表がExcelの行数上限を超えます。出力先を分けてください。')
    sheet=ET.fromstring(data);body=sheet.find(X+'sheetData')
    if company:
        put(body.find(X+'row[@r="2"]')[0],company['name']+'（'+company['code']+'）　｜　数値明細')
        note='標準化 '+str(len(rows))+' 件。比較時は期間区分・実績予想・版を指定します。未確定の候補は「抽出明細」を参照。'
        if not rows:note='比較用の数値は未確定です。「資料一覧」「抽出明細」「表データ」で原資料を確認してください。'
        if company.get('source',{}).get('type')=='sec':
            note=f'SEC XBRL　｜　{len(rows)} 件。U〜Y列は原文タグ、提出書類、URL、注記です。HTMLのためPDF頁は空欄です。'
        put(body.find(X+'row[@r="5"]')[0],note)
    proto=[r for r in body if int(r.get('r'))>=7]
    style={c.get('r')[:-1]:c.get('s','2') for c in proto[0]}
    dec=proto[1].find(X+'c[@r="G8"]').get('s')
    for r in proto:body.remove(r)
    for i,v in enumerate(rows or [[]],7):
        height=14
        row=ET.SubElement(body,X+'row',r=str(i),ht=str(height),customHeight='1')
        for j,val in enumerate(v):
            key=col(j+2);fmt=style[key]
            if kind=='facts':
                if j in DATES:val=serial(val)
                if j==5 and (v[6] not in ('百万','百万円') or isinstance(val,float) and not val.is_integer()):fmt=dec
            put(ET.SubElement(row,X+'c',r=key+str(i),s=fmt),val)
        if v and kind=='facts':
            a=ET.SubElement(row,X+'c',r='AA'+str(i),s=style['AA'])
            if re.match(r'^https://[^\s]+$',v[22]) and len(v[22])<240:
                if not v[21]:
                    ET.SubElement(a,X+'f').text=f'HYPERLINK(X{i},"開示を開く")'
                    cache(a,'開示を開く')
                else:
                    ET.SubElement(a,X+'f').text=f'HYPERLINK(X{i}&"#page="&W{i},"PDFを開く")'
                    cache(a,'PDFを開く')
            else:put(a,'資料一覧参照')
    return dump(sheet)

def _literal(c,shared):
    if c is None:return ''
    if c.find(X+'f') is not None:raise ValueError('数値明細のB〜Y列には値を保存してください')
    t=c.get('t','n')
    if t=='inlineStr':return ''.join(c.itertext())
    val=c.findtext(X+'v')
    if val is None or val=='':return ''
    if t=='s':return shared[int(val)]
    if t=='str':return val
    if t!='n':raise ValueError('明細の形式が違います　'+c.get('r'))
    f=float(val)
    if not math.isfinite(f):raise ValueError('数値の範囲外です')
    return int(f) if f.is_integer() else f

def read_table(path,sheet=1):
    with ZipFile(path) as z:
        t=ET.fromstring(z.read(f'xl/worksheets/sheet{sheet}.xml'))
        shared=[''.join(s.itertext()) for s in ET.fromstring(z.read('xl/sharedStrings.xml'))] if 'xl/sharedStrings.xml' in z.namelist() else []
        out=[];header=False
        for row in t.find(X+'sheetData'):
            n=int(row.get('r'))
            if n<6:continue
            cells={c.get('r'):c for c in row}
            vals=[_literal(cells.get(col(i)+str(n)),shared) for i in range(2,26)]
            if n==6:
                if vals!=HEADERS:raise ValueError('24列の見出しを確認してください　'+str(path))
                header=True;continue
            if all(v=='' for v in vals):continue
            for i in DATES:
                if vals[i]=='' and i==10:continue
                if type(vals[i])!=int or not 1<=vals[i]<=110000:raise ValueError('日付が不正です　'+str(path)+' '+str(n))
                vals[i]=(EPOCH+timedelta(days=vals[i])).isoformat()
            if not vals[0] or not vals[3] or type(vals[5]) not in (float,int):raise ValueError('数値明細に欠落があります　'+str(n))
            out.append(vals)
        if not header:raise ValueError('数値明細がありません')
        ref=ET.fromstring(z.read('xl/tables/table1.xml'))
        if ref.get('displayName')!='tblFacts' or ref.get('ref')!='B6:Y'+str(6+max(1,len(out))):
            raise ValueError('tblFactsの範囲が一致しません　'+str(path))
        return out
