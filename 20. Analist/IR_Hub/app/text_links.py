"""確認済みの企業サイトで、経営者の説明や質疑のある決算資料を優先する。

HTMLの見出しとリンク名は文書の分類・順序に使う。掲載年やファイル名の数字を
決算期・公表日として確定しない。本文は呼出側がPDFから取り込む。
"""
from __future__ import annotations

import re
import unicodedata
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit

import global_links as sites
import source
from direct_links import origin

QA = '質疑応答'
TALK = '説明要旨・発言録'
BRIEF = '決算・経営説明会'
STRATEGY = '経営方針・事業戦略'
OUTLOOK = '業績見通し'
REPORT = '年次報告書'
RESULT = '決算資料'
SUMMARY = '決算短信'
_RANK = {QA:10, TALK:9, STRATEGY:8, OUTLOOK:8, BRIEF:7, REPORT:4, RESULT:3, SUMMARY:2}

# 日本語の濁点・韓国語の結合文字を保持しつつ、欧文ではアクセントの有無を吸収。
def _words(text):
    text = unicodedata.normalize('NFKC', text).casefold()
    return re.sub(r'[\W_]+', ' ', unicodedata.normalize(
        'NFC', re.sub('[\u0300-\u036f]', '', unicodedata.normalize('NFD', text)))).strip()


_EXCLUDE = re.compile(
    r'\b(?:logo|icon|gallery|photos?|brand|image|brochure|downloads? kit|press kit|'
    r'privacy|registration form|prospectus|careers?|proxy|agm|voting|remuneration|compensation|'
    r'bond|bonds|fixed income|terms|notice|shareholders? meeting|governance|questionnaire|'
    r'customer|faq|esg|sustainability|climate|durabilite|sustentabilidade|sostenibilidad|'
    r'nachhaltigkeit|calendar|invitation|sample|disclaimer|accessibility|instructions?)\b|'
    r'ロゴ|企業広告|採用情報|株主総会|配当金|招集通知|ガバナンス|サステナ|利用規約|'
    r'アンケート|よくある質問|股東會|股东大会|永續|可持续|주주총회|채용|지속가능')
