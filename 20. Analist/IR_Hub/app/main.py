"""IR Hub — Windowsメニューとコマンドライン。"""
from __future__ import annotations
import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import traceback

from collector import sync, verify, rebuild, ingest, import_items, migrate_items
from storage import Repository, lock, read, save, now
from source import digest,normal
from issuers import load_companies, add_company

HOME=Path(__file__).resolve().parent
ROOT=HOME.parent

def settings(file):
    cfg=read(file)
    if not isinstance(cfg.get('output_dir'),str) or not cfg['output_dir'].strip():raise ValueError('出力先を指定してください')
    if cfg['initial_import'] not in ('new_only','latest_fy','latest_quarter','all'):raise ValueError('initial_import の指定を確認してください')
    for k,lo,hi in [('timeout_seconds',5,600),('recheck_hours',1,8760),('full_check_days',1,366),('max_pdf_mb',1,500)]:
        if type(cfg[k])!=int or not lo<=cfg[k]<=hi:raise ValueError(f'{k} は {lo}〜{hi} の整数です')
    if not .5<=cfg['request_interval_seconds']<=120:raise ValueError('通信間隔は0.5〜120秒です')
    for k in ('ocr','extract_tables','check_digits'):
        if type(cfg[k])!=bool:raise ValueError(k+' は true / false です')
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',cfg['schedule_time']):raise ValueError('時刻を HH:MM で指定してください')
    return cfg

def pick(title,files=False):
    import tkinter as tk
    from tkinter import filedialog
    ui=tk.Tk();ui.withdraw()
    try:
        if files:return [Path(k) for k in filedialog.askopenfilenames(title=title,filetypes=[('PDF','*.pdf')])]
        folder=filedialog.askdirectory(title=title,mustexist=True)
        return Path(folder) if folder else None
    finally:ui.destroy()

def task(cfg,config_path,remove):
    if os.name!='nt':raise RuntimeError('タスク登録にはWindowsが必要です')
    name='IRHub_'+digest(str(config_path.resolve()).casefold().encode())[:10]
    exe=Path(sys.executable).with_name('pythonw.exe')
    env=os.environ.copy()
    env.update(IR_TASK=name,IR_TIME=cfg['schedule_time'],IR_ROOT=str(ROOT),IR_EXE=str(exe if exe.exists() else sys.executable),
               IR_ARGS=f'-X utf8 "{HOME / "main.py"}" --config "{config_path}" sync --scheduled')
    cmd="$ErrorActionPreference = 'Stop'\n"
    if remove:
        cmd+="""
if (Get-ScheduledTask -TaskName $env:IR_TASK -ErrorAction SilentlyContinue) {
  Unregister-ScheduledTask -TaskName $env:IR_TASK -Confirm:$false
}
"""
    else:
        cmd+="""
$act = New-ScheduledTaskAction -Execute $env:IR_EXE -Argument $env:IR_ARGS -WorkingDirectory $env:IR_ROOT
$at = [DateTime]::ParseExact($env:IR_TIME, 'HH:mm', [Globalization.CultureInfo]::InvariantCulture)
$tr = New-ScheduledTaskTrigger -Daily -At $at
$pr = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$opt = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 6)
Register-ScheduledTask -TaskName $env:IR_TASK -Action $act -Trigger $tr -Settings $opt -Principal $pr -Description 'IR Hub PDF collector' -Force | Out-Null
"""
    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',cmd],env=env,check=True)
    print(('登録解除 ' if remove else '毎日 '+cfg['schedule_time']+' 実行 ')+name)

def resolve(companies,code):
    ident=lambda s:normal(s).casefold()
    exact=[c for c in companies if c['code']==code.upper()]
    hits=exact or [c for c in companies if ident(code) in {ident(x) for x in [c['name'],*c['aliases']]}]
    if not hits:
        hits=[c for c in companies if c.get('issuer_id')==code.upper()]
    if len(hits)!=1:raise ValueError('会社を特定できません。企業コードで指定してください')
    return hits[0]

def show(companies):
    for c in companies:
        print(c['code'],c['name'],c['issuer_id'],c['industry'],c['accounting'],
              f"{c['fiscal_end_month']}月決算",c['source']['type'],'有効' if c['enabled'] else '停止中')

