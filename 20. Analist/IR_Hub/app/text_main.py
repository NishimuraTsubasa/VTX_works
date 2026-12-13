"""IR Hub 9　入力・出力と定期実行の入口。対象銘柄は毎回1つの企業一覧から確定する。"""
from __future__ import annotations
import argparse, hashlib, json, os, re, subprocess, sys, traceback, unicodedata, webbrowser
from pathlib import Path
import changes, input_book, passages, research_query as q, research_sync as sync, schedule_win, storage
from id_bridge import normalize_isin
from research_store import Archive, valid_day, oneline

ROOT=Path(__file__).resolve().parents[1]
BOOK=Path('input/Companies.xlsx')

def settings(file):
    cfg=storage.read(file)
    for k,lo,hi in [('timeout_seconds',5,600),('recheck_hours',1,8760),('full_check_days',1,366),
                    ('max_pdf_mb',1,500),('text_max_pages',1,10000)]:
        if type(cfg.get(k))!=int or not lo<=cfg[k]<=hi:raise ValueError(f'{k} は {lo}〜{hi} の整数です')
    if not 0.5<=cfg['request_interval_seconds']<=120:raise ValueError('通信間隔は0.5〜120秒です')
    for k in ('ocr','text_lookup_enabled'):
        if type(cfg.get(k))!=bool:raise ValueError(k+' は true / false です')
    return cfg

def pick_pdfs():
    import tkinter as tk
    from tkinter import filedialog
    win=tk.Tk();win.withdraw()
    try:return filedialog.askopenfilenames(title='同じ企業のPDFを選択',filetypes=[('PDF','*.pdf')])
    finally:win.destroy()

def menu():
    print(f"""
IR Hub 9　決算説明会・経営者の発言を調べる
企業一覧　{ROOT/BOOK}
保存先　　{ROOT/'output'}
実行設定　{schedule_win.describe(ROOT)}（PCの現地時間。登録状況は12）

 1　企業一覧から新着・改訂を収集してExcelを更新
 2　一覧にある企業の手元PDFを取り込む（複数可）
 3　本文の抜粋をブラウザで読む
 4　全ページの本文を検索
 5　別のチャット用に原文集を作成
 6　取得候補を確認（PDFの保存なし）
 7　定期実行の頻度・曜日・日付・時刻を設定して登録
 8　このフォルダの定期実行を解除
 9　保存原本から本文を再抽出して索引を再作成
10　企業サイトの候補照会を設定
11　更新Excelを再作成して開く（通信なし）
12　定期実行の登録状況と次回予定を確認
13　保存したPDF・JSON・TXTの整合性を検証
14　指定した1社の保存済みPDFから財務Excelを作成
15　更新IDで分析済みの登録・取消
16　入力用Excelを開く
 0　終了""")
    op=input('番号を入力　').strip()
    if op in ('0',''):return []
    simple={'1':'sync','3':'view','6':'preview','7':'schedule','8':'unschedule','9':'rebuild','10':'lookup',
            '11':'report','12':'status','13':'verify','16':'book'}
    if op in simple:return [simple[op]]+(['--open'] if op=='11' else [])
    if op=='2':
        key=input('企業一覧にあるISIN　').strip()
        if not key:return []
        key=normalize_isin(key)
        _,rows=input_book.workbook(ROOT/BOOK)
        if key not in rows:raise ValueError('input/Companies.xlsx に登録されていない銘柄です')
        files=pick_pdfs()
        if not files:return []
        args=['local','--isin',key]
        print('選択した全資料に共通の内容だけ入力します。不明なら空欄にします。')
        for field,label in [('--category','資料区分（例　決算説明会・質疑応答）'),('--period','対象期（例　2027年3月期 中間期）'),
                            ('--published','公表日（YYYY-MM-DD）')]:
            value=input(label+'　').strip()
            if value:args+=[field,value]
        return args+['--']+list(map(str,files))
    if op=='4':
        key=input('ISIN（一覧の全社は空欄）　').strip()
        term=input('検索語（複数語はスペース区切り）　').strip()
        return ['search',term]+(['--isin',key] if key else [])
    if op=='5':
        args=['brief','--isin',input('ISIN　').strip()]
        for i,label in enumerate(passages.TOPICS,1):print(i,label)
        num=input('テーマ番号（全テーマは空欄）　').strip()
        if num:
            if not num.isdigit() or not 1<=int(num)<=len(passages.TOPICS):raise ValueError('番号を確認してください')
            args+=['--topic',passages.TOPICS[int(num)-1]]
        for field,label in [('--query','抜粋の検索語'),('--as-of','公表日の上限 YYYY-MM-DD')]:
            value=input(label+'（任意）　').strip()
            if value:args+=[field,value]
        return args
    if op=='14':return ['finance','--isin',input('企業一覧にあるISIN　').strip()]
    if op=='15':
        ids=input('Updates.xlsx の更新ID（複数は空白かカンマ区切り）　').strip()
        if not ids:return []
        choice=input('1 分析済みにする ／ 2 取消 ／ Enter 中止　').strip()
        if choice not in ('1','2'):return []
        return ['review']+(['--undo'] if choice=='2' else [])+re.split(r'[、,，\s]+',ids.lower())
    raise ValueError('メニュー番号を確認してください')