_KINDS = [
    (QA, re.compile(
        r'質疑|一問一答|質問と回答|問答|问答|投資人提問|投资者提问|질의 *응답|'
        r'\b(?:q (?:and )?a|qanda|questions? (?:and |et |y |e )?(?:answers?|reponses?|respuestas?)|'
        r'fragen (?:und )?antworten|perguntas (?:e )?respostas|domande (?:e )?risposte)\b')),
    (TALK, re.compile(
        r'説明要旨|発言要旨|発言録|説明要約|書き起こし|書起し|議事録|スクリプト|講演録|社長メッセージ|'
        r'説明原稿|発表原稿|速記録|逐字稿|文字实录|文字紀錄|会议纪要|會議紀要|經營層討論|管理層討論|管理层讨论|'
        r'발표 *원고|녹취록|발표 *스크립트|경영진 *토의|'
        r'\b(?:transcripts?|transcription|transkript|transcripcion|transcricao|trascrizione|prepared remarks|'
        r'speaking notes|management (?:comments?|commentary|discussion|review|report)|management s discussion|'
        r'letter to (?:our )?shareholders|shareholder letter|ceo (?:message|speech|letter)|'
        r'earnings call (?:script|remarks)|(?:analyst|conference|results) call script|md a|'
        r'rapport de gestion|lagebericht|relatorio da administracao|informe de gestion)\b')),
    (OUTLOOK, re.compile(
        r'業績(?:予想|見通し)|業績予測|事業見通し|今後の見通し|业绩预告|業績展望|业绩展望|실적 *전망|'
        r'\b(?:guidance|business outlook|outlook|profit warning|ausblick|prognosebericht|perspectives financieres|'
        r'previsiones|perspectivas financeiras|projecoes financeiras)\b')),
    (STRATEGY, re.compile(
        r'事業戦略|経営戦略|成長戦略|経営方針|中期経営|中長期計画|事業説明会|事業方針|投資家説明会|'
        r'投資者日|投资者日|策略說明會|战略规划|기업 *설명회|경영 *전략|중장기 *전략|'
        r'\b(?:investors? day|capital markets? day|analyst day|strategy (?:day|update|presentation)|'
        r'strategic (?:update|plan)|business (?:strategy|plan)|medium term (?:management )?plan|'
        r'investorentag|strategieprasentation|strategie tag|journee investisseurs|plan strategique|'
        r'dia (?:del |do )?inversor|dia (?:del |do )?investidor|plan estrategico|piano strategico)\b')),
    (BRIEF, re.compile(
        r'説明会|説明資料|プレゼン|電話会議|決算報告会|決算補足|決算発表資料|'
        r'業績簡報|业绩简报|业绩说明会|業績說明會|簡報資料|法人說明會|法說會|業績發佈會|业绩发布会|'
        r'실적 *발표|경영 *실적|IR자료|ir *자료|컨퍼런스 *콜|'
        r'\b(?:presentations?|praesentation(?:en)?|prasentation(?:en)?|presentacion(?:es)?|apresenta(?:cao|coes)|'
        r'presentazione|slides?|slide deck|earnings (?:briefing|call)|conference call|results (?:call|briefing)|'
        r'analyst briefing|teleconference|telefonkonferenz|conference telephonique|teleconferencia|'
        r'geschaftszahlen prasentation|resultado trimestral)\b')),
    (REPORT, re.compile(r'統合報告書|統合レポート|有価証券報告書|アニュアルレポート|'
                        r'\b(?:universal registration document|urd|form 40 f|integrated report)\b')),
    (SUMMARY, re.compile(r'決算(?:短信|要旨)')),
    (RESULT, re.compile(r'決算資料|決算報告|財務 業績の概況|半期報告書|\b(?:results release|financial highlights)\b')),
]
_NAV = re.compile(
    r'ダウンロードセンター|決算|投資家情報|株主 投資家|ir(?:情報|資料)|資料室|説明会|プレゼン|経営方針|戦略説明|'
    r'業績|財務|電話会議|法說|法人說明|投资者活动|投资者关系|投資者關係|'
    r'\b(?:ir|investors?|results?|reports?|earnings|financials|investor relations|'
    r'investor calendar|events and presentations|investor events|financial information|financial reporting|'
    r'presentations?|transcripts?|berichte|prasentationen|resultats|resultados|presentaciones|apresentacoes)\b')
_EVENT = re.compile(r'質疑|説明会|説明資料|プレゼン|電話会議|見通し|戦略|中計|\b(?:presentations?|transcripts?|events?|investor day|outlook|strategy)\b')
_GENERIC = re.compile(r'^(?:view|open|download|read|view pdf|open pdf|download pdf|pdf|資料|ダウンロード|こちら|'
                      r'下載|下载|보기|telecharger|descargar|baixar)(?: \d+ ?[km]b)?$')
_YEAR = re.compile(r'(?<!\d)(20\d\d)(?!\d)')
_JP_YEAR = re.compile(r'(20\d\d)年(1[012]|0?[1-9])月期')
_QUARTER = re.compile(r'第?([1-4])四半期|\bq([1-4])\b|\b([1-4])q\b|第([1-4])季|([1-4])분기')
_CTRL = re.compile(r'[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')


def _kind(text):
    if _EXCLUDE.search(text):
        return ''
    for category, pattern in _KINDS:
        if pattern.search(text):
            return category
    if re.search(r'\bsemi *annual report|半年度报告|半年度報告',text):
        return RESULT
    if sites._ANNUAL.search(text):
        return REPORT
    if sites._STATEMENTS.search(text) or sites._RESULTS.search(text):
        return RESULT
    return ''