def publication_day(value):
    """資料の公表日は取得日や決算期末とは別に扱う。"""
    try:
        if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',value):
            return date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    raise argparse.ArgumentTypeError('公表日は YYYY-MM-DD の形式で実在する日付を指定してください')

def search(output,co,cfg,args):
    from report import order
    repo=Repository(output,co,cfg)
    words=[normal(k).casefold() for k in args.query.split()]
    hits=0
    if not words or args.limit<=0:raise ValueError('キーワードと1以上の表示数を指定してください')
    with lock(repo.admin):
        # 対象を先に絞り込み、数値照合用キャッシュの復元やPDF再抽出をせずに検索する。
        for rec in sorted(repo.load().records.values(),key=order):
            d=rec['item']
            if (args.fy and args.fy!=d['fiscal_year']) or (args.quarter and args.quarter!=d['quarter']):continue
            if args.category and args.category!=d['category']:continue
            if args.company and args.company!=d['company']:continue
            doc=repo.public(rec)
            d=doc['document']
            for p in doc['pages']:
                hay=normal(' '.join([d['title'],p['heading'],p['text'],p['synopsis'],*p['topics']])).casefold()
                if not all(w in hay for w in words):continue
                hits+=1
                if args.json:print(json.dumps(dict(issuer=doc['issuer'],document=d,page=p),ensure_ascii=False,separators=(',',':')))
                else:
                    print(f"\n{co['code']}　{d['title']}　p.{p['page']}　{p['heading']}\n{p['synopsis']}\n{repo.base/d['paths']['json']}")
                if hits>=args.limit:return hits
    return hits

def find_url(companies,registry):
    """登録済みのURLと設定例を優先し、未登録の会社は利用者の選択時だけブラウザ検索。"""
    from urllib.parse import urlencode
    q=input('会社名、別名、コードまたはティッカー（空欄で中止）  ').strip()
    if not q:return
    key=normal(q).casefold()
    path=registry.with_name('examples.json')
    examples=load_companies(path) if path.is_file() else []
    found=set()
    for status,entries in [('登録済み',companies),('設定例',examples)]:
        for row in entries:
            fields=[row[k] for k in ('name','code','issuer_id')]+row['aliases']
            if not any(key in normal(s).casefold() for s in fields):continue
            url=row['source'].get('url')
            if not url or url in found:continue
            print(status,row['code'],row['name'],url)
            if status=='設定例':print('未登録の企業はメニュー11で追加できます。')
            found.add(url)
    if found:return
    terms='IR 決算説明資料 決算短信' if re.search(r'[ぁ-んァ-ン一-龥]',q) else 'investor relations quarterly financial results PDF'
    url='https://www.google.com/search?'+urlencode({'q':q+' '+terms})
    print('一致する登録URLはありません。調査用の検索リンクです。')
    print(url)
    if input('入力した語句をGoogleで検索する場合は 1、終了はEnter  ').strip()=='1':
        import webbrowser
        webbrowser.open(url,new=2)
    print('未登録の企業は公式の資料一覧を確認し、メニュー2で追加できます。手元PDFの取込はURL不要です。')

