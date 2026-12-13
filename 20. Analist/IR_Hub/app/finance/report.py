"""企業別のExcel台帳。出力はまとめて1冊、PDFとJSONへのリンクは相対パス。"""
from pathlib import Path
import hashlib, json, math, re, unicodedata
from urllib.parse import quote,unquote
import sheetkit,standard,special,international,period_policy
from sheetkit import col,put,dump,read_table
from zipfile import ZipFile, ZIP_DEFLATED
from lxml import etree as ET

TEMPLATE=Path(__file__).with_name("template.xlsx")
X="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
REL="{http://schemas.openxmlformats.org/package/2006/relationships}"
FACTS=['指標','数値','単位','対象期・時点','区分','対象会社・事業','内訳・条件','補足','比較基準','原表数値','採用区分','確認状態','資料番号','頁','出典ID','数値ID','資料の決算期']
SPECS={
'資料一覧':(['番号','決算期','掲載期','資料名','対象','原本','構造化','本文','頁数','代表値','要確認','数値総数','表','グラフ','公表日','資料ID','公式URL'],[10,19,12,46,30,10,12,11,10,10,11,12,8,11,16,26,82],'資料名と取得元','G列はPDF、H列はJSON、I列は本文TXTです。数値総数には再掲も含みます。'),
'代表値':(FACTS,[36,15,14,33,19,34,36,18,22,16,16,17,12,8,12,18,20],'照合済みの代表値','資料内で再掲を整理しています。資料をまたぐ重複と、合計・内訳の二重集計にご注意ください。'),
'抽出明細':(FACTS,[36,15,14,33,19,34,36,18,22,16,16,17,12,8,12,18,20],'全資料の数値と判定','「要確認」は自動抽出候補です。原本で指標・符号・単位・対象期を確認してから利用してください。'),
'本文要旨':(['資料番号','頁','見出し','キーワード','要旨・抜粋','読み取り上の注意','種別'],[12,8,34,32,72,57,23],'ページ別の要旨と注記','原文は各JSONの pages 内に収録しています。頁は原本PDFの先頭を1とします。'),
'図表一覧':(['資料番号','頁','出典ID','種別','項目','数値数','注記','照合状態'],[12,8,14,12,48,11,69,14],'図表と掲載ページ','資料番号と頁から原本の図表を確認できます。数値がない比較表も含みます。'),
'表データ':(['資料番号','頁','出典ID','表名','行']+[f'列{i}' for i in range(1,15)],[12,8,13,40,8,37,35,35]+[23]*11,'原表の行と列','列見出しも原表の一部です。数値として集計する場合は「代表値」または「数値明細」を使います。'),
'関連会社':(['資料番号','頁','略称','会社名','事業区分','決算期','出典ID'],[12,8,16,51,23,17,14],'関連会社と決算期','会社名・略称を特定した資料を収録しています。出資比率は当該資料の「表データ」でも確認できます。'),
'増減照合':(['資料番号','頁','対象','指標','比較期','対象期','比較値','当期値','公表増減','単純差','公表−単純差','増減単位','数値ID'],[12,8,26,35,24,24,14,14,14,14,17,12,18],'公表増減と表示値の検算','単純差は当期値から比較値を引いた値です。端数差は補正せず公表増減と併記しています。')
}

def order(entry):
    d=entry['item']
    return (-(d.get('fiscal_year') or 0),-(d.get('quarter') or 0),d['category']!='決算・経営説明会',d['category'],d['label']!='資料',d['company']!='グループ',d['title'],d['document_id'])

