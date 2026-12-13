"""任意のISINでWikidataの公開項目を照会し、要確認の企業サイト候補を返す。

lookup() を明示的に呼ぶと正規化した1件の ISIN を query.wikidata.org に
送る。発行国や上場市場の推定、企業サイトへのアクセス、登録は行わない。
Wikidataの項目は利用者が編集でき、旧社名・子会社等の誤りもありうる。
項目の構造化データは CC0。https://www.wikidata.org/wiki/Wikidata:Licensing
"""
from __future__ import annotations

from http.client import HTTPException
import json
import re
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

from id_bridge import normalize_isin

_ENDPOINT = 'https://query.wikidata.org/sparql'
_MAX_ROWS = 501
_MAX_BYTES = 1_000_000
_ENTITY = 'http://www.wikidata.org/entity/'
_PREFERRED = 'http://wikiba.se/ontology#PreferredRank'
_NORMAL = 'http://wikiba.se/ontology#NormalRank'
# P946=ISIN、P856=公式サイト、P407=言語。対象ISINに紐づく全項目を
# 検出できるよう、サイトや銘柄コードが欠ける項目も残す。
# Q217475 はWikidata内の東京市場の識別子。上場関係の修飾子 P249 のみ利用。
_QUERY = """
SELECT DISTINCT ?isin ?entity ?jp ?en ?site ?lang ?ticker ?rank WHERE {
  VALUES ?isin { "%s" }
  ?entity p:P946 ?statement .
  ?statement ps:P946 ?isin .
  FILTER NOT EXISTS { ?statement wikibase:rank wikibase:DeprecatedRank }
  FILTER NOT EXISTS { ?statement pq:P582 ?isinTo }
  OPTIONAL { ?entity rdfs:label ?jp FILTER(LANG(?jp)="ja") }
  OPTIONAL { ?entity rdfs:label ?en FILTER(LANG(?en)="en") }
  OPTIONAL {
    ?entity p:P856 ?official .
    ?official ps:P856 ?site ; wikibase:rank ?rank .
    FILTER NOT EXISTS { ?official wikibase:rank wikibase:DeprecatedRank }
    FILTER NOT EXISTS { ?official pq:P582 ?siteTo }
    OPTIONAL { ?official pq:P407 ?lang }
  }
  OPTIONAL {
    ?entity p:P414 ?listing .
    ?listing ps:P414 wd:Q217475 ; pq:P249 ?ticker .
    FILTER NOT EXISTS { ?listing wikibase:rank wikibase:DeprecatedRank }
    FILTER NOT EXISTS { ?listing pq:P582 ?listingTo }
  }
} LIMIT %d"""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(isin, timeout):
    query = _QUERY % (isin, _MAX_ROWS)
    url = _ENDPOINT + '?' + urlencode({'format': 'json', 'query': query})
    req = Request(url, headers={
        'User-Agent': 'IRHub/7.0 (public equity issuer metadata research)',
        'Accept': 'application/sparql-results+json',
    })
    try:
        with build_opener(_NoRedirect()).open(req, timeout=timeout) as response:
            if response.status != 200 or response.url != url:
                raise ValueError('Wikidataから正常な応答がありません')
            raw = response.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise ValueError('Wikidataの応答が大きすぎるため照合を中止しました')
        return json.loads(raw)['results']['bindings']
    except HTTPError as exc:
        exc.close()
        if exc.code == 429:
            raise ValueError('Wikidataの利用上限です。時間をおいて再試行してください') from None
        raise ValueError(f'Wikidataの照会に失敗しました（HTTP {exc.code}）') from None
    except (OSError, HTTPException, UnicodeError, json.JSONDecodeError, KeyError, TypeError):
        raise ValueError('Wikidataから識別情報を取得できませんでした') from None


_LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
_BLOCKED = re.compile(
    r'(?:^|\.)(?:jpx\.co\.jp|jpx\.jp|jpxresearch\.co\.jp|jpx-jquants\.com|'
    r'tdnet\.info|tdnet\.co\.jp|tse\.or\.jp|example\.(?:com|net|org)|'
    r'internal|localhost|invalid|test|example|local|lan|home|onion|arpa)$'
)


