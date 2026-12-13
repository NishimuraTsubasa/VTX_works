"""企業別 tblFacts を統合。比較表の表示はExcelの関数で更新可能。"""
from __future__ import annotations
from calendar import monthrange
from copy import deepcopy
from datetime import date,datetime,timedelta
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
import hashlib,os,re,shutil,tempfile,uuid
from lxml import etree as ET
from storage import Repository,read,save,lock,file_hash,content,JST
import sheetkit as sk
from sheetkit import X,cache,serial,dump
import special,international

TEMPLATE=Path(__file__).with_name('market.xlsx')
NAME='Universe_Comparison.xlsx'
MISSING='—'

def metrics():
    result=[r[:6]+['百万','各社通貨'] for r in sk.SPEC['metrics']+international.EXTRA]
    for r in special.METRICS:
        if r[0] in ('INS_ADJ_ROE','INS_ESR','INS_NEW_BUSINESS_MARGIN'):units=['%','該当なし']
        elif r[0]=='DPS':units=['円/株','JPY']
        else:units=['百万円','JPY']
        result.append(r+units)
    return result

def collect(output,companies,cfg):
    facts=[];issuers=[]
    if not companies:raise ValueError('会社を登録してください')
    for co in companies:
        repo=Repository(output,co,cfg)
        if not repo.xlsx.exists():
            if any((repo.base/'JSON').glob('*/*.json')):raise ValueError(co['code']+' の台帳を再構築してください')
            continue
        with lock(repo.admin):
            repo.load()
            if repo.updated:raise ValueError(co['code']+' の設定が変わりました。原本から再構築してください')
            if repo.state.get('book_hash') and file_hash(repo.xlsx)!=repo.state['book_hash']:
                raise ValueError(co['code']+' の台帳が変更されています。別名保存後、再構築してください')
            if repo.state.get('book_id') and repo.book_id()!=repo.state['book_id']:
                raise ValueError(co['code']+' の台帳が古いため再構築してください')
            rows=sk.read_table(repo.xlsx)
        if any(r[0]!=co['issuer_id'] or r[1]!=co['code'] for r in rows):
            raise ValueError('企業IDの不一致　'+co['code'])
        facts.extend(rows)
        note='標準化 '+str(len(rows))+' 件' if rows else '標準化待ち。会社別の「抽出明細」を参照'
        issuers.append([co[k] for k in ('issuer_id','code','name','industry','fiscal_end_month','accounting')]+[note,international.money(co['issuer_id'])[1]])
    return facts,issuers

def closing(y,m):
    return date(y,m,monthrange(y,m)[1])

def delta(x,y):
    if isinstance(x,(float,int)) and isinstance(y,(float,int)):
        return y-x,(y-x)/x if x>0 else 'n.a.'
    return MISSING,'n.a.'

def snapshot(rows,issuers,cutoff):
    """Excel初回表示用に、会計基準と連結範囲が一致した実績を選択。通期がない場合は最新の累計期。"""
    meta={r[0]:r for r in issuers}
    nature={r[0]:r[3] for r in metrics()}
    indexed={}
    lag={'FY':0,'Q3_YTD':3,'H1_YTD':6,'Q1_YTD':9}
    usable=[v for v in rows if v[9] in lag and v[12]=='実績' and v[18]=='採用' and v[16]<=cutoff.isoformat()]
    season='FY' if any(r[9]=='FY' for r in usable) or not usable else max(usable,key=lambda v:v[11])[9]
    for r in rows:
        if r[9]!=season or r[12:15]!=['実績','連結','全社'] or tuple(r[6:8])!=international.money(r[0]):continue
        if r[18]!='採用' or not r[17] or r[16]>cutoff.isoformat():continue
        if r[0] not in meta or r[15]!=meta[r[0]][5]:continue
        year=int(r[8][:4]);month=meta[r[0]][4]
        end,start,cut=international.dates(r[0],year,month,season)
        if r[8]!=end.isoformat() or r[11]!=cut.isoformat():continue
        left='' if nature.get(r[3])=='時点' else start.isoformat()
        if r[10]!=left:continue
        k=r[0],r[3],year
        if k not in indexed or indexed[k][1]<r[16]:indexed[k]=(r[5],r[16],1)
        elif indexed[k][1]==r[16]:indexed[k]=('重複',r[16],indexed[k][2]+1)
    year=max((k[2] for k in indexed),default=max((int(v[8][:4]) for v in rows if v[12]=='実績'),default=cutoff.year))
    suitable={k[0] for k in indexed if k[2]==year}
    lead=next((r for r in issuers if r[0] in suitable),issuers[0])
    def series(issuer_id,key):
        return [indexed.get((issuer_id,key,y),(MISSING,'',0)) for y in range(year-2,year+1)]
    return year,lead,series,season