def rows_for(docs):
    out={n:[] for n in SPECS}
    links=[];months={}
    for i,v in enumerate(docs,1):
        d=v['document'];q=v['quality'];num='D%03d'%i
        period=d.get('fiscal_period') or '未判定'
        paths=d['paths'];ln=d.get('label') or ''
        title=d['category']+(' ／ '+ln if ln and ln not in ('資料',d['category']) else '')
        if d.get('origin')=='local':title=d['title']
        out['資料一覧'].append([num,period,'Q'+str(d['quarter']) if d.get('quarter') else '指定なし',
          title,d['company'],'PDF','JSON','TXT',d['page_count'],q['primary_count'],q['candidate_count'],q['fact_count'],
          q['table_count'],q['chart_count'],d.get('published_on') or '',d['document_id'],d.get('source_url') or ''])
        links.append((paths['pdf'],paths['json'],paths.get('txt') or 'TXT/'+paths['pdf'][4:-4]+'.txt'))
        for f in v['facts']:
            line=[f.get(k,'') for k in 'metric value unit period basis entity scenario qualifier comparison raw role check'.split()]+[num,f['page'],f['source_id'],f['id'],period]
            out['抽出明細'].append(line)
            if f['role']=='代表' and not f['review_required']:
                out['代表値'].append(line)
                months[(num,f['id'])]=int((f.get('period_end_month') or '0').replace('-',''))
        for p in v['pages']:
            out['本文要旨'].append([num,p['page'],p['heading'],' / '.join(p['topics']),p['synopsis'],p['caution'],p['text_type']])
        for s in v['sources']:
            if s['kind'] not in ('chart','table'):continue
            out['図表一覧'].append([num,s['page'],s['source_id'],'表' if s['kind']=='table' else 'グラフ',s['name'],len(s['fact_ids']),s.get('note',''),'要確認' if s.get('review_required',True) else '照合済'])
            for j,r in enumerate(s.get('rows') or [],1):out['表データ'].append([num,s['page'],s['source_id'],s['name'],j]+r)
        for c in v.get('entities',[]):out['関連会社'].append([num]+[c[k] for k in 'page code entity segment fiscal_period source_id'.split()])
        for c in v.get('reconciliation',[]):out['増減照合'].append([num]+[c[k] for k in 'page entity metric previous_period current_period previous_value current_value reported_change calculated_change gap unit fact_id'.split()])
    fav=['グループ修正利益','修正ROE','グループ新契約価値','新契約マージン','グループESR','EV','グループ・コア利益','1株当たり配当金']
    # 最初に直近実績の主要指標を並べ、将来の見通しと目標は分ける。
    def rank(r):
        basis={'実績':0,'見通し':1,'目標':2}.get(r[4],3)
        return (r[12],r[0] not in fav,basis,-months[(r[12],r[15])],
                fav.index(r[0]) if r[0] in fav else 0,r[5],r[0],r[3])
    out['代表値'].sort(key=rank)
    return out,links

SUMMARY='財務三表'
SUMMARY_ROWS={
    8:'REVENUE',9:'GROSS_PROFIT',10:'OP_PROFIT',11:'ORD_REVENUE',
    12:'ORD_PROFIT',13:'PRETAX_PROFIT',14:'NET_INCOME',15:'NET_PARENT',
    17:'CASH_EQUIV',18:'TOTAL_ASSETS',19:'TOTAL_LIABILITIES',
    20:'REDEEMABLE_NCI',21:'TOTAL_EQUITY',22:'PARENT_EQUITY',
    24:'CF_OPERATING',25:'CF_INVESTING',26:'CF_FINANCING',27:'CAPEX',
}
INTERIM=('Q1_YTD','H1_YTD','Q3_YTD')

def summary_values(facts):
    """同じ決算期・期間区分の連結実績を公表日順に採用する。単独四半期からの推定はしない。"""
    rows=[v for v in facts if v[3] in international.NAMES and v[9] in ('FY',*INTERIM)
          and v[12:15]==['実績','連結','全社'] and v[18]=='採用' and v[16] and v[17]]
    periods={};selected={};latest=''
    if rows:
        lead=max(rows,key=lambda v:(v[8],v[16]))
        unit=period_policy.money(lead[0])
        month=int(lead[8][5:7])
        for v in rows:
            if v[:2]!=lead[:2]:raise ValueError('財務三表に別の会社の数値が含まれています')
            if tuple(v[6:8])!=unit or v[15]!=lead[15]:continue
            year=int(v[8][:4]);season=v[9];metric=v[3]
            if period_policy.sec(v[0]):
                if not period_policy.check(v):continue
                from datetime import date
                cut=date.fromisoformat(v[11])
            else:
                end,start,cut=international.dates(v[0],year,month,season)
                left='' if metric in international.BALANCE else start.isoformat()
                if (v[8]!=end.isoformat() or v[10]!=left or v[11]!=cut.isoformat() or v[16]<v[11]):continue
            periods[year,season]=sheetkit.serial(cut)
            key=year,season,metric
            if key not in selected or v[16]>selected[key][0]:selected[key]=(v[16],v[5])
            elif v[16]==selected[key][0]:selected[key]=(v[16],'重複')
            latest=max(latest,v[16])
    # 欠けた年度を詰めず、同じ決算年度の累計だけを右側に並べる。
    annual=max((y for y,s in periods if s=='FY'),default=0)
    interim=max((y for y,s in periods if s in INTERIM),default=0)
    slots=[(annual-k,'FY') for k in (2,1,0)]+[(interim,s) for s in INTERIM]
    cells={}
    for n,key in SUMMARY_ROWS.items():
        cells[f'B{n}']=international.NAMES[key];cells[f'C{n}']=key
    for letter,period in zip('DEFGHI',slots):
        cells[letter+'6']=periods.get(period,'')
        for n,key in SUMMARY_ROWS.items():
            cells[letter+str(n)]=selected.get((*period,key),('',''))[1]
    cells['B29']=('収録資料の最終公表日　'+latest+'　　同じ公表日の採用値が複数ある場合は「重複」と表示し、加算しません。'
                  if latest else '比較できる連結実績がありません。「抽出明細」と原本を確認してください。')
    return cells

