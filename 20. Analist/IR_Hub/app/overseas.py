"""Berkshire Hathaway の年次・四半期中間ページを解決。掲載されたPDFだけを取得する。"""
from __future__ import annotations
from datetime import date
from http.client import HTTPException
from urllib.parse import urlsplit
import re
from lxml import etree, html
from berkshire_fin import MONTHS, RELEASES
from source import checked_url, digest

BERKSHIRE='https://www.berkshirehathaway.com/reports.html'
HOST='www.berkshirehathaway.com'

def _urls(raw,base):
    for href in html.fromstring(raw).xpath('//a[@href]/@href'):
        try: yield checked_url(href,base=base,allowed_hosts=(HOST,))
        except ValueError: continue

def _earnings_dates(raw, year):
    """公式ニュースの発表日と決算期を結ぶ。予告記事や判定の曖昧な掲載は使わない。"""
    periods = {}
    numbers = {'first':1, 'second':2, 'third':3, 'fourth':4}
    months = {name.lower():i for i,name in enumerate(MONTHS) if name}
    base = f'https://{HOST}/news/{year}news.html'
    for dd in html.fromstring(raw).xpath('//dd'):
        caption = ' '.join(dd.text_content().split())
        hit = re.fullmatch(r'(First|Second|Third|Fourth) Quarter Earnings (20[0-9]{2})',caption,re.I)
        if not hit:
            continue
        fy,q = int(hit[2]),numbers[hit[1].lower()]
        if fy + int(q==4) != year:
            continue
        dates = periods.setdefault((fy,q),set())
        links = dd.xpath('preceding-sibling::*[1][self::dt]//a[@href]')
        if len(links)!=1:
            dates.add(None)
            continue
        anchor = links[0]
        label = ' '.join(anchor.text_content().split())
        stamp = re.fullmatch(r'([A-Za-z]+) ([0-9]{1,2}), (20[0-9]{2})',label)
        if not stamp or int(stamp[3])!=year:
            dates.add(None)
            continue
        try:
            dt = date(year,months[stamp[1].lower()],int(stamp[2]))
            url = checked_url(anchor.get('href'),base=base,allowed_hosts=(HOST,))
        except (KeyError,ValueError):
            dates.add(None)
            continue
        # IR掲載日と同社リリースのファイル名（例 nov0726.pdf）が合うことを確認。
        filename = f'{MONTHS[dt.month][:3].lower()}{dt.day:02d}{year%100:02d}.pdf'
        if (urlsplit(url).path.lower() != '/news/'+filename
                or dt <= date(fy,3*q,31 if q in (1,4) else 30)):
            dates.add(None)
            continue
        dates.add(dt.isoformat())
    return {k:next(iter(d)) for k,d in periods.items() if len(d)==1 and None not in d}

def _release_index(web,year):
    try:
        raw,_=web.get(f'https://{HOST}/news/{year}news.html')
        return _earnings_dates(raw,year)
    except (OSError,HTTPException,ValueError,etree.ParserError):
        # 一覧の欠損時も原本を取得する。レート制限は呼出し元に伝える。
        return {}

def berkshire(issuer,raw,web,backfill=None):
    if issuer['source']['url']!=BERKSHIRE or issuer['fiscal_end_month']!=12:
        raise ValueError('Berkshireの取得先と決算月を確認してください')
    pages={}
    for target in _urls(raw,BERKSHIRE):
        path=urlsplit(target).path
        q=re.fullmatch(r'/qtrly/links(1st|2nd|3rd)qtr(\d{2})\.html',path,re.I)
        y=re.fullmatch(r'/(20\d{2})ar/linksannual(\d{2})\.html',path,re.I)
        if q and int(q[2])<90:
            key=(2000+int(q[2]),int(q[1][0]))
        elif y and y[1][2:]==y[2]:
            key=(int(y[1]),4)
        else:continue
        pages[key]=target
    if not pages:raise ValueError('Berkshireの年次・四半期一覧を確認してください')
    # 通常は直近4報告期。別の年を指定した場合はその年の中間ページもたどる。
    chosen=set(sorted(pages,reverse=True)[:4])
    if backfill:
        chosen.update(k for k in pages if backfill in ('all',str(k[0])))
    docs=[]
    indexes={}
    for year,q in sorted(chosen,reverse=True):
        page=pages[(year,q)];data,_=web.get(page)
        relative=(f'/{year}ar/{year}10-k.pdf' if q==4 else
                  '/qtrly/'+('1st','2nd','3rd')[q-1]+f'qtr{str(year)[-2:]}.pdf')
        links={u for u in _urls(data,page) if urlsplit(u).path.lower()==relative}
        if len(links)!=1:
            if backfill=='all' and (year,q) not in sorted(pages,reverse=True)[:4]:continue
            raise ValueError(f'{year} 年 Q{q} の提出書類のPDFが一意に特定できません　{page}')
        url=links.pop()
        form='10-K' if q==4 else '10-Q'
        title=f'{year} '+('Annual' if q==4 else f'Q{q}')+' Form '+form
        docs.append(dict(document_id=digest(url.encode())[:20],fiscal_year=year,
            fiscal_period=f'{year}年12月期',quarter=q,category='Form '+form,
            company=issuer['name'],label='資料',title=title,source_url=url,listed_size=''))
        if (year,q) not in RELEASES:
            news_year=year+int(q==4)
            if news_year not in indexes:
                indexes[news_year]=_release_index(web,news_year)
            published=indexes[news_year].get((year,q))
            if published:
                docs[-1].update(published_on=published,date_reference=f'https://{HOST}/news/{news_year}news.html')
    return docs
