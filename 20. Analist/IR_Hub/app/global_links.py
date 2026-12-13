"""利用者が確認済みの各国のIRサイトから、静的な財務資料リンクだけを選ぶ。

起点を含め最大6ページ。通信と robots.txt の確認は共通の Web に委ねる。
資料の中身や公開日、発行国、会計基準をリンクから推定しない。
"""
from __future__ import annotations

import calendar
import re
import unicodedata
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit

from lxml import html

from source import checked_url, digest


def _terms(text):
    # 例：Geschäftsbericht → geschaftsbericht。ハングルは再合成する。
    decomposed = unicodedata.normalize('NFKD', text.casefold())
    plain = ''.join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r'[\W_]+', ' ', unicodedata.normalize('NFC', plain)).strip()


_ANNUAL = re.compile(
    r'annual *(?:financial |integrated )?(?:reports?|accounts?)|form *(?:10 *k|20 *f)\b|'
    r'geschaftsberichte?|jahres(?:finanz)?berichte?|jahresabschlus|'
    r'rapports? (?:financiers? )?annuel|document d enregistrement universel|'
    r'(?:informe|reporte|memoria|relatorio|relazione) (?:financier[oa] |financeir[oa] |integrado )?anual|'
    r'cuentas anuales|jaarverslag|relazione finanziaria annuale|'
    r'年度報告|年度报告|年報|年报|사업 *보고서|연차 *보고서|연간 *보고서')
_STATEMENTS = re.compile(
    r'financial *(?:statements?|reports?|accounts?)|interim reports?|half year(?:ly)? reports?|'
    r'quarterly reports?|reports? to shareholders|form *10 *q\b|'
    r'konzernabschluss|quartalsbericht|halbjahres(?:finanz)?bericht|finanzbericht|'
    r'etats financiers|comptes (?:annuels|consolides)|rapport financier|'
    r'estados (?:financieros|contables)|demonstracoes (?:financeiras|contabeis)|bilancio consolidato|'
    r'財務報(?:告|表)|财务报(?:告|表)|季度報告|季度报告|中期報告|中期报告|半年度报告|'
    r'재무 *제표|분기 *보고서|반기 *보고서')
_RESULTS = re.compile(
    r'(?:financial|annual|year|quarter(?:ly)?|interim|earnings|fy *20\d\d) *results?|'
    r'earnings *(?:release|reports?)|(?:q[1-4]|[1-4]q) *(?:20\d\d *)?(?:results?|earnings)|'
    r'(?:resultats|resultados) (?:financeiros|financieros|financiers|trimestriels|trimestrais|'
    r'trimestrales|annuels|anuais|anuales)|geschaftsergebnisse|quartalsergebnisse|'
    r'業績公告|业绩公告|業績報告|业绩报告|財報|财报|실적 *발표|경영 *실적')
_IR = re.compile(
    r'^(?:ir|ri|investors?|investor ?relations?|relations investisseurs|investidores|'
    r'inversionistas|inversores|aktionare|investoren|investor center|investor centre)$|'
    r'relaciones con (?:los )?(?:accionistas|inversores|inversionistas)|relacoes com investidores|'
    r'relations (?:avec les )?investisseurs|投資[者人]|投资[者人]|투자 *정보|투자자|ir 자료')
_INDEX = re.compile(
    r'financial *(?:information|reporting|publications?|disclosures?|documents?)|'
    r'^(?:results?|reports?|earnings|financials|results (?:centre|center)|reports and presentations|'
    r'results and reports|resultados|resultats|publications|financial releases|finanzpublikationen)$|'
    r'central de resultados|informac(?:ao|oes|ion) financ|informations? financieres?|'
    r'財務資訊|财务信息|財務資料|財務信息|財務業績|財務報告|재무 *정보|실적 *자료')