def parser():
    p=argparse.ArgumentParser(description='IR Hub 9　input/Companies.xlsx の対象企業だけを処理します')
    sub=p.add_subparsers(dest='mode',required=True)
    for name in ('menu','rebuild','verify','index','view','schedule','unschedule','register','status','lookup','book'):
        sub.add_parser(name)
    for name in ('sync','preview'):
        x=sub.add_parser(name)
        x.add_argument('--backfill',help='all または年度開始年')
        if name=='sync':
            x.add_argument('--refresh',action='store_true')
            x.add_argument('--scheduled',action='store_true',help=argparse.SUPPRESS)
    x=sub.add_parser('local')
    for field in ('title','category','period','published'):x.add_argument('--'+field,default='')
    x.add_argument('--isin',required=True,type=normalize_isin)
    x.add_argument('files',nargs='+',type=Path)
    x=sub.add_parser('search');x.add_argument('query');x.add_argument('--isin',type=normalize_isin)
    x.add_argument('--limit',type=int,default=20)
    x=sub.add_parser('brief');x.add_argument('--isin',required=True,type=normalize_isin)
    x.add_argument('--query',default='');x.add_argument('--topic',default='');x.add_argument('--as-of',default='')
    x.add_argument('--limit',type=int,default=30)
    x=sub.add_parser('finance');x.add_argument('--isin',required=True,type=normalize_isin)
    x=sub.add_parser('report');x.add_argument('--open',action='store_true')
    x=sub.add_parser('review');x.add_argument('ids',nargs='+');x.add_argument('--undo',action='store_true')
    return p

def company(row):
    key=row['ISIN']
    ref=sync.directory(ROOT/'config')[0].get(key,{})
    name=oneline(row.get('Name') or ref.get('name'))
    if not name:raise ValueError('企業一覧のName列に会社名を入力してください')
    return dict(isin=key,name=name,code=oneline(row.get('Code') or ref.get('code')))

def local(st,row,a):
    owner=company(row)
    paths=[x for f in a.files for x in (sorted(k for k in f.iterdir() if k.suffix.lower()=='.pdf') if f.is_dir() else [f])]
    if not paths:raise ValueError('対象PDFがありません')
    if len(paths)>1 and a.title:raise ValueError('タイトルの指定は1資料に限ります')
    day=valid_day(a.published);errors=[];counts=dict(new=0,revised=0,skip=0,rebuilt=0)
    changes.begin(st)
    for path in paths:
        try:
            if path.suffix.lower()!='.pdf' or path.stat().st_size>st.cfg['max_pdf_mb']*1024**2:
                raise ValueError('PDFの拡張子と容量を確認してください')
            data=path.read_bytes()
            title=path.stem
            suffix='_'+hashlib.sha256(data).hexdigest()[:12]
            if title.startswith('IR_') and title.endswith(suffix) and len(title)>len(suffix)+3:
                title=title[3:-len(suffix)].replace('_',' ')
            item=dict(title=a.title or title,category=a.category or '手元資料',fiscal_period=a.period,
                      published_on=day,original_filename=path.name)
            source_key=''
            if a.period.strip():
                ident=unicodedata.normalize('NFKC',path.name+'\n'+a.period.strip()).casefold()
                source_key='local:'+hashlib.sha256(ident.encode()).hexdigest()
            action=changes.record(st,owner,source_key,item,data)
            counts[action]+=1
            print({'new':'新着','revised':'改訂','skip':'取込済み','rebuilt':'再処理'}[action],path.name)
        except (ValueError,OSError,RuntimeError) as e:
            errors.append(path.name+' '+str(e));print('未処理',path.name,e)
    status='手元取込' if not errors else ('一部未取得' if sum(counts.values()) else '要確認')
    changes.check(st,a.isin,owner['name'],status,' ／ '.join(errors[:3]),counts)
    changes.finish(st)
    return 2 if errors else 0