def menu(companies,registry,cfg,output):
    show(companies)
    print(f"\n保存先　{output}\n1  手元のPDFを取り込む・既存の原本に公表日を補う\n2  企業を追加（手元PDF・静的な一覧URL）\n3  旧版のフォルダを移行\n4  取得対象をプレビュー（PDFの取得なし）\n5  保存ファイルの整合性を検証\n6  保存先を選択（既存資料の移動なし）\n7  毎日の収集を登録・更新\n8  毎日の収集を解除\n9  原本PDFから再構築\n10  企業別Excelから全社の比較Excelを更新（為替換算なし）\n11  設定例から未登録の企業を追加（自動収集を有効化）\n12  会社名・コードからIRの一覧URLを探す\n0  終了")
    op=input('番号を入力  ').strip()
    if op=='12':return find_url(companies,registry)
    if op=='1':
        print('複数のPDFには同じ期間・区分・公表日が適用されます。')
        print('自動取得済みの資料に公表日を補う場合は保存済みの原本を選び、期間・区分は空欄にしてください。')
        code=input('企業コード（例 NVDA、BRK-B、005930、8750）  ').strip()
        co=resolve(companies,code)
        paths=pick(co['name']+' のPDFを選択',True)
        if not paths:return
        args=['local','--code',co['code']]
        for prompt,field in [('年度の開始年（例 NVIDIA の FY2027 は 2026、空欄可）','--fy'),('対象四半期（1〜4、通期は4、空欄可）','--quarter'),
                             ('資料区分（新規取込で空欄なら手元資料）','--category'),('公式公表日（YYYY-MM-DD、未確認なら空欄。公表日が不明な場合は比較対象外）','--published')]:
            s=input(prompt+'  ').strip()
            if s:args+=[field,s]
        return args+list(map(str,paths))
    if op=='2':
        print('登録例はメニュー11、公式サイトの検索はメニュー12から利用できます。')
        print('新しい海外企業や未対応の資料は、比較用の数値を作るために個別の処理と原本照合が必要です。')
        code=input('企業コード・ティッカー（例 7203、AAPL。先頭のゼロは残してください）  ').strip().upper()
        name=input('企業名  ').strip()
        month=input('決算月（例 3）  ').strip()
        region=input('国・地域の2文字コード（例 JP、US、KR、空欄は JP）  ').strip().upper() or 'JP'
        if not re.fullmatch('[A-Z]{2}',region):raise ValueError('国・地域は英字2文字で指定してください')
        issuer_id=input(f'固定の企業ID（空欄は {region}{code}）  ').strip() or region+code
        industry=input('業種（空欄は未分類）  ').strip()
        default='日本基準' if region=='JP' else '未設定'
        accounting=input(f'会計基準（例 IFRS、US GAAP、K-IFRS、空欄は{default}）  ').strip() or default
        url=input('静的なIR一覧のHTTPS URL（空欄なら手元PDF専用）  ').strip()
        obj=dict(code=code,name=name,fiscal_end_month=int(month),source={'type':'links','url':url} if url else {'type':'local'})
        if issuer_id:obj['issuer_id']=issuer_id
        if industry:obj['industry']=industry
        if accounting:obj['accounting']=accounting
        if url:
            pattern=input('PDFを絞る正規表現（空欄なら全PDF）  ').strip()
            if pattern:obj['source']['include_regex']=pattern
            if region!='JP':obj['source']['fy_label']='end'
        c=add_company(registry,obj)
        print('登録しました　'+c['folder']);return
    if op=='11':
        examples=load_companies(registry.with_name('examples.json'))
        print('設定例には初期登録済みの企業も含まれます。未登録の企業を追加すると次回の同期から収集します。')
        for e in examples:print(e['code'],e['name'],e['source'].get('url','手元資料'))
        code=input('追加する未登録の企業コード（例 7203、空欄で中止）  ').strip().upper()
        if not code:return
        e=next((r for r in examples if code in [v.upper() for v in [r['code'],r['name'],r['issuer_id'],*r['aliases']]]),None)
        if not e:raise ValueError('設定例にない企業はメニュー2を使用してください')
        company=add_company(registry,dict(e,enabled=True))
        print('登録しました　'+company['folder']+'　メニュー4で確認し、02_run.cmd で取得できます。')
        return
    if op=='3':
        code=input('移行する企業コード（空欄は8750）  ').strip() or '8750'
        co=resolve(companies,code)
        path=pick(co['name']+' の旧版の出力フォルダまたは資料フォルダを選択')
        return ['migrate','--code',co['code'],str(path)] if path else None
    if op in ('4','5','9'):
        cmd={'4':'preview','5':'verify','9':'rebuild'}[op]
        code=input('企業コード（空欄は全社）  ').strip()
        return [cmd]+(['--code',code] if code else [])
    if op in ('6','7','8','10'):return [{'6':'folder','7':'schedule','8':'unschedule','10':'universe'}[op]]
    if op not in ('0',''):raise ValueError('番号を確認してください')

