"""Samsungの通期連結報告書を公式の開示一覧・詳細ページと照合する。"""
from datetime import date
from http.client import HTTPException
import json
import re

from lxml import etree, html

# Samsung Global / Public Disclosures のキーワード検索（公式ページと同じGET）。
_INDEX = ('https://www.samsung.com/aemapi/v6/ir/disclosureList.startDate@.endDate@.'
          'keyword@Consolidated.recordCount@30.pageNum@1.siteCode@global.json')
_VIEW = 'https://www.samsung.com/global/ir/reports-disclosures/public-disclosure-view.{}/'
_PDF = 'https://images.samsung.com/is/content/samsung/assets/global/ir/docs/{}_con_quarter04_all'
_MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
_UNAVAILABLE = (OSError, HTTPException, ValueError, TypeError, KeyError, etree.LxmlError)


def _verified(item, entries, web):
    year = item['fiscal_year']
    title = f'{year} Consolidated Financial Statements'
    hits = [e for e in entries if isinstance(e, dict) and e.get('title') == title]
    if len(hits) != 1:
        return
    hit = hits[0]
    code = str(hit['irCode'])
    stamp = re.fullmatch(r'([A-Z][a-z]{2}) ([0-9]{1,2})[.] ([0-9]{4})', hit['date'])
    if not stamp or not re.fullmatch('[0-9]{1,10}', code):
        return
    pub = date(int(stamp[3]), _MONTHS.index(stamp[1]) + 1, int(stamp[2]))
    if not date(year, 12, 31) < pub <= date(year + 1, 12, 31):
        return
    link = _VIEW.format(code)
    raw, headers = web.get(link)
    if headers.get('final_url', link) != link:
        return
    tree = html.fromstring(raw.decode('utf-8-sig'))
    titles = tree.xpath('//div[@class="ir-public-view-title"]/strong/text()')
    dates = tree.xpath('//span[@class="ir-public-view-date"]/text()')
    links = tree.xpath('//div[@class="ir-public-view-content"]//a/@href')
    if titles == [title] and dates == [hit['date']] and links == [item['source_url']]:
        item.update(published_on=pub.isoformat(), date_reference=link)


def enrich(items, web):
    """2026年12月期以降の通期のみ。既知の6件・日付指定済み・未照合資料は変更しない。"""
    if web is None:
        return items
    targets = []
    for item in items:
        year = item.get('fiscal_year')
        if (item.get('quarter') == 4 and isinstance(year, int) and 2026 <= year <= 2099
                and not item.get('published_on') and not item.get('date_reference')
                and item.get('source_url') in (_PDF.format(year) + '.pdf', _PDF.format(year) + '_new.pdf')):
            targets.append(item)
    if not targets:
        return items
    try:
        raw, _ = web.get(_INDEX)
        resp = json.loads(raw)['response']
        if resp['statusCode'] != 200 or resp['siteCode'] != 'global':
            return items
        entries = resp['resultData']['irList']
        if not isinstance(entries, list):
            return items
    except _UNAVAILABLE:
        return items
    for item in targets:
        try:
            _verified(item, entries, web)
        except _UNAVAILABLE:
            # 開示案内が未掲載・形式変更・通信エラーでも、PDFの取得を継続する。
            continue
    return items