def finance(st,row):
    co=company(row)
    docs=[dict(pdf=str(st.path(rec['pdf'])),document=obj['document'])
          for obj,rec in st.entries(isin=co['isin'],verify=True)]
    if not docs:raise ValueError('この企業の保存済みPDFがありません')
    job=dict(isin=co['isin'],company=co['name'],code=co['code'],documents=docs,
             output=str(st.output/'Finance'/co['isin']))
    proc=subprocess.run([sys.executable,'-X','utf8',str(ROOT/'app/finance/convert.py')],
                        input=json.dumps(job,ensure_ascii=False),text=True,encoding='utf8',cwd=ROOT)
    return proc.returncode

def open_book(path):
    if not path.is_file():raise ValueError('Excelが見つかりません　'+str(path))
    print(path)
    if os.name=='nt':os.startfile(str(path))

def cli(argv=None):
    a=parser().parse_args(argv)
    if a.mode=='menu':
        args=menu()
        return cli(args) if args else 0
    funcs={'schedule':schedule_win.configure,'unschedule':schedule_win.unregister,
           'register':schedule_win.register,'status':schedule_win.status}
    if a.mode in funcs:
        funcs[a.mode](ROOT);return 0
    if a.mode=='book':
        open_book(ROOT/BOOK);return 0
    config=ROOT/'config/settings.json'
    cfg=settings(config)
    if a.mode=='lookup':
        print('照会を有効にすると、企業サイトが不明な一覧内のISINをWikidataへ送信します。候補だけでは巡回しません。')
        answer=input('現在'+('有効' if cfg['text_lookup_enabled'] else '無効')+'　1 有効 ／ 0 無効 ／ Enter 維持　').strip()
        if answer in ('1','0'):
            cfg['text_lookup_enabled']=answer=='1';storage.save(config,cfg)
        return 0
    with storage.lock(ROOT/'state'):
        keys,rows=input_book.workbook(ROOT/BOOK)
        st=Archive(ROOT/'output',cfg,allowed=keys)
        if getattr(a,'isin',None):st.require(a.isin)
        if a.mode in ('sync','local','verify','index','view','search','brief','finance','report','review'):
            # 移行時の管理フォルダのコピー漏れで、保存済み原本を初回扱いしない。
            for key in keys:
                if key not in st.state['issuers'] and any((st.root/key/'PDF').glob('*.pdf')):
                    raise ValueError('既存PDFに対応する管理情報がありません。移行元の state を確認し、対応するJSONと原本がそろっている場合はメニュー9で再構築してください　'+key)
        if a.mode in ('sync','preview'):
            if a.backfill and a.backfill!='all' and not re.fullmatch('[0-9]{4}',a.backfill):
                raise ValueError('過去分は all または年度開始年を指定してください')
            return sync.run(st,config.parent,rows,preview=a.mode=='preview',force=getattr(a,'refresh',False),backfill=a.backfill)
        if a.mode=='local':return local(st,rows[a.isin],a)
        if a.mode=='finance':return finance(st,rows[a.isin])
        if a.mode=='rebuild':st.rebuild();changes.finish(st)
        if a.mode in ('index','view'):
            st.publish()
            if a.mode=='view':webbrowser.open((st.root/'index.html').as_uri())
        if a.mode=='report':
            path=changes.report(st)
            if a.open:open_book(path)
        if a.mode=='review':
            changes.review(st,a.ids,not a.undo);changes.report(st)
        if a.mode=='verify':
            count=sum(1 for _ in st.entries(verify=True,all_versions=True))
            print('PDF・JSON・TXT照合済み',count,'件')
        if a.mode=='search':
            if a.limit<1:raise ValueError('表示件数は1以上です')
            print('表示ページ数',q.search(st,a.query,isin=a.isin,limit=a.limit))
        if a.mode=='brief':q.brief(st,a.isin,query=a.query,topic=a.topic,as_of=a.as_of,limit=a.limit)
    return 0

def execute():
    scheduled='--scheduled' in sys.argv
    if scheduled:
        directory=ROOT/'logs';directory.mkdir(exist_ok=True)
        sys.stdout=sys.stderr=(directory/'research.log').open('a',encoding='utf-8',buffering=1)
        print('\n定期実行開始　'+storage.now())
    try:rc=cli()
    except Exception as exc:
        print('処理エラー　'+str(exc),file=sys.stderr)
        if scheduled:traceback.print_exc()
        rc=1
    if scheduled:print('定期実行終了　'+storage.now()+'　終了コード '+str(rc))
    return rc

if __name__=='__main__':
    sys.exit(execute())