def parser():
    ap=argparse.ArgumentParser(description='IR Hub v5　決算PDFの収集・本文検索・企業別の数値明細と全社比較Excelの更新',
        epilog='初期登録は NVDA、BRK-B、005930、8750 の4社です。list で現在の設定を確認できます。金額は各社の表示通貨で保存します。為替換算は行いません。')
    ap.add_argument('--config',type=Path,default=ROOT/'config/settings.json',help='設定ファイルのパス（既定は config/settings.json）')
    sub=ap.add_subparsers(dest='mode',required=True)
    labels={
        'menu':'操作メニューを開く','list':'登録済み企業と収集の有効・停止を表示',
        'folder':'保存先を変更（既存資料の移動なし）','schedule':'Windowsで毎日の収集を登録・更新',
        'unschedule':'Windowsで毎日の収集を解除','sync':'公式サイトからPDFを収集し、企業別データと比較Excelを更新',
        'preview':'公式サイトから取得対象のURLを表示（PDFの取得なし）','verify':'保存ファイルの整合性を検証',
        'rebuild':'保存済みの原本PDFを再処理し、比較Excelも更新','search':'保存済みのJSONをページ単位で検索',
        'local':'手元のPDFを取り込む、または自動取得済みの原本に公表日を補う'}
    for m in ('menu','list','folder','schedule','unschedule'):sub.add_parser(m,help=labels[m],description=labels[m])
    sub.add_parser('universe',help='保存済みの企業別データで全社の比較Excelを更新')
    for m in ('sync','preview','verify','rebuild','search','local'):
        p=sub.add_parser(m,help=labels[m],description=labels[m])
        p.add_argument('--code',required=m=='local',help='企業コード、企業ID、登録名または別名（例 005930）')
        if m in ('preview','sync'):
            p.add_argument('--backfill',help='通常の対象に加える年度の開始年（例 NVDA の FY2024 は 2023）または all')
            p.add_argument('--refresh',action='store_true',help='再確認の間隔を待たず対象PDFを再取得する設定で実行')
            p.add_argument('--repair',action='store_true',help='同期時に対象外の保存済み資料も点検し、台帳を再作成')
            p.add_argument('--scheduled',action='store_true',help=argparse.SUPPRESS)
        if m in ('local','search'):
            p.add_argument('--fy',type=int,help='事業年度の開始年（例 2027年1月期は 2026）')
            p.add_argument('--quarter',type=int,choices=range(1,5),help='四半期番号（通期は4）')
            p.add_argument('--category',default='手元資料' if m=='local' else None,help='資料区分（例 決算短信）')
        if m=='local':
            p.add_argument('paths',nargs='+',type=Path,help='同じ期間・区分・公表日のPDF、またはPDFのあるフォルダ（直下のみ）')
            p.add_argument('--title',help='資料名（PDFが1件の場合のみ）')
            p.add_argument('--published',type=publication_day,metavar='YYYY-MM-DD',help='公式の公表日。自動で確認できない期は同じ原本PDFを指定して公表日を補えます')
        if m=='search':
            p.add_argument('query',help='検索語。複数の語は空白で区切って引用符で囲むとすべてを含むページを検索')
            p.add_argument('--limit',type=int,default=5,help='1社あたりの最大表示ページ数（既定は5）')
            p.add_argument('--company',help='資料内の会社区分に一致する資料に限定')
            p.add_argument('--json',action='store_true',help='該当するページごとに1行のJSONを出力')
    m=sub.add_parser('migrate',help='旧版の出力フォルダから移行')
    m.add_argument('directory',type=Path,help='旧版の出力フォルダまたは資料フォルダ')
    m.add_argument('--code',default='8750',help='移行先の企業コード（既定は8750）')
    a=sub.add_parser('add',help='企業を追加',description='企業を追加します。未対応の様式を比較に使うには数値の標準化処理と原本照合が必要です。')
    a.add_argument('--code',required=True,help='未登録の企業コードまたはティッカー')
    a.add_argument('--name',required=True,help='企業名')
    a.add_argument('--month',type=int,required=True,help='決算月（1〜12）')
    a.add_argument('--url',help='PDFへの直接リンクがある静的な一覧のHTTPS URL（省略時は手元PDF専用）')
    a.add_argument('--include',help='PDFを絞り込む正規表現')
    a.add_argument('--issuer-id',help='固定の企業ID。既定はJP＋企業コード')
    a.add_argument('--industry',help='業種。既定は未分類')
    a.add_argument('--accounting',help='会計基準。既定は日本基準')
    return ap