def summary_sheet(data,company,facts):
    xml=ET.fromstring(data)
    lookup={c.get('r'):c for c in xml.iter(X+'c')}
    cells=summary_values(facts)
    unit=' '.join(period_policy.money(company['issuer_id']))
    cells['B2']=f"{company['name']}（{company['code']}）　｜　財務三表　｜　{unit}"
    cells['B3']='作成時点の連結実績　｜　PL・CF は通期または期首からの累計、BS は各期末の残高。空欄は対象外または未収録です。'
    cells['B4']=''
    for addr,value in cells.items():put(lookup[addr],value)
    if period_policy.sec(company['issuer_id']):
        put(lookup['B28'],'出典は「数値明細」の原文タグ・提出書類と「資料一覧」のSEC原文を確認してください。設備等の取得支出は負の値です。')
    return dump(xml)

def version():
    paths=[Path(__file__),TEMPLATE,Path(standard.__file__),Path(special.__file__),Path(sheetkit.__file__),TEMPLATE.with_name('cols.json')]
    return hashlib.sha256(international.version().encode()+b''.join(p.read_bytes() for p in paths)).hexdigest()[:16]

def write_workbook(path,company,docs,*,sec_rows=None):
    sec=sec_rows is not None
    facts=list(sec_rows or [])
    def collect():
        for d in docs:
            if sec:
                yield d
                continue
            if company['issuer_id'] in international.PROFILES:
                facts.extend(international.extract_rows(d,company))
            else:facts.extend(standard.extract_rows(d,company))
            facts.extend(special.extract_rows(d,company))
            yield d
    rows,links=rows_for(collect())
    if sec:
        for v in rows['資料一覧']:
            v[5:8]=['SEC原文','JSON','']
            v[8:11]=['','','']
            v[12:14]=['','']
    order_ids=[m[0] for m in sheetkit.SPEC['metrics']+international.EXTRA+special.METRICS]
    facts.sort(key=lambda v:(-int(v[8][:4]),v[12]!='実績',{'FY':0,'Q3_YTD':1,'H1_YTD':2,'Q1_YTD':3}.get(v[9],4),order_ids.index(v[3]),v[16]))
    with ZipFile(TEMPLATE) as z,ZipFile(path,'w',compression=ZIP_DEFLATED) as out:
        names=ET.fromstring(z.read('xl/workbook.xml')).find(X+'sheets')
        for k in z.namelist():
            if sec and k=='xl/workbook.xml':
                wb=ET.fromstring(z.read(k))
                for ws in wb.find(X+'sheets'):
                    if ws.get('name') not in ('数値明細','資料一覧',SUMMARY):
                        ws.set('state','hidden')
                out.writestr(k,dump(wb));continue
            if k=='xl/tables/table1.xml':
                out.writestr(k,sheetkit.resize(z.read(k),len(facts)));continue
            if k=='xl/worksheets/sheet1.xml':
                out.writestr(k,sheetkit.fill(z.read(k),facts,company=company));continue
            if not k.startswith('xl/worksheets/sheet'):
                out.writestr(k,z.read(k));continue
            name=names[int(re.search(r'sheet(\d+)',k)[1])-1].get('name')
            if name==SUMMARY:
                out.writestr(k,summary_sheet(z.read(k),company,facts));continue
            sheet=ET.fromstring(z.read(k));body=sheet.find(X+'sheetData')
            header=body.find(X+'row[@r="6"]');proto=body.find(X+'row[@r="7"]');body.remove(proto)
            labels,widths,title,note=SPECS[name];labels=labels[:];widths=widths[:]
            values=rows[name]
            if len(values)>1048570:raise ValueError(f'{name} がExcelの行数上限を超えています。別の保存先へ分けてください。')
            put(body.find(X+'row[@r="2"]')[0],f"{company['name']}（{company['code']}）　｜　{title}")
            if sec and name=='資料一覧':
                note='米国SECの提出書類。G列は公式の原文、H列は数値と出典を含むローカルJSON。金額は百万USDです。'
            put(body.find(X+'row[@r="5"]')[0],note if values else 'この会社の取得済み資料に該当データはありません。')
            width=max([len(labels)]+[len(row) for row in values])
            while len(labels)<width:
                i=len(labels)+2;labels.append(f'列{i-6}');widths.append(23)
                ET.SubElement(sheet.find(X+'cols'),X+'col',min=str(i),max=str(i),width='23',customWidth='1')
                tr=body.find(X+'row[@r="2"]');ET.SubElement(tr,X+'c',r=col(i)+'2',s=tr[0].get('s'))
            for j,label in enumerate(labels):
                c=header[j] if j<len(header) else ET.SubElement(header,X+'c',r=col(j+2)+'6',s=header[-1].get('s'))
                put(c,label)
            header.set('ht','14')
            for i,vals in enumerate(values,7):
                row=ET.SubElement(body,X+'row',r=str(i),customHeight='1')
                height=14
                for j,v in enumerate(vals):
                    if v=='' or v is None:continue
                    src=proto[min(j,len(proto)-1)]
                    c=ET.SubElement(row,X+'c',r=col(j+2)+str(i),s=src.get('s','2'))
                    if name=='増減照合' and j in (9,10):
                        formula=src.findtext(X+'f')
                        if not formula:raise ValueError('検算式がありません')
                        c.set('t','n');ET.SubElement(c,X+'f').text=re.sub('([A-Z]+)7',lambda m:m[1]+str(i),formula)
                        ET.SubElement(c,X+'v').text=str(v)
                    else:put(c,v)
                    if isinstance(v,str):
                        lines=sum(max(1,math.ceil(sum(2 if unicodedata.east_asian_width(x) in 'AFW' else 1 for x in a)/max(6,(widths[j]-1)*.93))) for a in v.splitlines())
                        if lines>1:height=max(height,lines*16+4)
                row.set('ht',str(min(408,height)))
            if values:
                auto=ET.Element(X+'autoFilter',ref='B6:'+col(width+1)+str(len(values)+6))
                body.addnext(auto)
                if name=='資料一覧':
                    a=ET.Element(X+'hyperlinks')
                    rels=ET.Element(REL+'Relationships',nsmap={None:REL[1:-1]})
                    for ix,pair in enumerate(links,7):
                        for cl,file in zip(('G','H','I'),pair):
                            if sec and cl=='I':continue
                            ref=cl+str(ix);rid='link'+ref
                            ET.SubElement(a,X+'hyperlink',{'ref':ref,R+'id':rid,'tooltip':file})
                            ET.SubElement(rels,REL+'Relationship',Id=rid,Type=R[1:-1]+'/hyperlink',Target=file if sec and cl=='G' else quote(file,safe='/-._~'),TargetMode='External')
                    auto.addnext(a)
                    out.writestr('xl/worksheets/_rels/'+k.split('/')[-1]+'.rels',dump(rels))
            out.writestr(k,dump(sheet))

