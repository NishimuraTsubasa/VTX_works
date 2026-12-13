"""更新履歴の正本は管理状態。更新リストと索引は再生成可能。"""
from __future__ import annotations
from datetime import datetime
from uuid import uuid4
from storage import now,write

def stamp():
    return datetime.fromisoformat(now()).strftime('%Y-%m-%d %H:%M:%S')

def begin(st):
    previous=st.state.get('last_run',{})
    # 前回Excelを開いたままだった場合、次の出力に未反映の行も載せる。
    carried=list(previous.get('ids',[])) if previous.get('unwritten') else []
    st.state['last_run']={'stamp':stamp(),'ids':carried,'checks':{},'unwritten':True}
    st.save()

def record(st,issuer,source_key,item,data,headers=None):
    """同じISIN・URLの改訂と、既出内容の再掲を区別。URLと履歴を同時に確定。"""
    import hashlib
    key=st.require(issuer['isin'])
    sec=st.section(key)
    old=sec['urls'].get(source_key,{}) if source_key else {}
    before=old.get('sha256')
    digest=hashlib.sha256(data).hexdigest()
    revised=bool(before and before!=digest)
    if revised:item=dict(item,supersedes_sha256=before)
    status,rec=st.ingest(issuer,item,data,persist=False)
    if source_key:
        prior=list(dict.fromkeys(old.get('history',[])+([before] if revised else [])))
        when=now()
        sec['urls'][source_key]=dict(checked_at=when,full_at=when,headers=headers or {},
              sha256=digest,listed_size=item.get('listed_size'),history=[x for x in prior if x!=digest])
    if revised or status=='new':
        event={'id':uuid4().hex[:12],'at':stamp(),'isin':key,'sha256':digest,
               'previous':before or '','url':item.get('source_url',''),
               'change':'改訂' if revised else '新着','reviewed':False}
        st.state.setdefault('events',[]).append(event)
        st.state['last_run']['ids'].append(event['id'])
    st.save()
    return 'revised' if revised else status

def check(st,key,company,status,reason='',stats=None):
    st.require(key)
    stats=stats or {}
    row={'isin':key,'company':company,'status':status,'reason':str(reason)[:1600],
         'new':stats.get('new',0),'revised':stats.get('revised',0),
         'unchanged':stats.get('skip',0)+stats.get('rebuilt',0)}
    st.state['last_run']['checks'][key]=row
    if status in ('要確認','一部未取得'):
        st.state['pending'][key]=dict(isin=key,company=company,reason=row['reason'])
    elif status!='手元取込':
        st.state['pending'].pop(key,None)
    st.save()

def event_rows(st):
    for e in reversed(st.state.get('events',[])):
        if e['isin'] not in st.allowed:continue
        section=st.state['issuers'][e['isin']]['documents']
        rec=section[e['sha256']]
        old=section.get(e.get('previous'),{})
        d=rec['document']
        flag='分析済み' if e['reviewed'] else ('要再分析' if e['change']=='改訂' else '未分析')
        yield dict(id=e['id'],at=e['at'],isin=e['isin'],company=rec['issuer']['name'],
            change=e['change'],analysis=flag,url=e['url'] or d.get('url',''),
            old_pdf='Research/'+old['pdf'] if old else '',
            **{k:'Research/'+rec[k] for k in ['pdf','json','txt']},
            **{k:d.get(k) or '' for k in ['period','category','title','published_on']})

def review(st,ids,done=True):
    selected=set(ids)
    events=[e for e in st.state.get('events',[]) if e['isin'] in st.allowed and e['id'] in selected]
    if not selected or len(events)!=len(selected):raise ValueError('更新IDが存在しないか、現在の企業一覧の対象外です')
    for e in events:e['reviewed']=done
    st.save()

def report(st):
    import change_book
    latest=st.state.setdefault('last_run',{'ids':[],'checks':{},'stamp':stamp()})
    ids=set(latest['ids'])
    history=list(event_rows(st))
    changes=[e for e in history if e['id'] in ids]
    checks=[v for k,v in latest['checks'].items() if k in st.allowed]
    path=st.output/'Updates.xlsx'
    book=change_book.build(changes,history,checks,latest['stamp'])
    try:write(path,book)
    except PermissionError as exc:
        raise RuntimeError('Updates.xlsx を更新できません。変更履歴は保存しました。Excelを閉じてメニュー11で再作成してください。') from exc
    latest['unwritten']=False
    st.save()
    print('更新一覧　新着',sum(e['change']=='新着' for e in changes),'件　改訂',sum(e['change']=='改訂' for e in changes),'件')
    print(path)
    return path

def finish(st):
    try:
        st.publish()
    finally:
        report(st)