def cli(argv=None):
    a=parser().parse_args(argv);config=a.config.resolve()
    registry=config.with_name('companies.json')
    cfg=settings(config);companies=load_companies(registry)
    output=(config.parent.parent/Path(os.path.expandvars(cfg['output_dir'])).expanduser()).resolve()
    if output==Path(output.anchor) or output in (ROOT,HOME,config.parent):raise ValueError('専用の出力フォルダを指定してください')
    if a.mode=='menu':
        args=menu(companies,registry,cfg,output)
        return cli(['--config',str(config),*args]) if args else 0
    if a.mode=='folder':
        folder=pick('Output またはその親フォルダを選択。キャンセルで従来の設定を維持')
        if folder:
            folder=folder.resolve()
            cfg['output_dir']=str(folder if folder.name.lower()=='output' else folder/'Output')
            save(config,cfg)
        print('保存先',cfg['output_dir']);return 0
    if a.mode in ('schedule','unschedule'):task(cfg,config,a.mode=='unschedule');return 0
    if a.mode=='list':show(companies);return 0
    if a.mode=='add':
        src={'type':'links','url':a.url} if a.url else {'type':'local'}
        if a.include:src['include_regex']=a.include
        obj=dict(code=a.code,name=a.name,fiscal_end_month=a.month,source=src)
        for field in ('industry','accounting','issuer_id'):
            if getattr(a,field) is not None:obj[field]=getattr(a,field)
        print('企業を登録',add_company(registry,obj)['folder']);return 0
    if a.mode in ('sync','local','migrate','rebuild','universe','verify'):
        import market
    if a.mode=='universe':
        market.refresh(output,companies,cfg)
        return 0
    if a.mode in ('local','migrate'):
        co=resolve(companies,a.code)
        if a.mode=='migrate':
            items=migrate_items(a.directory,co,cfg)
        else:
            files=[f for p in a.paths for f in (sorted(q for q in p.iterdir() if q.is_file() and q.suffix.lower()=='.pdf') if p.is_dir() else [p])]
            items=import_items(files,co,cfg,a.fy,a.quarter,a.category,a.title,a.published)
        ingest(output,co,cfg,items)
        market.refresh(output,companies,cfg)
        return 0
    chosen=[resolve(companies,a.code)] if a.code else companies
    bad=0;done=0
    for co in chosen:
        try:
            if a.mode in ('sync','preview'):
                if co['source']['type']=='local' or not co['enabled']:
                    if a.code:print('自動取得は対象外です　'+co['code'])
                    continue
                r=sync(output,co,cfg,preview=a.mode=='preview',refresh=a.refresh,backfill=a.backfill,repair=a.repair)
                bad+=bool(r['errors'])
            elif a.mode=='search':search(output,co,cfg,a)
            else:
                totals=(verify if a.mode=='verify' else rebuild)(output,co,cfg)
                print(f"{co['code']}　{totals['documents']}資料　{totals['pages']}頁　"
                      f"数値明細 {totals.get('normalized',0)} 件（採用 {totals.get('adopted',0)} 件）　"
                      f"抽出明細の要確認候補 {totals['candidates']} 件")
            done+=1
        except Exception as e:
            print(f"処理失敗　{co['code']}　{e}",file=sys.stderr);bad+=1
    if a.mode in ('sync','rebuild') and done:
        market.refresh(output,companies,cfg)
    elif a.mode=='verify' and not a.code and not bad:
        market.verify(output,companies,cfg)
    if not done and not bad:print('実行対象がありません')
    return 2 if bad else 0

if __name__=='__main__':
    if '--scheduled' in sys.argv:
        logdir=ROOT/'_ログ';logdir.mkdir(exist_ok=True)
        sys.stdout=sys.stderr=(logdir/'schedule.log').open('a',encoding='utf-8',buffering=1)
        print('\n定期実行　'+now())
    try:sys.exit(cli())
    except Exception as exc:
        print('処理エラー　'+str(exc),file=sys.stderr)
        if '--scheduled' in sys.argv:traceback.print_exc()
        sys.exit(1)