def verify(path,expected,totals):
    with ZipFile(path) as z:
        if z.testzip():raise ValueError('Excelの一部が破損しています')
        sheet_names=[s.get('name') for s in ET.fromstring(z.read('xl/workbook.xml')).find(X+'sheets')]
        if sheet_names!=['数値明細',*SPECS,SUMMARY]:raise ValueError('会社Excelのシート構成が違います')
        summary=ET.fromstring(z.read('xl/worksheets/sheet10.xml'))
        links=ET.fromstring(z.read('xl/worksheets/_rels/sheet2.xml.rels'))
        expected=set(expected)|{'TXT/'+n[4:-4]+'.txt' for n in expected if n.startswith('PDF/')}
        if {unquote(a.get('Target')) for a in links}!=expected or len(links)!=len(expected):
            raise ValueError('原本・JSON・TXTへのリンクに不足があります')
        for k,field in [(2,'documents'),(3,'primary'),(4,'facts'),(5,'pages')]:
            blob=z.read(f'xl/worksheets/sheet{k}.xml')
            if blob.count(b'<x:row ')-5!=totals[field]:raise ValueError(sheet_names[k-1]+' とJSONの件数が違います')
    rows=read_table(path)
    actual={c.get('r'):c for c in summary.iter(X+'c')}
    for addr,value in summary_values(rows).items():
        if addr not in actual or sheetkit._literal(actual[addr],[])!=value:
            raise ValueError(f'財務三表と数値明細が一致しません　{addr}')
    totals.update(normalized=len(rows),adopted=sum(v[18]=='採用' for v in rows))
    return totals
