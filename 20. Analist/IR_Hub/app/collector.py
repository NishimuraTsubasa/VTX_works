"""企業単位で差分収集・取込・復旧を行う。"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
import re
from urllib.parse import urlsplit

from analysis_ir import load_profile
from issuers import listing, make_web
from source import RateLimit, digest, normal, checked_url
from storage import Repository, FIELDS, as_record, child, now, lock, read, save, validate, validate_brief

def due(rec,cfg,stamp,refresh):
    def elapsed(key,hours):
        v=rec.get(key)
        return not v or datetime.fromisoformat(stamp)-datetime.fromisoformat(v)>=timedelta(hours=hours)
    if not rec:return 'new'
    if refresh or elapsed('full_at',24*cfg['full_check_days']):return 'full'
    return 'conditional' if elapsed('checked_at',cfg['recheck_hours']) else 'skip'

def targets(repo,items,backfill=None):
    state=repo.state;issuer=repo.issuer;cfg=repo.cfg
    filters={normal(s) for s in issuer['categories']}
    keep=[x for x in items if '*' in filters or normal(x['category']) in filters]
    if not keep:raise ValueError('対象のPDFリンクがありません。会社設定を確認してください')
    keep.sort(key=lambda x:(-(x['fiscal_year'] or 0),-(x['quarter'] or 0)))
    fy=keep[0]['fiscal_year'];q=keep[0]['quarter']
    if backfill and backfill!='all' and not any(str(d['fiscal_year'])==backfill for d in keep):
        raise ValueError('対象の年度がありません')
    if not state['baseline']:
        mode=issuer.get('initial_import',cfg['initial_import'])
        if mode not in ('latest_fy','latest_quarter','all','new_only'):raise ValueError('初回取得設定が不正です')
        state['baseline']=dict(at=now(),initial_import=mode,fy=fy,quarter=q)
        # 静的リストで年度が特定できない場合は未分類で保存。
        state['skip']=[d['document_id'] for d in items if d['document_id'] not in repo.records and
            (mode=='new_only' or mode in ('latest_fy','latest_quarter') and
             ((d['fiscal_year'] is not None and d['fiscal_year']!=fy)
              or mode=='latest_quarter' and d['quarter'] is not None and d['quarter']!=q))]
    skip=set(state['skip'])
    if backfill:skip.difference_update(d['document_id'] for d in keep if backfill in ('all',str(d['fiscal_year'])))
    skip.difference_update(repo.records)
    state['skip']=sorted(skip)
    return [d for d in keep if d['document_id'] not in skip]

def fetch(repo,d,web,refresh=False):
    key=d['document_id'];old=repo.records.get(key);stamp=now()
    req=due(old,repo.cfg,stamp,refresh)
    if old and (old['item']['listed_size']!=d['listed_size'] or not repo.intact(old,'pdf')):req='full'
    data=None;headers={}
    if req!='skip':
        data,headers=web.get(d['source_url'],pdf=True,validators=old.get('headers') if req=='conditional' else None)
        if data is None and req!='conditional':raise ValueError('PDFを受信できませんでした')
    result=repo.handle(d,data,'web')
    rec=repo.records[key]
    if req!='skip':
        rec.update(checked_at=stamp)
        if data is not None:rec.update(full_at=stamp,headers=headers)
    return result

def sync(output,issuer,cfg,*,preview=False,refresh=False,backfill=None,repair=False,web=None,log=print):
    repo=Repository(output,issuer,cfg)
    with lock(repo.admin):
        repo.load();web=web or make_web(issuer,cfg)
        run=dict(started=now(),errors=[],counts={},code=issuer['code'])
        try:
            raw,_=web.get(issuer['source']['url'])
            allitems=listing(issuer,raw,web=web,backfill=backfill);docs=targets(repo,allitems,backfill)
            run.update(listed=len(allitems),selected=len(docs))
            log(f"{repo.code}　掲載 {len(allitems)} 件　対象 {len(docs)} 件")
            if preview:
                for d in docs:
                    action=due(repo.records.get(d['document_id']),cfg,now(),refresh)
                    log(f"{action}　{d['fiscal_period']}　{d['title']}\n    {d['source_url']}")
                return run
            save(repo.statefile,repo.state)
            counts=Counter();attempted=set()
            for d in docs:
                key=d['document_id'];attempted.add(key)
                try:
                    action=fetch(repo,d,web,refresh)
                    counts[action]+=1
                    if action!='skip':log(f"{action}　{d['title']}")
                except Exception as err:
                    if key in repo.records:repo.records[key]['full_at']=''
                    run['errors'].append(dict(title=d['title'],error=str(err)));log('取得失敗　'+d['title']+'　'+str(err))
                    if isinstance(err,RateLimit):break
            # 保存済みの別年度、手元から追加した資料を含め、必要なものだけオフラインで再生成。
            for key,rec in list(repo.records.items()):
                if key in attempted:continue
                if not (repair or repo.updated or rec['extractor']!=repo.signature):continue
                try:counts[repo.handle(rec['item'],origin=rec['origin'])]+=1
                except Exception as err:run['errors'].append(dict(title=rec['item']['title'],error=str(err)))
            repo.finish(force=repair,complete=not run['errors'])
            run.update(counts=dict(counts),documents=len(repo.records))
            log(f"{repo.code}　新規 {counts['new']}　改訂 {counts['revised']}　再生成 {counts['rebuilt']}　変更なし {counts['skip']}　失敗 {len(run['errors'])}")
            return run
        except Exception as e:
            run['errors'].append(dict(error=str(e)));raise
        finally:
            if not preview:
                run['finished']=now()
                save(repo.admin/'last_run.json',run)

def read_pdf(path,cfg):
    if not path.is_file() or path.suffix.lower()!='.pdf':raise ValueError('PDFを選択してください')
    if path.stat().st_size>cfg['max_pdf_mb']*1024**2:raise ValueError('サイズ上限を超えています')
    return path.read_bytes()

def _published(value):
    if value is None:return None
    try:
        if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):raise ValueError
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ValueError('公表日には実在する日付を YYYY-MM-DD で指定してください') from exc

def _v3_files(path):
    """旧版の正規の配置だけを調べ、管理用の履歴や作業ファイルを除く。"""
    if (path/'Output').is_dir():path=child(path,'Output')
    if path.parent.name=='JSON':
        root=path.parent.parent
        files=path.glob('*.json')
    elif path.name=='JSON':
        root=path.parent
        files=path.glob('*/*.json')
    elif (path/'JSON').is_dir():
        root=path
        files=path.glob('JSON/*/*.json')
    else:
        root=path
        files=path.glob('*/JSON/*/*.json')
    for p in sorted(files):
        if child(root,p)!=p:raise ValueError(f'旧版のJSONの配置が不正です　{p}')
        yield p

def _migrate_v3(path,issuer,cfg):
    code=issuer['code'];found=False;seen=set()
    for p in _v3_files(path):
        found=True
        doc=read(p)
        if doc['issuer']['code']!=code:continue
        v4=doc.get('schema_version')==4
        if v4:
            validate_brief(doc,code)
            if doc['issuer']['issuer_id']!=issuer['issuer_id']:raise ValueError('移行前後で企業IDが異なります')
        else:validate(doc,code)
        rec=as_record(doc,None)
        base=p.parents[2];item=rec['item'];origin=rec['origin']
        if child(base,rec['paths']['json'])!=p:raise ValueError(f'旧版のJSONの配置が一致しません　{p}')
        pdf=child(base,rec['paths']['pdf'])
        data=read_pdf(pdf,cfg);sha=digest(data)
        if sha!=rec['sha256']:raise ValueError(f'旧版の原本とハッシュが一致しません　{pdf}')
        url=item['source_url']
        if origin=='local' and not url:
            key=digest((code+':local:'+sha).encode())[:20]
        elif origin=='web' and url:
            # 移行時は通信しない。手元取込専用の会社にも移行元のHTTPS出典を残す。
            src=issuer['source']
            hosts=src.get('allowed_hosts') or [urlsplit(src.get('url') or url).hostname]
            if checked_url(url,allowed_hosts=hosts)!=url:raise ValueError(f'旧版のURLが不正です　{p}')
            key=digest(url.encode())[:20]
        else:raise ValueError(f'旧版の取込区分とURLが一致しません　{p}')
        if key!=item['document_id'] or key in seen:raise ValueError(f'旧版の資料IDが不正または重複しています　{p}')
        seen.add(key)
        published=_published(doc['document'].get('published_on'))
        if published and not v4:
            profile=load_profile(sha,code)
            if not profile or profile['as_of']!=published:item['published_on']=published
        yield item,data,origin
    if not found:
        raise ValueError('v3・v4 の Output または会社フォルダ、v1/v2 の DaiichiIR_Data、agent、資料フォルダを指定してください')

def migrate_items(path,issuer,cfg):
    """v1/v2とv3の正本を検証し、原本と資料情報を引き継いで再抽出する。"""
    path=Path(path).resolve()
    if (path/'agent/manifest.json').is_file():path=child(path,'agent')
    if (path/'manifest.json').is_file():
        docs=read(path/'manifest.json')['documents']
    elif (path/'metadata.json').is_file():docs=[dict(read(path/'metadata.json'),pdf='source.pdf')]
    else:
        yield from _migrate_v3(path,issuer,cfg)
        return
    if issuer['code']!='8750':raise ValueError('v1/v2 は第一ライフ専用です')
    for meta in docs:
        p=child(path,meta['pdf'])
        if p.name!='source.pdf':raise ValueError('旧版の原本ファイルではありません')
        data=read_pdf(p,cfg)
        if digest(data)!=meta['sha256']:raise ValueError(f'旧版の原本とハッシュが一致しません　{p}')
        item={k:meta[k] for k in FIELDS}
        if checked_url(item['source_url'])!=item['source_url'] or item['document_id']!=digest(item['source_url'].encode())[:20]:
            raise ValueError('旧版のURLまたは資料IDが不正です')
        yield item,data,'web'

def import_items(files,issuer,cfg,fy=None,quarter=None,category='手元資料',title=None,published=None):
    files=list(files)
    if not files:raise ValueError('フォルダ直下にPDFがありません')
    if title and len(files)!=1:raise ValueError('資料名は1件取込時だけ指定できます')
    published=_published(published)
    dates={'published_on':published} if published else {}
    for path in files:
        data=read_pdf(path,cfg);sha=digest(data)
        profile=load_profile(sha,issuer['code'])
        if profile:
            yield dict(profile['source'],**dates),data,'web';continue
        m=issuer['fiscal_end_month'];period=f'{fy+int(m!=12)}年{m}月期' if fy else '要確認'
        key=digest((issuer['code']+':local:'+sha).encode())[:20]
        yield dict(document_id=key,fiscal_year=fy,fiscal_period=period,quarter=quarter,category=category,
              company='グループ',label=title or path.stem,title=title or path.stem,source_url='',listed_size='',**dates),data,'local'

def ingest(output,issuer,cfg,items,log=print):
    r=Repository(output,issuer,cfg)
    with lock(r.admin):
        r.load();counts=Counter()
        try:
            for d,data,origin in items:
                prev=r.records.get(d['document_id'])
                if prev and origin=='web' and prev['sha256']!=digest(data):
                    raise ValueError('同じURLで別の版がすでにあります。既存の版を維持しました。最新の取得はsync --refreshを使ってください')
                if origin=='local' and prev and d['fiscal_year'] is None and prev['item']['fiscal_year'] is not None:
                    # 手元ファイルを再度、期間未入力で開いた場合は既存の分類を維持。
                    d=dict(prev['item'],published_on=d['published_on']) if d.get('published_on') else prev['item']
                sh=digest(data)
                if origin=='local':
                    same=[x for x in r.records.values() if x is not prev and x['sha256']==sh]
                    if same:
                        if not d.get('published_on'):
                            counts['skip']+=1;continue
                        if len(same)>1:raise ValueError('同じ原本の登録が複数あり、公表日の変更先を特定できません')
                        # 自動取得したPDFを手元から再指定した場合も公式の資料IDを維持する。
                        d=dict(same[0]['item'],published_on=d['published_on'])
                        origin=same[0]['origin']
                action=r.handle(d,data,origin)
                counts[action]+=1;log(f"{action}　{d['title']}")
            if r.updated:
                for rec in list(r.records.values()):
                    if r.public(rec)['issuer']!=r.issuer_id:r.handle(rec['item'],origin=rec['origin'],force=True)
        except Exception:
            r.finish(complete=False);raise
        r.finish()
        log(f"{r.code}　資料 {len(r.records)} 件　{r.base}")
        return dict(counts)

def verify(output,issuer,cfg):
    r=Repository(output,issuer,cfg)
    with lock(r.admin):return r.load().verify()

def rebuild(output,issuer,cfg):
    r=Repository(output,issuer,cfg)
    with lock(r.admin):
        r.load()
        for rec in list(r.records.values()):r.handle(rec['item'],origin=rec['origin'],force=True)
        r.finish(force=True)
        return r.verify()
