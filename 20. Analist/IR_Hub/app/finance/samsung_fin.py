"""Samsung Electronics 英語連結財務諸表。KRW の当期累計列と当期末残高に限定する。"""
from __future__ import annotations

from datetime import date
import re
import unicodedata

from standard import SEASON

COMPANY = 'Samsung Electronics Co., Ltd. and its subsidiaries'
ENDS = {1: ('March 31', '03-31', 'three-month periods'), 2: ('June 30', '06-30', 'six-month periods'),
        3: ('September 30', '09-30', 'nine-month periods'), 4: ('December 31', '12-31', 'years')}
# Samsung 公式サイトの public-disclosure-view.番号 / 韓国 DART の rcpNo。
FILINGS = {
    (2023, 4): ('2024-02-19', '84125'),
    (2024, 4): ('2025-02-18', '84315'),
    (2025, 4): ('2026-02-12', '84565'),
    (2026, 1): ('2026-05-15', '20260515002181'),
    (2026, 2): ('2026-08-14', '20260814003699'),
    (2026, 3): ('2026-11-16', '20261116001482'),
}
BS, PL, CF = 'FINANCIAL POSITION', 'PROFIT OR LOSS', 'CASH FLOWS'
PARENT = 'Equity attributable to owners of the parent company'
LABELS = {
    BS: {'CASH_EQUIV': 'Cash and cash equivalents', 'TOTAL_ASSETS': 'Total assets',
         'TOTAL_LIABILITIES': 'Total liabilities', 'TOTAL_EQUITY': 'Total equity',
         '_minority': 'Non-controlling interests'},
    PL: {'REVENUE': 'Revenue', 'GROSS_PROFIT': 'Gross profit', 'OP_PROFIT': 'Operating profit',
         'PRETAX_PROFIT': 'Profit before income tax', 'NET_INCOME': 'Profit for the (?:period|year)',
         'NET_PARENT': 'Owners of the parent company', '_other': 'Non-controlling interests'},
    CF: {'CF_OPERATING': 'Net cash (?:from|provided by|used in) operating activities',
         'CF_INVESTING': 'Net cash (?:from|provided by|used in) investing activities',
         'CF_FINANCING': 'Net cash (?:from|provided by|used in) financing activities',
         'CAPEX': 'Acquisition of property, plant and equipment'},
}
AMOUNT = r'\d{1,3}(?:,\d{3})+'
TOKEN = rf'(?:{AMOUNT}|\({AMOUNT}\)|[-—–])'


def _text(p):
    if p.get('method') in ('ocr', 'image_only', 'verified_transcript'):
        return ''
    t = unicodedata.normalize('NFKC', p.get('text') or '')
    # 横向きページを縦の文字列として読んだときは文字・行とも逆順で現れる。
    if 'seiraidisbus' in t[:100]:
        t = t[::-1]
    return ' '.join(t.split())


def _period(doc):
    d = doc.get('document') or {}
    pages = doc.get('pages') or []
    if not pages:
        return None
    cover = _text(pages[0])
    for q, (stamp, _, _) in ENDS.items():
        title = ('Interim ' if q != 4 else '') + 'Consolidated Financial Statements'
        m = re.match(re.escape(f'{COMPANY} {title} {stamp}, ') + r'(20\d\d) and (20\d\d)\b', cover, re.I)
        if m:
            y = int(m[1])
            if int(m[2]) != y - 1 or str(d.get('fiscal_year') or y) != str(y) or str(d.get('quarter') or q) != str(q):
                return None
            return y, q
    return None


def publication(doc):
    """対象が特定でき、明示された公表日または照合済みの開示日があるときだけ返す。"""
    period = _period(doc)
    if not period:
        return ''
    y, q = period
    d = doc.get('document') or {}
    raw = d.get('published_on')
    if not raw and d.get('source_url') == f'https://images.samsung.com/is/content/samsung/assets/global/ir/docs/{y}_con_quarter0{q}_all.pdf':
        raw = FILINGS.get(period, ('', ''))[0]
    try:
        pub = date.fromisoformat(str(raw)).isoformat()
    except ValueError:
        return ''
    return pub if pub >= f'{y}-{ENDS[q][1]}' else ''