def _page_rank(label, path):
    if re.search(r'\.[a-z0-9]{1,9}$', path, re.I) and not re.search(r'\.(?:s?html?|aspx?|php)$', path, re.I):
        return 0
    slug = re.sub(r'/(?:index\.[a-z]+)?$', '', path, flags=re.I).rsplit('/', 1)[-1]
    terms = _words(label + ' ' + re.sub(r'\.[a-z]+$', '', slug))
    if _EXCLUDE.search(terms) or re.search(r'\b(?:pdf|webcast|login|contact|subscribe)\b|お問い合わせ|個人投資家', terms):
        return 0
    if re.search(r'\b(?:tax|policy|media centre|newsletter|jobs|awards|sponsorship)\b', terms):
        return 0
    if _EVENT.search(terms):
        # IR専用のイベントや説明資料だけを優先。一般のイベント・ニュース欄はたどらない。
        if re.search(r'\b(?:strategy|events?)\b',terms) and not re.search(
                r'\b(?:investors?|financial|results?|earnings|presentations?|capital markets?|strategy day|strategy update|ir)\b',
                _words(path+' '+terms)):
            return 0
        return 6
    if 'ダウンロードセンター' in terms or '決算' in terms or re.search(r'\b(?:earnings|results?|resultados|resultats)\b', terms):
        return 5
    if _NAV.search(terms) or _kind(terms):
        return 3
    return sites._page_score(label, path)


def _period(label, month):
    text = _words(label)
    tandem = re.sub(r'\s+', '', text)
    qs = {int(next(g for g in m if g)) for m in _QUARTER.findall(text)}
    q = next(iter(qs)) if len(qs) == 1 else None
    matches = {(int(y),int(m)) for y,m in _JP_YEAR.findall(tandem)}
    if matches:
        if len(matches)==1:
            y,m = next(iter(matches))
            if not month or month==m:
                return y-int(m!=12), f'{y}年{m}月期', q
        return None, '要確認', None
    fy,period = sites._period(label, month)
    if fy is not None:
        return fy,period,q
    # FYの数値は開始年と終了年のどちらもありうる。明示された表記だけ保持。
    labels = set(re.findall(r'\bfy *(20\d\d)\b',text))
    if len(labels)==1:
        y = next(iter(labels))
        return int(y) if month==12 else None, 'FY'+y, q
    return None,'要確認',q


def _context(a, titles):
    row = a.xpath('ancestor::tr[1]/*[self::td or self::th][1][not(.//a)]')
    headings = [sites._label(row[0])] if row and sites._label(row[0])!='資料' else []
    tab = a.xpath('ancestor::table[1]')
    if tab:
        title = titles.get(tab[0].get('aria-labelledby'))
        if title:
            headings.append(title)
        # 単純な単段見出しだけを使用。結合セルのある表では列番号の対応を推測しない。
        cells = a.xpath('ancestor::tr[1]/*[self::th or self::td]')
        headers = tab[0].xpath('(./thead/tr|./tbody/tr|./tr)[1]/*[self::th or self::td]')
        if cells and len(cells)==len(headers) and not any(
                c.get('colspan') or c.get('rowspan') for c in cells+headers):
            cols = [i for i,c in enumerate(cells) if a in c.iterdescendants('a')]
            if len(cols)==1:
                column=sites._label(headers[cols[0]])
                if _QUARTER.search(_words(column)) or _kind(_words(column)):
                    headings.append(column)
                    row_caption=sites._label(headers[0])
                    if _YEAR.search(row_caption) and len(row_caption)<50:
                        headings.append(row_caption)
    if not headings:
        parent = a.xpath('ancestor::*[self::li or self::p or self::dd or self::td or self::div][1][count(.//a)=1]')
        if parent:
            caption = sites._label(parent[0])
            if len(caption) < 240:
                headings.append(caption)
    return ' '.join(headings)[:300]