def expand(t,count):
    if count==20:return
    if count>1048540:raise ValueError('企業数がシート上限を超えています')
    body=t.find(X+'sheetData');base=body.find(X+'row[@r="29"]')
    def move(row,n):
        row.set('r',str(n))
        for c in row:
            c.set('r',re.sub(r'\d+$',str(n),c.get('r')))
            f=c.find(X+'f')
            if f is not None:f.text=re.sub(r'(?<!\w)(\$?[A-Z]+)29(?!\d)',lambda m:m[1]+str(n),f.text)
    for row in list(body):
        if count+9<int(row.get('r'))<=29:body.remove(row)
        elif int(row.get('r'))>29:move(row,int(row.get('r'))+count-20)
    prev=base
    for n in range(30,10+count):
        row=deepcopy(base);move(row,n);prev.addnext(row);prev=row

def summary(data,tab,issuers,model,cutoff):
    year,lead,series,season=model
    t=ET.fromstring(data)
    if tab==2:expand(t,len(issuers))
    cells={c.get('r'):c for c in t.find(X+'sheetData').iter(X+'c')}
    def stage(address,v):cache(cells[address],v)
    if tab==1:
        values={'C5':lead[0],'D5':lead[2],'F5':year,'H5':lead[4],'C6':serial(cutoff),'E6':'最新','H6':lead[5],'C7':season,'H7':lead[7]}
        for address,v in values.items():stage(address,v)
        for col,y in zip('DEF',range(year-2,year+1)):
            for n in (9,22,27):stage(col+str(n),serial(international.dates(lead[0],y,lead[4],season)[0]))
        results={}
        for n,m in enumerate(sk.SPEC['metrics'],10):
            row=series(lead[0],m[0]);values=[v[0] for v in row];results[n]=values
            stage('B'+str(n),m[1]);stage('B'+str(n+18),m[1]);stage('C'+str(n+18),m[3])
            for col,(amount,published,count) in zip('DEF',row):
                stage(col+str(n),amount);stage(col+str(n+18),serial(published) or 0)
            d,p=delta(*values[1:]);stage('G'+str(n),d);stage('H'+str(n),p)
            stage('G'+str(n+18),row[2][2]);stage('H'+str(n+18),'採用' if row[2][2]==1 else row[2][0])
        for n,a,b in [(23,11,10),(24,14,13)]:
            ratios=[]
            for col,num,den in zip('DEF',results[a],results[b]):
                v=num/den if isinstance(num,(int,float)) and isinstance(den,(int,float)) and den>0 else 'n.a.'
                stage(col+str(n),v);ratios.append(v)
            d,_=delta(*ratios[1:]);stage('G'+str(n),d*100 if isinstance(d,(int,float)) else MISSING)
    else:
        for address,v in {'C5':'NET_PARENT','D5':'親会社帰属利益','H5':'期間','C6':serial(cutoff),'E6':'最新','H6':'百万','I6':'各社通貨','C7':season}.items():stage(address,v)
        for cols in ('DEF','KLM'):
            for col,y in zip(cols,range(year-2,year+1)):stage(col+'9',y)
        for i in range(len(issuers)):
            co=issuers[i];triples=series(co[0],'NET_PARENT')
            values=[v[0] for v in triples];dates=[serial(v[1]) or 0 for v in triples]
            row=[co[2],co[0],*values,*delta(*values[1:]),co[7],co[5],*dates,co[4],international.money(co[0])[0]]
            for col,v in zip('BCDEFGHIJKLMNO',row):stage(col+str(10+i),v)
    missing=[k for k,c in cells.items() if c.find(X+'f') is not None and c.find(X+'v') is None]
    if missing:raise ValueError('比較表の表示値が不足しています '+str(missing[:5]))
    return dump(t)