_SKIP = re.compile(
    r'\b(?:logo|icon|esg|csr|climate|sustainability|environmental|sostenibilidad|'
    r'sustentabilidade|durabilite|nachhaltigkeit|proxy|agm|governance|remuneration|calendar|'
    r'webcast|transcript|podcast|speech|photos?|contacts?|careers?|privacy|'
    r'cookies?|login|logout|subscribe|signup|sign in|terms|disclaimer|consent|'
    r'notice|supplement|flyer|brochure|bonds?|prospectus|dividends?|meeting|voting|'
    r'compensation|polic(?:y|ies)|donate|press kit|registration form|questionnaire)\b|'
    r'永續|可持續|可持续|環境|治理|股東會|股东大会|지속가능|주주총회|채용')
_HOST = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}')
_BLOCK = re.compile(r'(?:^|\.)(?:jpx\.co\.jp|jpx\.jp|tse\.or\.jp|tdnet\.info|tdnet\.co\.jp|'
                    r'localhost|local|internal|invalid|lan|home|arpa|onion)$')
_PUBLIC_QUERY = re.compile(r'(?:sc_lang|lang|language|year|fy|page|v|rev|ver|download|id|version)=[A-Za-z0-9_.-]{1,64}', re.I)


def _link(href, base, host):
    if not href or href.startswith(('#', '///')) or len(href) > 2048:
        raise ValueError('不正なリンク')
    dest = checked_url(href, base=base, allowed_hosts=(host,))
    parts = urlsplit(dest)
    if (parts.netloc != host or (parts.query and
            not all(_PUBLIC_QUERY.fullmatch(arg) for arg in parts.query.split('&')))
            or re.search(r'[\\\x00-\x1f\x7f;]', unquote(parts.path))):
        raise ValueError('公開リンクに限定しています')
    return dest


def _document_score(text):
    if _SKIP.search(text):
        return 0
    if _ANNUAL.search(text):
        return 3
    if _STATEMENTS.search(text):
        return 2
    return 1 if _RESULTS.search(text) else 0


def _page_score(label, path):
    if re.search(r'\.[a-z0-9]{1,8}$', path, re.I) and not re.search(r'\.(?:s?html?|aspx?|php)$', path, re.I):
        return 0
    # /investors/contact/ を /investors/ の一部一致で巡回しない。
    slug = re.sub(r'/(?:index\.[a-z]+)?$', '', path, flags=re.I).rsplit('/', 1)[-1]
    slug = re.sub(r'\.[a-z]+$', '', slug, flags=re.I)
    names = (_terms(label), _terms(slug))
    if _SKIP.search(_terms(path + ' ' + label)) or re.search(r'\bpdf\b', names[0]):
        return 0
    score = max(map(_document_score, names))
    if score:
        return score + 2
    if any(_INDEX.search(text) for text in names):
        return 2
    return 1 if any(_IR.search(text) for text in names) else 0


def _label(node):
    return ' '.join(node.text_content().split())[:280]


def _title(anchor, label, filename):
    # リンク名が「PDF」だけなら、同じ行の見出し又は単独リンクの親を確認。
    if _SKIP.search(_terms(label + ' ' + filename)):
        return '', 0
    if not _document_score(_terms(label + ' ' + filename)):
        header = anchor.xpath('ancestor::tr[1]/*[self::th or self::td][1][not(.//a)]')
        if not header:
            header = anchor.xpath('ancestor::*[self::li or self::p or self::dd or self::td or self::div][1][count(.//a)=1]')
        if header:
            caption = _label(header[0])
            if len(caption) < 240 and _document_score(_terms(caption)):
                label = caption
    score = _document_score(_terms(label + ' ' + filename))
    if not score:
        return '', 0
    if not _document_score(_terms(label)):
        label = filename
    elif not re.search(r'20\d\d', label) and re.search(r'20\d\d', filename):
        label += ' / ' + filename
    return re.sub(r'[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', '', label)[:320], score


_MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if i}
_END = re.compile(r'\byear ended (?:([0-9]{1,2}) ([a-z]+)|([a-z]+) ([0-9]{1,2})) (20\d\d)\b')