def _item(issuer, a, url, label, titles, heads):
    filename = unquote(urlsplit(url).path.rsplit('/',1)[-1])[:180]
    bare = _words(label)
    if not bare or _GENERIC.fullmatch(bare) or bare.startswith('view pdf opens'):
        label = a.get('aria-label') or a.get('title') or a.xpath('string(.//img/@alt)') or ''
        if _GENERIC.fullmatch(_words(label)):
            label = ''
    label = re.sub(r'\s*\(PDF opens in new window\)', '', ' '.join(label.split())[:240],flags=re.I)
    text = _words(label+' '+filename)
    if _EXCLUDE.search(text):
        return None
    if re.search(r'\bannual report',_words(filename)) and _kind(bare) in (TALK,QA) and '#' in a.get('href'):
        label=filename
        text=_words(filename)
    context = _context(a, titles)
    combined = _words(context+' '+text)
    if _EXCLUDE.search(combined):
        return None
    kind = _kind(text)
    if not kind and re.search(r'\bqa\b',text) and (_YEAR.search(text) or _EVENT.search(combined)):
        kind=QA
    if not kind:
        kind = _kind(combined)
        if not kind and (not label or bare in ('資料','pdf')) and heads:
            # 例 「決算説明会」直下に資料・PDFのみのリンク。汎用の年次報告書ページ全体には適用しない。
            last = list(heads.values())[-1]
            if _EVENT.search(_words(last)):
                kind = _kind(_words(last))
                context = last
    if not kind:
        return None
    if not _kind(_words(label)) and _kind(_words(context)):
        label = context
    if not label:
        label = filename
    # 決算期は見出し、表のタイトル、リンク本文に明記されたものだけ採用。
    selected = [h for h in heads.values() if _JP_YEAR.search(source.normal(h)) or _QUARTER.search(_words(h))]
    detail = context+' '+label
    scope = detail if _JP_YEAR.search(source.normal(detail)) else ' '.join(selected+[detail])
    fy, period, q = _period(scope, issuer.get('fiscal_end_month'))
    if context not in ('','資料',label) and context not in label and label not in context and len(context)<180:
        label = context+' / '+label
    if period=='要確認' and not _YEAR.search(label) and _YEAR.search(filename):
        label += ' / '+filename
    label = _CTRL.sub('',label)[:300].strip() or '資料'
    heading = [p for p in (period if period!='要確認' else '',f'第{q}四半期' if q else '') if p and p not in label]
    title = ' / '.join(heading+[label])
    return dict(document_id=source.digest(url.encode())[:20], fiscal_year=fy, fiscal_period=period,
                quarter=q, category=kind, company=issuer['name'], label=label, title=title,
                source_url=url, listed_size='')


def _matrix(raw):
    # 第一ライフの結合セル、複数事業会社、同四半期の電話会議・説明会を区別する。
    for d in source.parse_listing(raw):
        if d['category'] in ('決算電話会議','決算・経営説明会'):
            d['category'] = _kind(_words(d['label'])) or BRIEF
        elif d['category'].startswith('統合報告書') or d['category']=='有価証券報告書等':
            d['category']=REPORT
        elif d['category'] not in (RESULT,SUMMARY) or d['company'] not in ('グループ','第一ライフグループ','第一生命ホールディングス'):
            continue
        yield d


def _priority(d):
    # 掲載年度は順位のみに使う。金額の時点評価には使用しない。
    y = d['fiscal_year'] or max((int(s) for s in _YEAR.findall(d['title'])), default=0)
    q = d['quarter'] or 0
    if not q:
        hint = re.search(r'(?:20\d\d)?(?:q([1-4])|([1-4])q)(?!\d)',d['title'],re.I)
        if hint:q=int(hint[1] or hint[2])
    rank = _RANK[d['category']]
    return (int(rank>=7), y, q, rank)


