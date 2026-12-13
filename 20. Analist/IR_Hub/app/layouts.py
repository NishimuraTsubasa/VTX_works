"""会社別比較表と株主還元グラフ。ページ番号・過去データに依存せず、見出しと数値の並びで判定。"""
from numbers_ir import norm
import re

def ev_grids(tokens,text,w,h,slot,layout,default_entity='要確認'):
    source=norm(text)
    if not all(k in source for k in ('新契約マージン','修正純資産','保有契約価値','増減','億円')):return []
    grouped=[]
    for t in tokens:
        if not grouped or abs(t['y']-grouped[-1][0]['y'])>1.8:grouped.append([])
        grouped[-1].append(t)
    for line in grouped:line.sort(key=lambda v:v['x'])
    match=re.findall(r'^([^\n]{0,36}?)\s*(\d{2,4}/\d{1,2}末)\s+(\d{2,4}/\d{1,2}末)\s*増減',source,re.M)
    starts=[i for i,line in enumerate(grouped) if len(line) in (3,6) and re.search(r'(?:EV|Lifeグループ)\s*$',line[0]['left'])]
    if not starts or len(starts)!=len(match):return []
    results=[]
    for ix,(start,(entity,before,after)) in enumerate(zip(starts,match)):
        entity=entity.strip() or default_entity
        if entity in ['(億円)','億円']:entity=default_entity
        if len(entity)>26:continue
        first=grouped[start];double=len(first)==6
        if double and '新契約価値' not in first[3]['left']:continue
        lines=grouped[start:starts[ix+1] if ix+1<len(starts) else None]
        for side in [0,1]:
            matches=[]
            for row in lines:
                if double:parts=[t for t in row if (t['x']>=w*.50)==bool(side)]
                else:parts=row
                if len(parts) not in (2,3):continue
                label=parts[0]['left'].strip()
                if not label:
                    xx=parts[0]['box'][0];yy=parts[0]['y']
                    chars=[c for c in layout.chars if (w*.476 if double and side else 0)<=c['x0']<xx and abs((c['top']+c['bottom'])/2-yy)<h*.012]
                    label=norm(''.join(c['text'] for c in sorted(chars,key=lambda z:z['x0']))).replace(' ','')
                if not side:
                    if row is first:label='EV'
                    elif '修正純資産' in label:label='修正純資産相当額'
                    elif '保有契約価値' in label:label='保有契約価値相当額'
                    elif '為替レート' in label:label='換算レート'
                    else:continue
                else:
                    found=next((s for s in ['新契約価値','新契約マージン','うち個人保険','うち団体保険・団体年金','うちMOCE','為替レート'] if s in label),None)
                    if not found:continue
                    label=found
                if 'レート' in label:
                    ccy=re.search(r'円/([^)]{1,7})\)',parts[0]['left'])
                    unit='円/'+ccy[1] if ccy else '要確認'
                else:unit='%' if 'マージン' in label else '億円'
                matches.append((label,unit,parts))
            if len(matches)<2:continue
            y0=matches[0][2][0]['y'];y1=matches[-1][2][0]['box'][3]
            # 新契約の期表記は上半期／通期等の表見出しで判別。
            allpairs=re.findall(r'(\d{2,4}/\d{1,2}期)\s*([1-4]Q累計|上半期)?',source)
            if side:
                dates=['比較期','当期']
                if len(allpairs)==2*len(starts):dates=[''.join(t) for t in allpairs[2*ix:2*ix+2]]
            else:dates=[before,after]
            slots=[];rows=[['項目','単位',*dates,'増減','増減単位']]
            for label,unit,parts in matches:
                rows.append([label,unit]+[p['raw'] for p in parts]+(['',''] if len(parts)==2 else ['%pt' if unit=='%' else unit]))
                for j,t in enumerate(parts):
                    s=slot(t,entity,label+('の増減' if j==2 else ''),dates[min(1,j)],'%pt' if j==2 and unit=='%' else unit,'公表増減候補' if j==2 else '実績候補')
                    if j==2:s['comparison']=dates[0]
                    slots.append(s)
            box=[w*(.476 if side else .065) if double else .124*w,max(y0-h*(.109 if double else .133),h*.13),
                 w*(.95 if side else .474) if double else .911*w,min(h*.96,y1+h*.016)]
            results.append(dict(name=entity+('の新契約価値とマージン' if side else 'のEVと内訳'),kind='table',box=box,slots=slots,rows=rows,note='見出しと左右の数値列から復元。会社・比較期・換算レート・増減の確認が必要。'))
    return results

def returns_series(tokens,text,w,h,slot,entity):
    txt=re.sub(r'\s','',norm(text))
    if not all(k in txt for k in ('配当総額','自己株式取得','配当金','グループ修正利益')):return []
    yrs=[t for t in tokens if re.match(r'/3期',t['right']) and t['y']>h*.6 and len(t['raw']) in (2,4)]
    if len(yrs)<6:return []
    baseline=max(yrs,key=lambda v:sum(abs(t['y']-v['y'])<3 for t in yrs))
    ticks=sorted([t for t in yrs if abs(t['y']-baseline['y'])<=3],key=lambda t:t['x'])
    if len(ticks)<6 or any(b['value']-a['value']!=1 for a,b in zip(ticks,ticks[1:])):return []
    step=(ticks[-1]['x']-ticks[0]['x'])/(len(ticks)-1)
    if step<8 or any(abs(b['x']-a['x']-step)>step*.15 for a,b in zip(ticks,ticks[1:])):return []
    values=[];last=ticks[-1]
    for i,t in enumerate(ticks):
        cx=t['x']+step*.25
        col=[s for s in tokens if abs(s['x']-cx)<.39*step and h*.35<s['y']<t['y']-h*.016]
        col.sort(key=lambda s:s['y'])
        if len(col) not in (2,3) or abs(col[0]['value'])>500 or any(abs(s['value'])<100 for s in col[1:]):continue
        dt=t['raw']+'/3期';kind='見通し候補' if t==last and '予想' in txt else '要確認'
        for m,s,u in [('1株当たり配当金',col[0],'円/株'),('株主配当総額',col[-1],'億円')]+([('自己株式取得',col[1],'億円')] if len(col)==3 else []):
            values.append(slot(s,entity,m,dt,u,kind))
        p=[s for s in tokens if abs(s['x']-cx)<.39*step and t['y']+h*.02<s['y']<t['y']+h*.067 and s['value']>500]
        if len(p)==1:values.append(slot(p[0],entity,'グループ修正利益',dt,'億円',kind))
    if len(values)<len(ticks)*1.5:return []
    return [dict(name='配当・自己株式取得の推移',box=[w*.016,max(h*.24,min(v['anchor'][1] for v in values)-h*.024),w*.996,h*.94],
           kind='chart',slots=values,note='3月期の軸・凡例・数字の上下関係から系列を推定。株式分割、予想と実績の境界、欄外注記を照合。')]