def write(path,facts,issuers,cutoff=None):
    cutoff=cutoff or datetime.now(JST).date()
    model=snapshot(facts,issuers,cutoff)
    blocks=[facts,metrics(),issuers]
    with ZipFile(TEMPLATE) as z,ZipFile(path,'w',compression=ZIP_DEFLATED) as out:
        for key in z.namelist():
            data=z.read(key)
            if key.startswith('xl/tables/table'):
                i=int(re.search(r'table(\d+)',key)[1])-1
                data=sk.resize(data,len(blocks[i]))
            elif key.startswith('xl/worksheets/sheet'):
                i=int(re.search(r'sheet(\d+)',key)[1])
                if i<=2:data=summary(data,i,issuers,model,cutoff)
                else:data=sk.fill(data,blocks[i-3],('facts','metrics','issuers')[i-3])
            out.writestr(key,data)

def _validate(path,facts,issuers):
    with ZipFile(path) as z:
        if z.testzip():raise ValueError('比較ブックが破損しています')
        for i,rows in ((4,metrics()),(5,issuers)):
            body=ET.fromstring(z.read(f'xl/worksheets/sheet{i}.xml')).find(X+'sheetData')
            data=[[sk._literal(c,[]) for c in r] for r in body if int(r.get('r'))>=7]
            if data!=rows:raise ValueError('比較ブックの辞書・会社一覧に相違があります')
    if sk.read_table(path,3)!=facts:raise ValueError('比較ブックと企業別の数値明細に相違があります')

def run(output,companies,cfg,check):
    output=Path(output).resolve()
    path=output/'Universe'/NAME
    folder=output.parent/('_'+output.name+'_管理')/'_universe'
    with lock(folder):
        facts,issuers=collect(output,companies,cfg)
        if not issuers:
            if path.exists():raise ValueError('集計対象の台帳がありません。既存の比較ブックを保持しました')
            print('比較ブック　資料取込後に作成します');return
        sf=folder/'result.json';state=read(sf) if sf.exists() else {}
        version=hashlib.sha256(content([facts,issuers,metrics()])+TEMPLATE.read_bytes()+Path(__file__).read_bytes()+Path(sk.__file__).read_bytes()).hexdigest()
        old=file_hash(path) if path.exists() else None
        if check:
            _validate(path,facts,issuers);status='照合済み'
        elif state.get('version')==version and old and old==state.get('hash'):status='変更なし'
        else:
            path.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                tmp=Path(temp)/NAME;write(tmp,facts,issuers);_validate(tmp,facts,issuers)
                same=False
                if old and old!=state.get('hash'):
                    try:
                        with ZipFile(tmp) as a,ZipFile(path) as b:
                            same=a.namelist()==b.namelist() and all(a.read(k)==b.read(k) for k in a.namelist())
                    except Exception:same=False
                    if not same:
                        (folder/'history').mkdir(exist_ok=True)
                        shutil.copyfile(path,folder/'history'/('edited_'+uuid.uuid4().hex[:12]+'.xlsx'))
                if not same:
                    try:os.replace(tmp,path)
                    except PermissionError as exc:raise RuntimeError('比較ブックを閉じてメニュー10で更新してください') from exc
                save(sf,dict(version=version,hash=file_hash(path)))
                status='変更なし' if same else '更新'
        print(f'比較ブック　{status}　{len(issuers)}社・{len(facts)}件　{path}')
        return path

def refresh(output,companies,cfg):return run(output,companies,cfg,False)
def verify(output,companies,cfg):return run(output,companies,cfg,True)
