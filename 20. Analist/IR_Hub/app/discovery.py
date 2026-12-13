"""未登録の資料の抽出規則。未確認値は承認済みの数値から分離する。"""
import re
from numbers_ir import norm, inside, number, NUM
from layouts import ev_grids,returns_series

UNIT = re.compile(r"(%(?:pt|ポイント)?|兆円|億円|百万円|千円|万円|円|万件|件|万人|人|年分|倍|bps|ポイント)",re.I)
TIME = re.compile(r"(?:(?:20)?\d{2}[年/]\s*\d{1,2}(?:月期|月末|期|末)(?:\s*(?:[1-4]Q累計|中間期|上半期|下半期|第.四半期))?|(?:20)?\d{2}年度|前年同期|前期末|前期|当期末|当期|通期|中間期)")
WORD = re.compile(r'[一-龥ぁ-ゟァ-ヶA-Za-z]{2,}')
def strval(a):
    return norm(a or "").strip().replace("\n","")
def period_type(a):
    if re.search("感応度|シナリオ",a):return "感応度候補"
    if re.search("見通|予想|見込|計画",a):return "見通し候補"
    if re.search("目標",a):return "目標候補"
    if re.search("増減|前期比|同比|前年同期比",a):return "増減候補"
    return "要確認"

def slot(t,entity,metric,period,unit,basis,case=''):
    return dict(entity=entity,metric=metric[:140],period=period[:100],unit=unit,basis=basis,
                qualifier='約' if t['left'].endswith('約') else '',comparison='',scenario=case,
                anchor=t['box'])

def intersects(a,b):
    area=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
    return area/max(1,min((a[2]-a[0])*(a[3]-a[1]),(b[2]-b[0])*(b[3]-b[1])))
def bbox(lst,pad,w,h):
    return [max(0,min(t[0] for t in lst)-pad),max(0,min(t[1] for t in lst)-pad),
            min(w,max(t[2] for t in lst)+pad),min(h,max(t[3] for t in lst)+pad)]
def amount_grid(table,ts,entity,unit,context):
    """単位行・複数期が一つのセルにある短信、あるいは階層科目の貸借・損益表を再構成。"""
    grid=table["rows"]
    width=len(grid[0])
    dims=("兆円","億円","百万円","千円","円","円銭","%","%pt","株","倍","件")
    valid=re.compile(r"^(?:約)?[△▲▼+-]?\s*\d[\d.,]*(?:%pt|%|億円|百万円|円|件|倍)?$")
    def lines(val):return [norm(s).replace(' ','').strip() for s in (val or '').splitlines() if s.strip()]
    rowout=[]; slots=[];heads=['']*width;units=['']*width
    div=False
    pre=norm(context).replace(' ','')
    # 欄外の前期／当期の日付を複数行の期間見出しから推定する。
    dts=[re.findall(r'20\d{2}年\d{1,2}月\d{1,2}日',s) for s in pre.splitlines()]
    dts=[s for s in dts if len(s)==2]
    pair=None
    if len(dts)>=2 and '自' in pre and '至' in pre:
        pair=['〜'.join(x) for x in zip(dts[-2],dts[-1])]
    elif dts:pair=dts[-1]
    for j,row in enumerate(grid):
        parts=[lines(a) for a in row]
        tags=parts[0] if parts else []
        time_rows=bool(tags) and all(TIME.search(q) or q in ('通期','上半期','下半期','中間期') for q in tags)
        new_units=False
        for k,col in enumerate(parts):
            if col and col[0] in dims:
                units[k]=col.pop(0).replace("円銭","円");new_units=True
        if new_units:rowout.append([a or '' for a in units])
        cleanrow=[''.join(c) for c in parts]
        if not any(cleanrow):continue
        numeric=[k for k,c in enumerate(parts) if k and c and any(valid.fullmatch(v) for v in c)]
        if not numeric:
            rowout.append(cleanrow)
            if '年間配当金' in cleanrow:div=True
            if sum(bool(c) for c in cleanrow)>1 or div or (not cleanrow[0] and any(cleanrow[1:])):
                for k,c in enumerate(cleanrow):
                    if c:heads[k]=c
            continue
        if time_rows and all(len(c)<=len(tags) for c in parts):
            for z in range(len(tags)):rowout.append([c[z] if z<len(c) else '' for c in parts])
        else:rowout.append([' / '.join(c) for c in parts])
        label=next((s for s in reversed(cleanrow[:numeric[0]]) if WORD.search(s) or TIME.search(s)),None)
        if not label:continue
        for k in numeric:
            cb=table['cells'][j][k]
            if not cb:continue
            allvals=[q for q in parts[k] if valid.fullmatch(q)]
            pts=sorted([t for t in ts if inside(t,cb)],key=lambda t:t['y'])
            if len(pts)!=len(allvals):continue
            for z,t in enumerate(pts):
                q=allvals[z]
                if len(allvals)>1 and not time_rows:continue
                try:
                    num=NUM.search(q.replace(' ',''))
                    if not num or number(num[0])!=t['value']:continue
                except ValueError:continue
                u=UNIT.search(q)
                us=u[0] if u else units[k]
                if not us:
                    explicit=re.search(r'[(（](%pt|%|兆円|億円|百万円|千円|円|件|人|株|倍)[)）]',heads[k]+label)
                    us=explicit[1] if explicit else unit
                if time_rows:
                    if z>=len(tags):continue
                    dt=tags[z];metric=heads[k] or next((x for x in reversed(heads[:k]) if x),'')
                    if not metric:metric='列'+str(k+1)
                    if div:metric='1株当たり配当金・'+metric
                    if units[k]=='%' and not heads[k]:metric+=' 増減率'
                    if dt=='通期' and re.search('予想|見通',pre):dt+='（予想）'
                else:
                    metric=label
                    if heads[k] and not valid.fullmatch(heads[k]):dt=heads[k]
                    elif pair and k>=width-2:dt=pair[k-width+2]
                    else:dt='不明（列'+str(k+1)+'）'
                slots.append(slot(t,entity,metric,dt,us,period_type(dt+' '+metric)))
    return rowout,slots