def _statement(t, y, q):
    """照合済みの表名・列数を返す。半期・9か月の損益計算書は単独四半期4列の後に累計4列。"""
    stamp, _, span = ENDS[q]
    for kind in LABELS:
        title = ('INTERIM ' if q < 4 else '') + 'CONSOLIDATED STATEMENTS OF ' + kind
        if not (t.startswith(COMPANY + ' ' + title) or t.endswith(title + ' ' + COMPANY)):
            continue
        if 'In millions of Korean won' not in t:
            continue
        wide = kind == PL and q in (2, 3)
        count = 8 if wide else 4
        years = ' '.join([str(y), str(y-1)] * (count//2))
        units = ' '.join(['KRW KRW USD USD'] * (count//4))
        period = f'For the {span} ended {stamp},'
        if kind == BS:
            period = f'{stamp}, December 31, {stamp}, December 31,'
        elif wide:
            period = f'For the three-month periods ended {stamp}, ' + period
        if f'{period} Notes {years} {units}' in t or (wide and f'{units} Notes {years} {period}' in t):
            return kind, count
    return None, 0


def _amount(token):
    if token in ('-', '—', '–'):
        return None
    return int(token.strip('()').replace(',', '')) * (-1 if token.startswith('(') else 1)


def _read(doc, y, q):
    values = {}
    for i, p in enumerate(doc['pages'][:24], 1):
        t = _text(p)
        kind, count = _statement(t, y, q)
        if not kind:
            continue
        page = p.get('page', i)
        for key, label in LABELS[kind].items():
            pattern = rf'(?<!\S)({label})(?: \d{{1,2}}(?:, ?\d{{1,2}})*)?((?: {TOKEN}){{{count}}})(?!\S| {TOKEN}(?: |$))'
            for match in re.finditer(pattern, t):
                v = _amount(match[2].split()[count - 4])
                if v is None or (key == 'CAPEX' and v >= 0):
                    continue
                if key in values:
                    return {}
                values[key] = (v, match[1], page, kind)
                if key == '_minority' and PARENT in t[:match.start()]:
                    # 使用するのは原表の小計。差し引きで新しい数値を作らない。
                    subtotal = re.search(rf'((?: {TOKEN}){{4}}) $', t[:match.start()])
                    if subtotal:
                        parent = _amount(subtotal[1].split()[0])
                        if parent is not None:
                            values['PARENT_EQUITY'] = (parent, PARENT, page, BS)
    for total, left, right in [('TOTAL_ASSETS', 'TOTAL_LIABILITIES', 'TOTAL_EQUITY'),
                               ('TOTAL_EQUITY', 'PARENT_EQUITY', '_minority'),
                               ('NET_INCOME', 'NET_PARENT', '_other')]:
        if all(k in values for k in (total, left, right)):
            if values[total][0] != values[left][0] + values[right][0]:
                return {}
        elif left == 'PARENT_EQUITY':
            values.pop(left, None)
    return values


def extract_rows(doc, issuer):
    from international import NAMES
    d = doc.get('document') or {}
    src = d.get('source_url') or ('local:' + d['sha256'] if d.get('sha256') else '')
    if (str(issuer.get('code')) != '005930' or not issuer.get('issuer_id') or not issuer.get('name')
            or d.get('issuer_id', issuer['issuer_id']) != issuer['issuer_id'] or not src):
        return []
    pub = publication(doc)
    if not pub:
        return []
    y, q = _period(doc)
    title = d.get('title') or 'Consolidated Financial Statements'
    note = ''
    if (y, q) in FILINGS and pub == FILINGS[(y, q)][0]:
        ref = FILINGS[(y, q)][1]
        note = (f'Samsung公式の当該PDF開示日（開示番号{ref}）。' if q == 4 else
                f'韓国DART連結レビュー報告書の提出日（{ref}）。英訳PDF掲載日は未確認。')
    rows = []
    for key, (value, label, page, kind) in _read(doc, y, q).items():
        if key.startswith('_'):
            continue
        detail = note + ('有形固定資産の取得による支出のみ。' if key == 'CAPEX' else '')
        rows.append([issuer['issuer_id'], '005930', issuer['name'], key, NAMES[key], value,
                     '百万', 'KRW', f'{y}-12-31', SEASON[q], '' if kind == BS else f'{y}-01-01',
                     f'{y}-{ENDS[q][1]}', '実績', '連結', '全社', 'K-IFRS', pub, '当初', '採用',
                     label, title, page, src, detail])
    return rows
