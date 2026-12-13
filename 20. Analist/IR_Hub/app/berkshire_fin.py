"""Berkshire HathawayのForm 10-K/Qから当期の連結開示値だけを採用する。

四半期損益は左端の単独3か月を使わず年初来列を読む。連結現預金の代わりに
保険部門の残高や制限付現金を含むCF期末残高を返さない。営業利益も推定しない。
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

from standard import SEASON

SITE = 'https://www.berkshirehathaway.com/'
# 各年の会社公式 news/YYYYnews.html の Quarter Earnings 掲載日（米国現地日付）。
# SEC受理日とは異なり得る。PDF署名日のみで公表したとみなさない。
RELEASES = {
    (2023, 4): '2024-02-24',
    (2024, 4): '2025-02-22',
    (2025, 4): '2026-02-28',
    (2026, 1): '2026-05-02',
    (2026, 2): '2026-08-08',
    (2026, 3): '2026-11-07',
}
MONTHS = ('', 'January', 'February', 'March', 'April', 'May', 'June',
          'July', 'August', 'September', 'October', 'November', 'December')
QUARTER_ENDS = ('', 'March 31', 'June 30', 'September 30', 'December 31')
YTD = ('', 'First Quarter', 'First Six Months', 'First Nine Months', 'Year Ended December 31,')
BALANCE = ('TOTAL_ASSETS', 'TOTAL_LIABILITIES', 'TOTAL_EQUITY', 'PARENT_EQUITY', 'REDEEMABLE_NCI')


def _text(page):
    if page.get('method') in ('ocr', 'image_only'):
        return ''
    text = unicodedata.normalize('NFKC', page.get('text') or '').replace('’', "'")
    return '\n'.join(' '.join(x.split()) for x in text.splitlines() if x.strip())


def _source(y, q):
    if q == 4:
        return SITE + f'{y}ar/{y}10-k.pdf'
    return SITE + 'qtrly/' + ('1st','2nd','3rd')[q-1] + f'qtr{y%100:02d}.pdf'


def publication(doc):
    """会社・対象期間・公式URL・報告書署名と発表日を照合。未確認なら空文字。"""
    d = doc.get('document') or {}
    pages = doc.get('pages') or []
    y, q = d.get('fiscal_year'), d.get('quarter')
    if not pages or type(y) is not int or type(q) is not int or not 2000 <= y <= 2099 or q not in SEASON:
        return ''
    if (d.get('source_url') != _source(y, q) or d.get('issuer_id') not in (None, 'US_BRK')
            or (doc.get('issuer') or {}).get('code') not in (None, 'BRK-B')):
        return ''
    form = '10-K' if q == 4 else '10-Q'
    if d.get('category') not in (None, 'Form '+form):
        return ''
    term = 'fiscal year' if q == 4 else 'quarterly period'
    head = _text(pages[0])[:1000]
    if (not re.search(rf'(?m)^FORM {form}$', head)
            or f'For the {term} ended {QUARTER_ENDS[q]}, {y}' not in head
            or 'Commission file number 001-14905' not in head
            or 'BERKSHIRE HATHAWAY INC.' not in head):
        return ''
    declared = d.get('published_on')
    expected = RELEASES.get((y, q)) or declared
    if not expected or (declared and declared != expected):
        return ''
    try:
        dt = date.fromisoformat(expected)
    except (ValueError, TypeError):
        return ''
    if dt <= date(y, 3*q, 31 if q in (1,4) else 30):
        return ''
    stamp = f'Date: {MONTHS[dt.month]} {dt.day}, {dt.year} /S/'
    for p in reversed(pages):
        if 'SIGNATURE' not in (p.get('text') or ''):
            continue
        tail = re.split(r'(?m)^SIGNATURES?$', _text(p))
        if len(tail) == 2 and 'BERKSHIRE HATHAWAY INC.' in tail[1][:500] and stamp in tail[1][:500]:
            return dt.isoformat()
    return ''


def _statements(doc, y, q):
    groups = {}
    prefix = "BERKSHIRE HATHAWAY INC. and Subsidiaries CONSOLIDATED "
    bs = 'December 31,' if q == 4 else QUARTER_ENDS[q] + ', December 31,'
    years = f'{y} {y-1}'
    flows = years + (f' {y-2}' if q == 4 else '')
    pl = {2:'Second Quarter ', 3:'Third Quarter '}.get(q, '') + YTD[q]
    pl_years = flows + (' ' + years if q in (2,3) else '')
    headers = {
        'assets': f'BALANCE SHEETS (dollars in millions) {bs} {years} Assets',
        'liabs': f'BALANCE SHEETS (dollars in millions) {bs} {years} Liabilities',
        'pl': f'STATEMENTS OF EARNINGS (dollars in millions except per share amounts) {pl} {pl_years} Revenues:',
        'cf': f'STATEMENTS OF CASH FLOWS (dollars in millions) {YTD[q]} {flows} Cash flows from operating activities:',
    }
    for i,p in enumerate(doc['pages'],1):
        if 'CONSOLIDATED' not in (p.get('text') or '')[:200]:
            continue
        text = _text(p)
        front = ' '.join(text[:500].replace('(Unaudited)','').split())
        for kind, heading in headers.items():
            if (prefix + heading).lower() in front.lower():
                if kind in groups:
                    raise ValueError('連結計算書が重複')
                # 2023年の帰属利益は名称部分が2行に分かれている。
                text = re.sub(r'(attributable to Berkshire(?: Hathaway)?)\nshareholders ',r'\1 shareholders ',text)
                n = 2 if kind in ('assets','liabs') else 3 if q == 4 else 4 if kind == 'pl' and q in (2,3) else 2
                groups[kind] = (text, p.get('page',i), n, 2 if n == 4 else 0)
    if set(groups) != set(headers):
        raise ValueError('連結計算書・比較列・単位のいずれかが不一致')
    return groups


def _cell(statement, label):
    """科目・当期と比較期の列数を完全照合。内部検算用の数値も同じ規則で取得。"""
    text, page, count, column = statement
    number = r'(?:\d{1,3}(?:,\d{3})+|\d+)'
    token = rf'(?:{number}|\( *{number} *\)|[—–-])'
    head = rf'({label})\*? +' if label else r'()(?=\$)'
    matches = re.findall(rf'^{head}((?:\$ *)?{token}(?: +(?:\$ *)?{token}){{{count-1}}})$',text,re.M)
    if len(matches) != 1:
        raise ValueError('数値の行を一意に特定できません　' + label)
    name, data = matches[0]
    item = re.findall(token,data)[column]
    if item in ('—','–','-'):
        return None,name,page
    value = int(item.replace(',','').strip('() '))
    return (-value if item.startswith('(') else value),name,page


def _read(groups, y, q):
    results = {}
    def amount(kind,label,key=None):
        v,name,page = _cell(groups[kind], label)
        if v is None:
            raise ValueError('金額が非開示')
        if key:
            results[key] = (v,name or 'ASSETS',page)
        return v

    # 2023年の両面末尾には科目名がなく、通貨記号付きの総額が明記される。
    old = (y,q) == (2023,4)
    assets = amount('assets','' if old else 'Total assets','TOTAL_ASSETS')
    total = amount('liabs','' if old else "Total liabilities(?:, redeemable noncontrolling interests)? and shareholders' equity")
    liab = amount('liabs','Total liabilities','TOTAL_LIABILITIES')
    eq = amount('liabs',"Total shareholders' equity",'TOTAL_EQUITY')
    parent = amount('liabs',"Berkshire(?: Hathaway)? shareholders' equity",'PARENT_EQUITY')
    other = amount('liabs','Noncontrolling interests')
    redeem = 0
    if re.search('(?m)^Redeemable noncontrolling interests ',groups['liabs'][0]):
        v,name,page = _cell(groups['liabs'],'Redeemable noncontrolling interests')
        if v is not None:
            results['REDEEMABLE_NCI'] = (v,name,page)
            redeem = v
    if assets != total or assets != liab + redeem + eq or parent + other != eq:
        raise ValueError('連結貸借対照表の不一致')

    rev = amount('pl','Total revenues','REVENUE')
    gains = amount('pl',r'Investment(?: and derivative contract)? gains \(losses\)')
    cost = amount('pl','Total costs and expenses')
    em = amount('pl',r'Equity method earnings(?: \(losses\))?')
    before = amount('pl',r'Earnings(?: \(loss\))? before income taxes','PRETAX_PROFIT')
    tax = amount('pl',r'Income tax expense(?: \(benefit\))?')
    net_pattern = r'Net earnings(?: \(loss\))?'
    income = amount('pl',net_pattern,'NET_INCOME')
    minority = amount('pl','Earnings attributable to noncontrolling interests')
    attributed = amount('pl',net_pattern+r' attributable to Berkshire(?: Hathaway)? shareholders','NET_PARENT')
    if before != rev + gains - cost + em or income != before - tax or income != attributed + minority:
        raise ValueError('連結損益計算書の不一致')

    if amount('cf',net_pattern) != income:
        raise ValueError('CFとPLの純利益の不一致')
    cashflows = [amount('cf',f'Net cash flows from {activity} activities','CF_'+activity.upper())
                 for activity in ('operating','investing','financing')]
    capex = amount('cf','Purchases of property, plant and equipment and equipment held for lease','CAPEX')
    fx = amount('cf','Effects of foreign currency exchange rate changes')
    cash = 'cash and cash equivalents and restricted cash'
    delta = amount('cf',r'Increase(?: \(decrease\))? in '+cash)
    initial = amount('cf',cash.capitalize()+' at the beginning of the year')
    terminal = amount('cf',cash.capitalize()+r' at the end of the (?:year|first quarter|second quarter|third quarter)')
    if capex > 0 or sum(cashflows)+fx != delta or terminal-initial != delta:
        raise ValueError('連結キャッシュフロー計算書の不一致')
    return results


def extract_rows(doc, issuer):
    if (issuer.get('issuer_id') != 'US_BRK' or issuer.get('code') != 'BRK-B'
            or issuer.get('fiscal_end_month') != 12 or issuer.get('accounting') != 'US GAAP'
            or not issuer.get('name')):
        return []
    pub = publication(doc)
    if not pub:
        return []
    d = doc['document']
    y,q = d['fiscal_year'],d['quarter']
    try:
        values = _read(_statements(doc,y,q),y,q)
    except ValueError:
        return []
    from international import NAMES
    end = date(y,q*3,31 if q in (1,4) else 30).isoformat()
    title = d.get('title') or d.get('category') or ('Form 10-K' if q == 4 else 'Form 10-Q')
    source = SITE+'news/'+pub[:4]+'news.html' if (y,q) in RELEASES else '明示された公表日'
    rows = []
    for key,(value,name,page) in values.items():
        note = 'PDF署名日と発表日を照合。'+source
        if key == 'CAPEX':
            note += '。貸与設備の購入を含む。支出は負数。'
        if 'REDEEMABLE_NCI' in values and key in ('TOTAL_ASSETS','TOTAL_LIABILITIES','REDEEMABLE_NCI'):
            note += '。償還可能非支配持分は負債と資本の外に別掲。'
        if key == 'TOTAL_ASSETS' and (y,q) == (2023,4):
            note += '。資産欄末尾の金額を負債・持分側の総額と照合。'
        rows.append([issuer['issuer_id'],issuer['code'],issuer['name'],key,NAMES[key],value,
                     '百万','USD',f'{y}-12-31',SEASON[q],'' if key in BALANCE else f'{y}-01-01',
                     end,'実績','連結','全社','US GAAP',pub,'当初','採用',name,title,
                     page,d['source_url'],note])
    return rows