def _period(label, month):
    # FY2025など曖昧な年表示、ファイル名、公開日が決算期に混入するのを避ける。
    text = _terms(label)
    if re.search(r'half *year|interim|six months|quarter ended|quarterly', text):
        return None, '要確認'
    endings = _END.findall(text)
    if len(endings) == 1 and month in range(1, 13):
        d1, m1, m2, d2, year = endings[0]
        year = int(year)
        if _MONTHS.get(m1 or m2) == month and int(d1 or d2) == calendar.monthrange(year, month)[1]:
            return year - int(month != 12), f'{year}年{month}月期'
    return None, '要確認'


def _parse(raw, encoding):
    if not raw or raw.lstrip().startswith(b'%PDF-'):
        raise ValueError('公開された静的HTMLページを指定してください')
    try:
        decoded = raw.decode(encoding or 'utf-8-sig')
    except UnicodeDecodeError:
        decoded = raw  # HTML内に指定の文字コードを lxml で判定。
    return html.fromstring(decoded, parser=html.HTMLParser(no_network=True))


def discover(issuer, raw, web, *, backfill=None):
    """標準の収集項目を返す。既定6件、明示的な過去分取込は最大40件。"""
    src = issuer['source']
    start = src['url']
    host = urlsplit(start).hostname or ''
    if not _HOST.fullmatch(host) or _BLOCK.search(host) or src.get('allowed_hosts') != [host]:
        raise ValueError('海外の公式サイトは承認済みHTTPSホストを1件だけ指定してください')
    start = _link(start, start, host)
    limit = 40 if backfill else 6
    pending = {start: (0, 0)}
    seen, hits = set(), {}
    for _ in range(6):
        if not pending:
            break
        url = max(pending, key=lambda dest: pending[dest][0])
        rank, depth = pending.pop(url)
        if hits and (rank < 3 or len(hits) >= limit):
            break
        seen.add(url)
        if depth:
            if web is None:
                break
            try:
                raw, headers = web.get(url)
            except HTTPError as exc:
                if exc.code in (404, 410):
                    continue
                raise
            url = _link(headers.get('final_url') or url, url, host)
            seen.add(url)
            pending.pop(url, None)
        doc = _parse(raw, src.get('encoding'))
        base = _link(doc.xpath('string(//base[@href][1]/@href)') or url, url, host)
        for anchor in doc.xpath('//a[@href][not(ancestor::template or ancestor::noscript)]'):
            try:
                dest = _link(anchor.get('href').strip(), base, host)
            except ValueError:
                continue
            if dest in seen:
                continue
            path = unquote(urlsplit(dest).path)
            label = _label(anchor)
            if not label or _terms(label) in ('pdf', 'download', 'view', 'view pdf', 'download pdf'):
                label = (anchor.get('aria-label') or anchor.get('title')
                         or anchor.xpath('string(.//img/@alt)') or label)[:280]
            if not path.lower().endswith('.pdf'):
                if depth >= 3 or anchor.get('download') is not None or anchor.get('type') == 'application/pdf':
                    continue
                score = _page_score(label, path)
                if score > pending.get(dest, (0,))[0]:
                    pending[dest] = (score, depth + 1)
                continue
            title, score = _title(anchor, label, path.rsplit('/', 1)[-1])
            if not score:
                continue
            # 掲載年の値は優先順位にのみ使用し、財務データの年度にはしない。
            year = max((int(v) for v in re.findall(r'(?<!\d)(20\d\d)(?!\d)', title)), default=0)
            q = re.search(r'(?i)q([1-4])(?![0-9])', title)
            priority = (year, score, int(q[1]) if q else 0)
            if dest in hits and priority <= hits[dest][0]:
                continue
            fy, period = _period(label, issuer.get('fiscal_end_month'))
            if backfill and str(backfill) not in ('all', str(fy)):
                continue
            item = dict(document_id=digest(dest.encode())[:20], fiscal_year=fy,
                        fiscal_period=period, quarter=None, category=src.get('category') or '決算資料',
                        company=issuer['name'], label=title, title=title, source_url=dest, listed_size='')
            hits[dest] = (priority, item)
    if not hits:
        raise ValueError('同一ホストで対象の決算PDFを確認できません。公式の資料一覧URL、年度、外部配信先を確認してください')
    return [item for _, item in sorted(hits.values(), key=lambda pair: pair[0], reverse=True)[:limit]]