def discover(issuer, raw, web, *, backfill=None):
    """公開済みの同一ホストに限定。初期HTML込み6ページ・3階層、既定12件、過去分40件。"""
    if issuer['source'].get('type')=='daiichi' and not issuer['source'].get('url'):
        issuer=dict(issuer,source=dict(issuer['source'],url=source.SOURCE))
    start, hosts = origin(issuer)
    host = hosts[0]
    if sites._BLOCK.search(host):
        raise ValueError('公式の公開サイトを指定してください')
    if isinstance(web,source.Web):
        web.check_robots=True
    redirected = getattr(web,'text_start_url',None)
    start=sites._link(redirected if isinstance(redirected,str) and redirected else start,start,host)
    pending={start:(0,0)}
    hits={};seen=set();native=set()
    limit=40 if backfill else 12

    def collect(item, matrix=False):
        if backfill and str(backfill) not in ('all',str(item['fiscal_year'])):
            return
        dest=item['source_url']
        if matrix:
            native.add(dest)
        elif dest in native or (dest in hits and _priority(hits[dest])>=_priority(item)):
            return
        hits[dest]=item

    for _ in range(6):
        if not pending:break
        url=max(pending,key=pending.get)
        rank,depth=pending.pop(url)
        if depth:
            if web is None or (hits and rank<5 and any(_RANK[x['category']]>=7 for x in hits.values())):
                break
            try:
                raw,headers=web.get(url)
            except HTTPError as exc:
                if exc.code in (404,410):continue
                raise
            url=sites._link(headers.get('final_url') or url,url,host)
            pending.pop(url,None)
        seen.add(url)
        if url.rstrip('/')==source.SOURCE.rstrip('/'):
            for d in _matrix(raw):
                sites._link(d['source_url'],url,host)
                collect(d,True)
            break
        page=sites._parse(raw,issuer['source'].get('encoding'))
        base=sites._link(page.xpath('string(//base[@href][1]/@href)') or url,url,host)
        refs=set(page.xpath('//table/@aria-labelledby'))
        titles={n.get('id'):sites._label(n) for n in page.xpath('//*[@id]') if n.get('id') in refs}
        heads={}
        for a in page.xpath('//*[self::a[@href] or self::h2 or self::h3 or self::h4][not(ancestor::template or ancestor::noscript)]'):
            if a.tag!='a':
                depth_no=int(a.tag[1])
                heads={i:t for i,t in heads.items() if i<depth_no}
                heads[depth_no]=sites._label(a)
                continue
            try:
                dest=sites._link(a.get('href').strip(),base,host)
            except ValueError:
                continue
            if dest in seen:continue
            path=unquote(urlsplit(dest).path)
            label=source.visible_label(a)
            if label=='資料':
                # アコーディオン全体の aria-hidden で省かれた日本語リンク名を復元。
                caption=re.split(r'\s*(?:\[\s*PDF\b|PDFファイルが|新規ウィンドウ)',sites._label(a),flags=re.I)[0]
                label=a.get('aria-label') or a.get('title') or a.xpath('string(.//img/@alt)') or caption or label
            if path.lower().endswith('.pdf'):
                if '#' in a.get('href') and dest in hits:
                    continue
                d=_item(issuer,a,dest,label,titles,heads)
                if d:collect(d)
            elif depth<3 and a.get('download') is None and a.get('type')!='application/pdf':
                if not backfill and re.search(r'/archives?(?:/|$)|アーカイブ|過去分|過去の',path+' '+label,re.I):
                    continue
                score=9 if dest.rstrip('/')==source.SOURCE.rstrip('/') else _page_rank(label,path)
                if score>pending.get(dest,(0,))[0]:pending[dest]=(score,depth+1)
        # 既に複数の主資料を取得できる一覧からは、別のニュース欄に不要なリクエストを送らない。
        # 第一ライフの年度別一覧だけは、正式な年度・四半期を優先して読みにいく。
        best=max((v[0] for v in pending.values()),default=0)
        if not backfill and best<9 and sum(_RANK[r['category']]>=7 for r in hits.values())>=2:
            break
        if len(hits)>=limit and best<6:
            break
    if not hits:
        raise ValueError('同じ公式ホストの決算説明資料・質疑応答等のPDFを確認できません。公式IRの資料一覧URLと公開形式を確認してください')
    return sorted(hits.values(),key=_priority,reverse=True)[:limit]