def automatic(layout,tokens,tables,text,entity):
    w,h=layout.width,layout.height
    units=set(re.findall(r"(?:単位\s*[: ]*|\()([兆億万千百]*円)\)?",norm(text)))
    unit=next(iter(units)) if len(units)==1 else '不明'
    groups=ev_grids(tokens,text,w,h,slot,layout,entity) if w>h else []
    if not groups and w>h:groups=returns_series(tokens,text,w,h,slot,entity)
    used={tuple(v['anchor']) for g in groups for v in g['slots']}
    def register(name,kind,box,slots,rows=None):
        if any(intersects(g['box'],box)>.62 for g in groups if g.get('box')):return
        groups.append(dict(name=name[:120],kind=kind,box=box,slots=slots,rows=rows or [],
                           note="自動検出。範囲、系列、符号、期間・単位は原本で要確認。"))
        used.update(tuple(s["anchor"]) for s in slots)
    # 罫線が作る空枠、文字の少ない飾りと、グラフを分断した疑似表を除く。
    for table in tables:
        box=[v*z for v,z in zip(table['bbox_ratio'],(w,h,w,h))]
        rows=[[strval(v) for v in r] for r in table['rows']]
        if len(rows)<2 or not rows[0] or len(rows[0])>60:continue
        ts=[t for t in tokens if inside(t,box)]
        if len(ts)<2 or sum(bool(WORD.search(''.join(row))) for row in rows)<2:continue
        if sum(bool(v) for row in rows for v in row)<len(rows)*len(rows[0])*.29:continue
        if any(re.search(r'\d,$',v) for r in rows for v in r): continue
        context=''
        if box[1]>4:
            context=layout.crop((0,max(0,box[1]-74),w,box[1]),strict=False).extract_text() or ''
        filled,slots=amount_grid(table,ts,entity,unit,context)
        if not slots and len(ts)<5:continue
        if not filled:continue
        label=" / ".join(v for v in rows[0] if v and not NUM.fullmatch(v)) or '罫線表'
        if len(rows)>5 and not rows[0][0]=='項目' and context:
            label=next((r[:60] for r in context.splitlines() if any(m in r for m in ['計算書','対照表','内訳','明細'])),label)
        register(label,'table',bbox([box],4,w,h),slots,filled)
    # 罫線なしの比較表。複数の数値列が3行以上ほぼ同じ右端に並ぶ場合に限る。
    byline=[]
    for t in tokens:
        if not (.055*h<t['y']<.964*h) or any(inside(t,g['box']) for g in groups):continue
        if not byline or abs(t['y']-byline[-1][0]['y'])>2.1:byline.append([])
        byline[-1].append(t)
    blocks=[]
    for line in byline:
        line.sort(key=lambda t:t["x"])
        if not 2<=len(line)<=18 or not WORD.search(line[0]['left']):continue
        if any('/' in t['right'][:1] or t['right'].startswith(('年','期','月','Q')) for t in line):continue
        prev=blocks[-1][-1] if blocks else []
        if len(prev)==len(line) and line[0]['y']-prev[0]['y']<h*.073 and all(abs(a['box'][2]-b['box'][2])<w*.031 for a,b in zip(line,prev)):
            blocks[-1].append(line)
        else:blocks.append([line])
    for block in blocks:
        if len(block)<3:continue
        y=block[0][0]['y'];xx=block[-1][-1]['x']
        box=[0,max(.02*h,y-min(52,h*.084)),min(w,xx+w*.08),min(h,block[-1][0]['box'][3]+6)]
        pre=layout.crop((box[0],box[1],box[2],y-5),strict=False).extract_text() or ''
        periods=TIME.findall(norm(pre))
        headers=periods[:len(block[0])] if len(periods)==len(block[0]) else [f'要確認 列{k+1}' for k in range(len(block[0]))]
        rows=[['項目']+headers];slots=[]
        for line in block:
            label=line[0]['left'].strip()
            rows.append([label]+[t['raw'] for t in line])
            for t,key in zip(line,headers):
                u=UNIT.match(t['right'])
                slots.append(slot(t,entity,label,key,u[0] if u else unit,period_type(key)))
        register('比較表候補 '+rows[1][0],'table',box,slots,rows)
    # ベクトル棒・円・線と複数数値が共存するスライド領域。軸や注釈が不明な値は推定しない。
    if w>h:
        shapes=[]
        for r in layout.rects+layout.curves+layout.lines:
            a,b,c,d=[r[k] for k in ('x0','top','x1','bottom')]
            if a<0 or b<h*.14 or d>h*.965 or c>w or c-a>w*.86 or d-b>h*.8:continue
            if max(c-a,d-b)<9 or (c-a<3 and d-b<16):continue
            if r.get('non_stroking_color') in [(1,1,1),(1,)] and not r.get('stroke'):continue
            shapes.append([a,b,c,d])
        partitions=[(0,w)]
        if len(shapes)>=6:
            def cost(x):
                return sum(1 for a,b,c,d in shapes if a<x<c and d-b>6)+abs(x-w*.5)/w
            x=min(range(round(w*.37),round(w*.64),4),key=cost)
            if cost(x)<1.2 and min(sum(v[2]<x for v in shapes),sum(v[0]>x for v in shapes))>=3:partitions=[(0,x),(x,w)]
        for x0,x1 in partitions:
            rects=[v for v in shapes if x0<=(v[0]+v[2])/2<x1]
            tt=[t for t in tokens if x0<t['x']<x1 and .22*h<t['y']<.94*h and tuple(t['box']) not in used]
            if len(rects)<3 or len(tt)<4: continue
            if not any(r[3]-r[1]>.08*h for r in rects):continue
            ts=[t for t in tt if not t['right'].startswith(('/','年','月','Q','期')) and not t['left'].endswith('/')]
            if len(ts)<3:continue
            box=[x0,max(h*.12,min(r[1] for r in rects)-.14*h),x1,min(h*.97,max(max(r[3] for r in rects),max(t['box'][3] for t in tt))+.06*h)]
            titles=layout.crop((x0,box[1],x1,min(box[1]+h*.12,box[3])),strict=False).extract_text() or ''
            label=next((s.strip() for s in titles.splitlines() if WORD.search(s)),'図表候補')
            # 数字と同じx座標の下に期間ラベルが一つある場合のみ対応付ける。
            axes=[t for t in tt if t['right'].startswith(('年度','年末','年3月期','期')) or re.match(r'/\d+(?:末|期)',t['right'])]
            slots=[]
            for t in ts:
                if not inside(t,box):continue
                ax=[r for r in axes if abs(r['x']-t['x'])<w*.034 and r['y']>t['y']]
                tm=TIME.search(ax[0]['raw']+ax[0]['right']) if len(ax)==1 else None
                u=UNIT.match(t['right'])
                if not tm and not u:continue
                slots.append(slot(t,entity,label,tm[0] if tm else '不明',u[0] if u else unit,'系列要確認',t['left'][-14:]))
            register(label,'chart',box,slots)
    nearby=[]
    for t in tokens:
        if tuple(t['box']) in used: continue
        u=UNIT.match(t['right'].lstrip())
        if not u:continue
        label=re.split(r'[。、。▶◆■•]',t['left'])[-1].strip()
        if not WORD.search(label):continue
        times=TIME.findall(label)
        tm=TIME.search(times[-1]) if times else None
        nearby.append(slot(t,entity,label,(tm[0] if tm else '不明'),u[0],period_type(label+t['right'])))
    if nearby:groups.append(dict(name='本文の数値候補',kind='text',box=None,slots=nearby,note='直前の語句を保持。指標と期間は原本確認が必要。'))
    return groups