def _site(value):
    """HTTPSかつ通常のホスト名とパスのみ。候補のDNS照会やURLの推測はしない。"""
    if not value.startswith('https://') or len(value) > 1024:
        return ''
    if re.search(r'[\s\\\x00-\x1f\x7f?#]', value):
        return ''
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ''
    except ValueError:
        return ''
    if (parsed.netloc.lower() != host or len(host) > 253
            or not re.fullmatch(rf'(?:{_LABEL}\.)+[a-z]{{2,63}}', host)
            or _BLOCKED.search(host)):
        return ''
    if not re.fullmatch(r'[A-Za-z0-9._~/+-]*', parsed.path) or '..' in parsed.path:
        return ''
    if re.search(r'\.(?:pdf|exe|zip|csv|xlsx?|docx?|js|msi)$', parsed.path, re.I):
        return ''
    return 'https://' + host + (parsed.path or '/')


def _choose(sites, code):
    # 優先ランクに安全なURLがなくても、低いランクの地域サイト等へ切り替えない。
    top = max((rank for rank, _, _ in sites), default=0)
    entries = [(_site(url), language) for rank, url, language in sites if rank == top]
    urls = {url for url, _ in entries}
    if not urls or '' in urls:
        raise ValueError('Wikidataで有効なHTTPSの企業サイト候補を確認できません')
    if len(urls) == 1:
        return urls.pop()
    # ISINの冒頭2文字は使わない。東京上場銘柄の日本語URL、または同じ
    # ホストの英語URLに限り、言語指定による絞り込みを行う。
    if code:
        japanese = {url for url, lang in entries if lang == _ENTITY + 'Q5287'}
        if len(japanese) == 1:
            return japanese.pop()
    if len({urlsplit(url).hostname for url in urls}) == 1:
        english = {url for url, lang in entries if lang == _ENTITY + 'Q1860'}
        if len(english) == 1:
            return english.pop()
    raise ValueError('Wikidataの企業サイト候補が複数あります。公式URLを確認してください')


def _select(isin, rows):
    if not isinstance(rows, list) or len(rows) >= _MAX_ROWS:
        raise ValueError('Wikidataの照合結果が不完全です')
    if not rows:
        raise ValueError('Wikidataに完全一致するISINがありません')
    qids, codes, sites = set(), set(), set()
    labels = {'jp': set(), 'en': set()}
    for row in rows:
        if not isinstance(row, dict) or any(
                not isinstance(cell, dict) or not isinstance(cell.get('value'), str)
                for cell in row.values()):
            raise ValueError('Wikidataの応答形式が不正です')
        data = {key: cell['value'] for key, cell in row.items()}
        entity = data.get('entity', '').removeprefix(_ENTITY)
        if (data.get('isin') != isin or data.get('entity') != _ENTITY + entity
                or not re.fullmatch(r'Q[1-9][0-9]*', entity)):
            raise ValueError('WikidataでISINと項目を照合できません')
        qids.add(entity)
        for key in labels:
            name = data.get(key, '').strip()
            if name and len(name) <= 180 and not re.search(
                    r'^[=+@-]|[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', name):
                labels[key].add(name)
        if 'ticker' in data:
            codes.add(data['ticker'].strip().upper().removesuffix('.T'))
        if 'site' in data:
            rank = data.get('rank')
            if rank not in (_NORMAL, _PREFERRED):
                raise ValueError('Wikidataのサイト情報のランクを確認できません')
            sites.add((rank == _PREFERRED, data['site'], data.get('lang', '')))
    if len(qids) != 1 or any(len(names) > 1 for names in labels.values()):
        raise ValueError('WikidataでISINに対応する企業を一意に確認できません')
    jp, en = (next(iter(labels[key]), '') for key in ('jp', 'en'))
    if not (jp or en):
        raise ValueError('Wikidataで企業名を確認できません')
    code = codes.pop() if len(codes) == 1 else ''
    if not re.fullmatch('[0-9][0-9A-Z][0-9][0-9A-Z]', code):
        code = ''
    qid = qids.pop()
    return {'isin': isin, 'name': jp or en, 'name_ja': jp, 'name_en': en,
            'website': _choose(sites, code), 'code': code, 'qid': qid,
            'evidence_url': 'https://www.wikidata.org/wiki/' + qid,
            'source': 'Wikidata', 'candidate_only': True}


def lookup(isin: str, *, timeout: float = 30) -> dict:
    """照合した企業サイト候補を返す。銘柄コードは東京上場コードが一意の場合のみ。"""
    key = normalize_isin(isin)
    return _select(key, _request(key, timeout))
