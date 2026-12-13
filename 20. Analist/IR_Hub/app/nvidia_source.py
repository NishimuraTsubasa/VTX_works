"""Discover only NVIDIA fiscal earnings releases and their official print PDFs."""
from __future__ import annotations

from datetime import date
import re
from urllib.parse import urlsplit
from lxml import html
from source import checked_url, digest

HOST = 'nvidianews.nvidia.com'
ROOT = 'https://' + HOST
NVIDIA = ROOT + '/news?q=earnings'
_Q = ('first','second','third','fourth')
_RELEASE = re.compile(r'/news/nvidia-announces-financial-results-for-(first|second|third|fourth)-quarter-(?:and-)?fiscal-(20\d{2})/?')
_PDF = re.compile(r'/_gallery/download_pdf/[0-9a-f]{24}/?')
_MONTHS = 'January February March April May June July August September October November December'.split()

# Confirmed historical URLs. Only used for explicit archive requests if absent
# from the paginated index. Never treat a broken or empty index as an update.
_ARCHIVE = {
    (2024,4): ('65d669a33d63329bbf62672a','2024-02-21'),
    (2025,4): ('67bf85d73d633281c6875f57','2025-02-26'),
    (2026,4): ('699f6ab43d6332ccaa689907','2026-02-25'),
    (2027,1): ('6a0e17dc3d633295d45282e6','2026-05-20'),
    (2027,2): ('6a8f4ad73d6332b41f76ab70','2026-08-26'),
    (2027,3): ('6afcc55b3d633299c104d103','2026-11-17'),
}


def _urls(tree, base):
    for link in tree.xpath('//a[@href]/@href'):
        try:
            yield checked_url(link,base=base,allowed_hosts=(HOST,))
        except ValueError:
            continue


def _index(raw):
    tree = html.fromstring(raw)
    pages, more = {}, set()
    for url in _urls(tree, NVIDIA):
        if url.startswith(NVIDIA+'&page=') and url.split('=')[-1].isdigit():
            more.add(url)
        path = urlsplit(url).path
        m = _RELEASE.fullmatch(path)
        if m:
            key = int(m[2]), _Q.index(m[1])+1
            pages[key] = ROOT+path
    return pages, more


def _article(raw, page, year, quarter):
    tree = html.fromstring(raw)
    heading = ' '.join(' '.join(tree.xpath('//h1//text()')).split()).lower()
    expected = f'nvidia announces financial results for {_Q[quarter-1]} quarter fiscal {year}'
    if heading.replace(' quarter and fiscal ',' quarter fiscal ') != expected:
        raise ValueError(f'NVIDIAの決算記事と決算期が一致しません　{page}')
    links = {u for u in _urls(tree,page)
             if not urlsplit(u).query and _PDF.fullmatch(urlsplit(u).path)}
    if len(links)!=1:
        raise ValueError(f'NVIDIAの決算PDFを一意に特定できません　{page}')
    when = tree.xpath('normalize-space(//*[contains(concat(" ", normalize-space(@class), " "), " article-date ")])')
    m = re.fullmatch(r'([A-Za-z]+) (\d{1,2}), (20\d{2})',when)
    if not m or m[1] not in _MONTHS:
        raise ValueError(f'NVIDIAの公表日を特定できません　{page}')
    published = date(int(m[3]),_MONTHS.index(m[1])+1,int(m[2]))
    return links.pop(),published.isoformat()


def nvidia(issuer,raw,web,backfill=None):
    """Use fiscal start years for the hub, and end years for NVIDIA's fiscal labels."""
    if (issuer['source']['url']!=NVIDIA or issuer['fiscal_end_month']!=1
            or issuer.get('issuer_id')!='USNVDA'):
        raise ValueError('NVIDIAの企業ID・取得先・決算月を確認してください')
    pages,more = _index(raw)
    if not pages:
        raise ValueError('NVIDIAの公式ニュース一覧に決算記事がありません')
    selected = set(sorted(pages,reverse=True)[:4])
    if backfill:
        # Follow only official, consecutive archive pages. Stop when the requested
        # fiscal year is complete, or older entries have already been reached.
        wanted = int(backfill)+1 if backfill!='all' else None
        for number in range(2,21):
            if wanted and (min(pages)[0]<wanted or all((wanted,q) in pages for q in range(1,5))):
                break
            url = NVIDIA + f'&page={number}'
            if url not in more:
                break
            raw,_ = web.get(url)
            other,more = _index(raw)
            if not other:
                break
            pages.update(other)
        selected.update(k for k in set(pages)|set(_ARCHIVE) if wanted is None or k[0]==wanted)
    docs=[]
    for year,q in sorted(selected,reverse=True):
        page=pages.get((year,q))
        if page:
            article,_ = web.get(page)
            url, published = _article(article,page,year,q)
        else:
            token,published = _ARCHIVE[year,q]
            url = ROOT + '/_gallery/download_pdf/'+token+'/'
        docs.append(dict(document_id=digest(url.encode())[:20],fiscal_year=year-1,
            fiscal_period=f'{year}年1月期',quarter=q,category='Earnings Release',
            company=issuer['name'],label='資料',title=f'NVIDIA FY{year} Q{q} Earnings Release',
            source_url=url,listed_size='',published_on=published))
    return docs
