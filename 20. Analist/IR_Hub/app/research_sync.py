"""承認済みサイトの更新。新資料、同一URLの改訂、再掲、取得保留を分ける。"""
from __future__ import annotations
from datetime import datetime,timedelta
import source,storage,text_links,wikidata_issuer,changes
from urllib.parse import urlsplit
from direct_links import origin
from id_bridge import normalize_isin
from research_store import oneline
from storage import now,read

def directory(folder):
    def get(name,default):
        f=folder/name
        return read(f) if f.is_file() else default
    initial={}
    for co in get('examples.json',{}).get('companies',[]):
        if co.get('isin') and co.get('ir_url'):
            initial[co['isin']]=dict(co,url=co['ir_url'])
    for co in get('jp_sites.json',[]):initial[co['isin']]=dict(initial.get(co['isin'],{}),**co)
    for co in get('text_sites.json',[]):initial[co['isin']]=dict(initial.get(co['isin'],{}),**co)
    sites={co['isin']:co for co in get('site_candidates.json',[])}
    return initial,sites

def identify(row,directory_data,cfg):
    key=normalize_isin(oneline(row['ISIN']))
    presets,sites=directory_data
    ref=presets.get(key,{})
    name=oneline(row.get('Name') or ref.get('name'))
    code=oneline(row.get('Code') or ref.get('code'))
    if code and ref.get('code') and code.upper()!=ref['code'].upper():
        raise ValueError('ISINと登録済みコードの組合せが異なります')
    approved=oneline(row.get('Approved')).casefold()
    if approved not in ('yes','no',''):raise ValueError('Approved は yes、no または空欄で入力します')
    url=oneline(row.get('Results_URL') or row.get('IR_URL') or row.get('Website') or ref.get('url'))
    if approved=='no':raise ValueError('Approved が no のため停止しています')
    if not url:
        guess=sites.get(key)
        if not guess and cfg.get('text_lookup_enabled') is True:
            guess=wikidata_issuer.lookup(key,timeout=cfg['timeout_seconds'])
        if guess:raise ValueError('企業サイト候補　'+guess['name']+'　'+guess['website']+'　公式情報と利用条件を確認し、Name と URL を入力してください')
        raise ValueError('Name と確認した公式IRのURLを入力するか、メニュー10のサイト候補照会を設定してください')
    parsed=urlsplit(url)
    if parsed.query or parsed.fragment or not parsed.hostname:
        raise ValueError('認証情報・クエリのない公式HTTPS URLを指定してください')
    url,hosts=origin({'source':{'url':url}})
    host=hosts[0]
    if not name:raise ValueError('Name に発行体の会社名を入力してください')
    if approved!='yes':
        raise ValueError('登録候補　'+url+'　利用条件を確認後に Approved へ yes と記入してください。'+ref.get('terms_url',''))
    return dict(name=name,code=code,isin=key,fiscal_end_month=ref.get('fiscal_end_month'),
        source=dict(type='links',url=url,allowed_hosts=[host]))

def _elapsed(stamp,hours):
    return (not stamp or datetime.fromisoformat(now())-datetime.fromisoformat(stamp)>=timedelta(hours=hours))

def fetch_one(store,issuer,item,web,force=False):
    key=issuer['isin'];sec=store.section(key);cfg=store.cfg
    url=source.checked_url(item['source_url'],base=issuer['source']['url'],allowed_hosts=issuer['source']['allowed_hosts'])
    prev=sec['urls'].get(url,{})
    old=sec['documents'].get(prev.get('sha256'))
    if old and not force and old.get('extractor')!=store.sig:
        pdf=store.path(old['pdf'])
        if pdf.is_file() and storage.file_hash(pdf)==prev['sha256']:
            store.ingest(issuer,dict(item,listing_url=issuer['source']['url']),pdf.read_bytes(),force=True)
            old=sec['documents'][prev['sha256']]
    good=old and store.valid(old,verify=True)
    full=force or not good or _elapsed(prev.get('full_at'),24*cfg['full_check_days']) or prev.get('listed_size')!=item.get('listed_size')
    if not full and not _elapsed(prev.get('checked_at'),cfg['recheck_hours']):return 'skip'
    data,headers=web.get(url,pdf=True,validators=None if full else prev.get('headers'))
    when=now()
    if data is None:
        if full:raise ValueError('原本を確認できませんでした')
        prev['checked_at']=when;store.save();return 'skip'
    final=source.checked_url(headers.get('final_url') or url,base=url,allowed_hosts=issuer['source']['allowed_hosts'])
    item=dict(item,listing_url=issuer['source']['url'],final_url=final)
    return changes.record(store,issuer,url,item,data,headers)

def collect(store,issuer,*,preview=False,force=False,backfill=None,web=None):
    store.require(issuer['isin'])
    src=issuer['source']
    web=web or source.Web(store.cfg,base=src['url'],allowed_hosts=src['allowed_hosts'])
    web.check_robots=True
    raw,headers=web.get(src['url'])
    web.text_start_url=headers.get('final_url') or src['url']
    rows=text_links.discover(issuer,raw,web,backfill=backfill)
    results=dict(new=0,skip=0,rebuilt=0,revised=0,errors=[])
    print(issuer['name'],len(rows),'件の候補')
    for item in rows:
        if preview:
            print('　',item['category'],item['title'],'\n　',item['source_url']);continue
        try:
            status=fetch_one(store,issuer,item,web,force)
            results[status]+=1
            if status!='skip':print('　',{'new':'新規','revised':'改訂','rebuilt':'再処理'}[status],item['title'],flush=True)
        except (ValueError,OSError,RuntimeError,source.RateLimit) as exc:
            results['errors'].append(item['title']+'　'+str(exc)[:250])
            if isinstance(exc,source.RateLimit):break
    if not preview:print('　新規 {new}　改訂 {revised}　再抽出 {rebuilt}　変更なし {skip}'.format(**results))
    return results

def run(store,folder,rows,*,preview=False,force=False,backfill=None):
    """rows は検証済みの Companies シートだけ。既存状態や候補から銘柄を追加しない。"""
    if set(rows)!=store.allowed:raise ValueError('対象ISINの不一致')
    if not rows:print('対象は0社です。input/Companies.xlsx の Companies シートに登録してください。')
    directory_data=directory(folder)
    if not preview:
        changes.begin(store)
        store.state['pending']={}
    errors=0
    for key,row in rows.items():
        store.require(key)
        if key!=normalize_isin(row.get('ISIN')):raise ValueError('対象ISINの不一致')
        name=oneline(row.get('Name') or directory_data[0].get(key,{}).get('name'))
        reason='';stats={}
        if oneline(row.get('Approved')).casefold()=='no':
            status='停止中';reason='Approved が no のためサイト照会と巡回を停止中です'
        else:
            try:
                issuer=identify(row,directory_data,store.cfg);name=issuer['name']
                print(key,name,issuer['source']['url'],flush=True)
                stats=collect(store,issuer,preview=preview,force=force,backfill=backfill)
                if stats['errors']:
                    status='一部未取得' if sum(stats[x] for x in ('new','skip','revised','rebuilt')) else '要確認'
                    reason=f"{len(stats['errors'])}件未取得　"+' ／ '.join(stats['errors'][:3])
                else:
                    status='更新あり' if stats['new']+stats['revised'] else '変更なし'
            except Exception as exc:
                status='要確認';reason=str(exc)
        if reason:print(key,status,reason,flush=True)
        if status in ('要確認','一部未取得'):errors+=1
        if not preview:changes.check(store,key,name,status,reason,stats)
    if not preview:changes.finish(store)
    return 2 if errors else 0
