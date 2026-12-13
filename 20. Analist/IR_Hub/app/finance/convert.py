"""メニュー14の内部処理。企業一覧と既存の原本を照合し、1社分だけを再計算する。

従来版の数値抽出エンジンは独立したプロセスでのみ使用する。サイト巡回や
外部データ照会は行わない。Excel以外の中間ファイルは作らない。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent
sys.path.insert(1, str(APP))
import extract
import international
import report
import standard
from source import digest
from id_bridge import normalize_isin
import input_book


def read(path):
    return path.read_text(encoding='utf-8-sig')


def issuer_from_book(key, request):
    _, rows = input_book.workbook(ROOT / 'input' / 'Companies.xlsx')
    if key not in rows:
        raise ValueError('企業一覧にないISINです')
    row = rows[key]
    # URLやその他企業の情報は使わない。対応する行の識別属性だけを補う。
    defaults = json.loads(read(ROOT / 'config' / 'examples.json'))['companies']
    codes = json.loads(read(ROOT / 'config' / 'jp_sites.json'))
    known = next((c for c in defaults + codes if c['isin'] == key), {})
    allowed = known.get('code', '')
    entered = row.get('Code', '').upper()
    if allowed and entered and entered != allowed:
        raise ValueError('企業一覧のISINと証券コードが一致しません')
    code = allowed or entered or key
    stated = request.get('code') or ''
    if stated and stated.upper() != code:
        raise ValueError('証券コードを確認して再実行してください')
    # SEC専用の処理は呼び出さない。銘柄と対応しない通貨や会計基準を推定しない。
    ident = known.get('issuer_id', '')
    if ident not in international.PROFILES:
        ident = ('JP' + code if key.startswith('JP') and len(code) == 4 else key)
    name = row.get('Name') or known.get('name') or request.get('company')
    if not name:
        raise ValueError('企業一覧に会社名を指定してください')
    return dict(name=name, code=code, isin=key, issuer_id=ident, aliases=known.get('aliases', []),
                accounting=known.get('accounting', ''), fiscal_end_month=known.get('fiscal_end_month'))


def current_hashes(key):
    # 呼出側が選んだ現行版をここでも照合し、改訂前の原本は混ぜない。
    state = ROOT / 'state' / 'research' / 'state.json'
    if not state.exists():
        return None
    entry = json.loads(read(state))['issuers'].get(key)
    if not entry:
        raise ValueError('対象の保存資料がありません')
    live = {info['sha256'] for info in entry['urls'].values()}
    past = {sha for info in entry['urls'].values() for sha in info.get('history', [])}
    return set(entry['documents']) - (past - live)


def load_pdf(key, item, dest, current):
    root = ROOT / 'output' / 'Research' / key
    pdf = Path(item['pdf']).resolve()
    if not pdf.is_file() or pdf.suffix.lower() != '.pdf' or pdf.parent != root / 'PDF':
        raise ValueError('原本は対象ISINのPDFフォルダ内に限ります')
    files = {k: root / k.upper() / (pdf.stem + '.' + k) for k in ('pdf', 'json', 'txt')}
    if not all(f.is_file() and f.resolve() == f for f in files.values()):
        raise ValueError('原本・JSON・TXTの組み合わせを確認してください')
    obj = json.loads(read(files['json']))
    meta = obj['document']
    raw = pdf.read_bytes()
    signature = digest(raw)
    if (obj['issuer']['isin'] != key or meta['sha256'] != signature
            or item['document']['sha256'] != signature):
        raise ValueError('ISINまたは原本のハッシュが一致しません')
    if current is not None and signature not in current:
        raise ValueError('改訂前または未登録の資料です')
    paths = {k: Path(os.path.relpath(v, dest)).as_posix() for k, v in files.items()}
    return raw, meta, paths


def analyze(raw, meta, paths, issuer):
    source = meta.get('url') or ''
    title = meta['title']
    period = meta.get('period') or ''
    qmatch = re.search(r'第([1-4])四半期|\bQ([1-4])\b', period, re.I)
    quarter = int(qmatch[1] or qmatch[2]) if qmatch else None
    fiscal = None
    category = meta.get('category') or 'IR資料'
    # Berkshireの専用照合には公式URLに含まれる対象期間を渡す。
    # 原本の表紙、署名日、会社名の整合性は抽出側で改めて確認する。
    if issuer['issuer_id'] == 'US_BRK':
        m = re.fullmatch(r'https://www\.berkshirehathaway\.com/qtrly/(1st|2nd|3rd)qtr(\d{2})\.pdf', source)
        y = re.fullmatch(r'https://www\.berkshirehathaway\.com/(?P<year>20\d{2})ar/(?P=year)10-k\.pdf', source)
        if m:
            fiscal, quarter, category = 2000 + int(m[2]), int(m[1][0]), 'Form 10-Q'
        elif y:
            fiscal, quarter, category = int(y[1]), 4, 'Form 10-K'
    details = dict(title=title, company=issuer['name'], category=category, source_url=source,
                   fiscal_period=period, quarter=quarter, fiscal_year=fiscal, label=category,
                   document_id=meta['sha256'][:20], listed_size='')
    data = extract.extract_document(raw, details, issuer, {})
    international.prepare_pages(data, raw, issuer)
    doc = data['document']
    doc.update(paths=paths, origin='local', issuer_id=issuer['issuer_id'])
    stated = meta.get('published_on')
    found = standard.publication(data) or international.publication(data, issuer)
    if stated and found and stated != found:
        raise ValueError('原本と公表日が一致しません　' + title)
    doc['published_on'] = found or stated or None
    if issuer['isin'].startswith('JP') and not issuer.get('fiscal_end_month'):
        head = standard._front(data)
        if head and re.fullmatch(r'[0-9A-Z]{4}', issuer['code']):
            # 短信サマリーと企業コード・連結期間・単位が合う場合だけ採用する。
            candidate = dict(issuer, fiscal_end_month=int(head[2][2]))
            if standard._terms(head, candidate):
                issuer.update(fiscal_end_month=candidate['fiscal_end_month'])
    return data


def convert(request):
    key = normalize_isin(request['isin'])
    issuer = issuer_from_book(key, request)
    dest = ROOT / 'output' / 'Finance' / key
    if dest.resolve() != dest or Path(request['output']).resolve() != dest:
        raise ValueError('保存先は対象ISINのFinanceフォルダに限ります')
    items = request['documents']
    if not items:
        raise ValueError('対象のPDFがありません')
    current = current_hashes(key)
    seen = set()
    expected = set()
    counts = dict(documents=0, pages=0, facts=0, primary=0)

    def documents():
        for item in items:
            raw, meta, paths = load_pdf(key, item, dest, current)
            if meta['sha256'] in seen:
                continue
            seen.add(meta['sha256'])
            print('再抽出　' + meta['title'], flush=True)
            doc = analyze(raw, meta, paths, issuer)
            expected.update(paths.values())
            counts['documents'] += 1
            counts['pages'] += len(doc['pages'])
            counts['facts'] += doc['quality']['fact_count']
            counts['primary'] += doc['quality']['primary_count']
            yield doc

    dest.mkdir(parents=True, exist_ok=True)
    target = dest / 'Financials.xlsx'
    tmp = dest / ('.' + uuid4().hex + '.tmp')
    try:
        report.write_workbook(tmp, issuer, documents())
        report.verify(tmp, expected, counts)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    print(f"{key}　{counts['documents']}資料　標準化 {counts['normalized']}行　{target}")
    if not counts['normalized']:
        print('標準化できる開示がありません。抽出明細の候補は原本と照合してください。')
    return counts


if __name__ == '__main__':
    try:
        convert(json.load(sys.stdin))
    except Exception as err:
        print('財務資料の処理を中止しました　' + str(err), file=sys.stderr)
        sys.exit(1)
