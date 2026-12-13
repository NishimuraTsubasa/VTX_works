"""決算資料の原文を保持し、調査の入口になる短い抜粋を付ける。

辞書は検索用。発言内容を推論・翻訳せず、抜粋は各ページの text の部分文字列に限る。
Q&Aは質問と回答を区別し、同じ資料内の対応を qa で示す。OCRの文字も補正しない。
"""
from collections import Counter
import re
import unicodedata

VERSION = '1.1'
_CJK = r'\u3040-\u30ff\u3400-\u9fff'
_JOIN = re.compile(rf'(?<=[{_CJK}])[ \t\n\r　]+(?=[{_CJK}、。])')
_WRAP = re.compile(rf'(?<=[{_CJK}、。])\s*\n\s*|\s*\n\s*(?=[{_CJK}])')
_WORD = re.compile(r'[^\W\d_]', re.UNICODE)
_SPACE = re.compile(r'\s+')
_EOL = re.compile(r'[。？！?!；;.]([”’"）)」】])?$')
_BULLET = re.compile(r'^(?:[•●▪◼◾▶►‣✓◆☑✔■○◯◇➤●・]|[-–—]\s)')
_LEADING = re.compile(r'^[\s•●▪◼◾▶►‣✓◆☑✔■○◯◇➤●・]+')

def display_text(text):
    """画面表示用。元ページと抜粋では改行を含む原文を保持する。"""
    return _SPACE.sub(' ', _WRAP.sub('',_JOIN.sub('',text))).strip()

def normalize(text):
    """改行をまたいだ語句、全角・半角、英字の大小を吸収する検索用の表記。"""
    return display_text(unicodedata.normalize('NFKC',text)).casefold()

TERMS = {
    '見通し・計画': (
        r'見通し?|据え置|維持.{0,6}方針|見込|見込み|予想|予測|ガイダンス|上方修正|下方修正|通期計画|目標|計画|目指|めざす|予定し|方針|今後|想定|見据え|見方|中計|景気後退|先行き|前提とし|中長期|引き続き|見込ん'
        r'|展望|预计|預計|预期|預期|指引|调高|上調|下調|전망|예상|계획|목표'
        r'|\b(?:outlook|guidance|expects?|expected|anticipat\w*|targets?|targeting|forecasts?|forecasting|projected|plans? to|aims? to|on track|prospects?|next (?:year|quarter)|looking ahead|aussicht\w*|ausblick|prognos\w*|erwart\w*|prévoi\w*|perspectivas?|prévisions?|perspectives?|objectifs?|previs\w+|estimamos)\b'),
    '業績の増減要因': (
        r'要因|前期末比|前年同期比|主因|ため、|によって|背景に|による|により|に伴|を受け|けん引|牽引|寄与|足を引っ張|影響|上振れ|下振れ|増益|減益|増収|減収|好調|堅調|低迷|不振|一過性|一時的|押し上げ|押し下げ|反動|進捗|上回|下回|利益成長|収益力|回復'
        r'|主要由于|主要由於|得益于|受益于|因為|增长|增長|影響|영향|주요 원인|기인'
        r'|\b(?:driven|drove|due to|because|explained by|on account of|as a result|reason for|resulted (?:from|in)|reflect(?:s|ing|ed)?|attributable|impact(?:ed)?|primarily|offset|contribut\w*|benefit(?:ed|ting)? from|headwinds?|tailwinds?|one[- ]off|lower than|higher than|a resulta\w*|debido a|impulsad\w+|devido|graças|grâce|effet|bedingt|bedingt durch|zurückzuführen|getrieben)\b'),
    '需要・販売': (
        r'需要|受注|売れ行き|顧客|出荷|販売|在庫|契約数|新契約|数量|稼働率|客数|解約|消費者|引き合い|品薄|供給|市況|納期'
        r'|需求|订单|訂單|銷售|销售|库存|재고|수요|판매|수주'
        r'|\b(?:demand|order(?:s| intake| book)?|shipped|shipments?|volumes?|backlog|utili[sz]ation|sell-through|customer\w*|inventor(?:y|ies)|suppl(?:y|ies)|subscribers?|retention|churn|market conditions|unit sales|demanda|pedidos|estoques?|nachfrage|auftrag\w+|absatz|demande|commandes|ventes|clientes?)\b'),
    '価格・コスト': (
        r'価格|単価|値上げ|値下げ|転嫁|コスト|費用|原価|採算|利幅|人件費|利益率|粗利|インフレ|マージン|利ざや|利鞘|順ざや|スプレッド|原材料|効率化'
        r'|毛利|成本|价格|價格|원가|비용|가격|수익성'
        r'|\b(?:pric(?:es?|ing)|costs?|expenses?|savings|margins?|inflation\w*|product mix|raw materials?|wages?|profitability|profitabel\w*|kosten\w*|preisen?|margen?|coûts?|marges?|prix|precios?|preços?|custos?|costes?)\b'),
    '戦略・競争環境': (
        r'戦略|競争|競合|市場シェア|提携|新製品|新商品|参入|撤退|差別化|シナジー|中期経営|成長投資|研究開発|事業ポートフォリオ|構造改革|成長基盤|販売チャネル|収益モデル|市場開拓|デジタル化'
        r'|战略|策略|竞争|競爭|市占|경쟁|전략|시장점유율'
        r'|\b(?:strateg\w*|compet(?:e|i\w*)|market share|partnerships?|synerg\w*|product launch\w*|product roadmap|r&d|research and development|innovation|restructuring|new markets?|positioning|wettbewerb\w*|stratég\w*|concurren\w+|estrat[eé]g\w*|concorrência)\b'),
    'セグメント': (
        r'セグメント|事業別|部門別|地域別|海外事業|国内事業|事業部|事業利益|分野別|事業では|事業において|事業の|各事業|分部|各业务|사업부|부문별'
        r'|\b(?:segments?|business (?:lines?|units?)|divisions?|geographic(?:al)?|by region|regional|operating units?|segmentos?|segmente?|sparten?)\b'),
    '資本配分・株主還元': (
        r'株主還元|自己株式|自社株|増配|減配|配当|資本配分|資本政策|資本効率|資本コスト|資本規律|資本戦略|設備投資|成長投資|戦略投資|投資計画|投資枠|投資規律|買収|資産売却|事業売却|株式売却|資金調達|資本充足|キャッシュ創出|キャピタルアロケーション|ハードルレート'
        r'|股息|回购|回購|資本支出|资本开支|자사주|배당|설비투자'
        r'|\b(?:m\s*&\s*a|dividends?|buybacks?|repurchas\w*|capital (?:allocation|expenditure\w*|returns?|investment\w*|management|discipline)|return on (?:capital|equity|investment)|shareholder returns?|capex|acquisitions?|divest\w*|deleverag\w*|repay\w* debt|dividendos?|recompras?|investitionen|dividenden?|aktienrückkauf|dividendes?|investissements?)\b'),
    'リスク': (
        r'リスク|ずれ込|延期|遅延|工事が遅れ|遅れた場合|懸念|不確実|金利|為替|減損|損失|逆風|関税|規制|制裁|地政学|訴訟|危機|感応度|警戒|不透明|引当金|供給制約|調達難|ボトルネック|市場変動'
        r'|风险|風險|匯率|汇率|위험|환율|불확실'
        r'|\b(?:risks?|uncertain\w*|exposures?|vulnerab\w*|impairment\w*|regulat\w*|tariffs?|sanctions?|litigation|interest rates?|volatility|currency|foreign exchange|credit losses|headwinds?|supply constraints?|geopolitical|risik\w*|risques?|riesgos?|riscos?|incertidumbre|wechselkurs\w*)\b'),
}
TOPICS = (*TERMS,'質疑応答')
_PATTERNS = [(k,re.compile(v)) for k,v in TERMS.items()]

def _topics(key):
    return [name for name,pattern in _PATTERNS if pattern.search(key)]

_PAGE_NO = re.compile(r'^(?:page|p[.\-]?|第)?\s*[-–—]?\s*\d{1,4}\s*(?:(?:of|/)\s*\d{1,4}|ページ|頁|页)?\s*[-–—]?$')
_LEGAL = re.compile(
    r'(?:^certain statements in (?:this|the) (?:press release|report|presentation)|^uncertainties (?:that|which) could cause|actual results to differ materially|subject to change without notice|^\[会社名略称\]|^会社名略称|^会社名の略称|^補足説明資料$|^conference call and webcast|^to supplement .*financial|^non-gaap (?:measures|financial measures)|^other information|^definitions of non-gaap|^certification pursuant|^cautionary (?:statement|note)|^目次$|^table of contents|正当性・妥当性|(?:将来|業績予想|見通し).{0,24}(?:記述|に関する注意|に関するご注意|に関する留意|に関する注記|に関する免責)|免責事項|[予見]測に関する注意|投資勧誘を目的|勧誘を目的と|本資料.{0,40}(?:勧誘|予測|将来|正確性|情報提供を目的)|実際の業績.{0,22}異なる|将来の業績を保証|無断転載|著作権|前瞻性[聲声]明'
    r'|disclaimer\b|forward[‐‑– -]looking statements?|safe harbou?r|actual results (?:may|could|might|can) differ|undertake\w* no obligation|does not constitute (?:an |the )?offer|not (?:a|an) (?:guarantee|offer)\b|zukunftsgerichtete aussagen|déclarations prospectives)')
_FURNITURE = re.compile(
    r'^(?:\*{1,3}(?:tax|includes)|\([a-z]\)\s+(?:comprised|acquisition)|図形|ai\s*生成コンテンツ|日時\s*:|回答者\s*:|説明者\s*:|登壇者\s*:|登壇役員|資料目次|登壇者一覧|資料の見方|contents$|table of contents|目次|conference call (?:details|information)|media contact|investor relations|for more information|tel\s*:|fax\s*:|https?://|www\.|資料に関する|お問い合わせ|(?:注|\(注\)|\(備考\)|※)\s*\d*[:.]?)'
    r'|©|copyright|all rights reserved|無断複製|本日のご説明|(?:本日|ご参加).{0,30}ありがとう|ページをご覧|ページをお願い|ご説明(?:いた)?します|ご清聴|thank you for (?:joining|attending)|^operator\s*:|\b(?:reconciliation of|use of|limitations of) non-gaap'
    r'|\.{4,}|\S+@\S+\.\w+')
_LEGAL_BACK = re.compile(r'^(?:\d+\.?\s*)?(?:outlook|results of operations|business overview|financial highlights|guidance|questions? (?:&|and) answers?|q\s*&\s*a|業績の?見通し|質疑応答|経営方針|決算概要|業績概要)\b')
_Q = re.compile(r'^(?:(?:\[|【|\()?(?:question|analyst|質問(?:者)?|問|提问|提問|질문|frage|pregunta|pergunta|q)\s*(?:[0-9]{1,3})?(?:[)\]】]|\s*[:.、)\-–—])|q(?=\s|$)|(?:質問|問|question|질문)(?=\s*\d*\s*$))',re.I)
_A = re.compile(r'^(?:(?:\[|【|\()?(?:answer|response|回答|答弁|答|回应|答复|答覆|답변|antwort|réponse|respuesta|resposta|a)\s*(?:[0-9]{1,3})?(?:[)\]】]|\s*[:.、)\-–—])|a(?=\s*(?:$|[\u3040-\u30ff\u3400-\u9fff(]))|(?:回答|答|answer|답변)(?=\s*\d*\s*$))',re.I)
_QA_HEADER = re.compile(r'^(?:q\s*&\s*a|質疑応答|questions? (?:and|&) answers?|問答|질의응답)')
_QA_END = re.compile(r'^(?:以上|おわりに|参考資料|添付資料|補足資料|appendix|closing (?:remarks|statement)|conclusion|prepared remarks|end of (?:the )?(?:q&a|call))\b')
_DATE = re.compile(r'^(?:20\d{2}[./年-]\s*\d{1,2}[./月-]\s*\d{1,2}日?|20\d{2}年\d+月期\s*(?:第\s*\d\s*四半期|上半期|通期)?\s*(?:決算|決算報告|決算説明会|決算・経営説明会)?)$')
_GRID = re.compile(r'(?:^|\s)[△▲+\-($¥]*\s*\d[\d.,]*[%)千万円]*\s+(?:[△▲+\-($¥]*\s*\d[\d.,]*[%)千万円]*|—)(?:\s|$)')
_BAD = re.compile(r'^(?:以上|目次|登壇者|参考資料|以上です|表紙|consolidated (?:statements?|balance sheets?)|notes? to (?:the )?consolidated|unaudited|\(unaudited\)|in millions|dollars in|information about|net cash flows? (?:from|used|provided))\b')
_STOPPER = re.compile(r'^(?:[<〈《【\[].{1,52}[>〉》】\]]|\(?単位[: ].*|\(?(?:億円|百万円|千円|million|billion)\)?|20\d\d年\d+月(?:期|末)|fy\s*20\d\d|\d{1,2}/\d{1,2}(?:期|末)?)$')
_BREAK = re.compile(r'[。？！?!]|(?<!\b[A-Z])[.](?=[\s”"]|$)')
_FINITE = re.compile(r'(?:\b(?:are|is|was|were|will|has|have|would|should|than|expect\w*|increased|increases|decreased|grew|remain\w*|continues?|anticipate\w*|plan to|intend\w*|believe\w*|improve\w*)\b|した|する|ます|です|見込|目指|により|に向け|に伴|進め|との|好調|方針|が増|を増|を拡大|を強化|を維持|を推進|を抑制|を上回|収益力|に注力|を検討|する予定|前年比|前年同期比)')
def _table(raw):
    """株数・科目名の羅列は原文側だけに残す。文章中の数値は残す。"""
    return (not _WORD.search(raw) or (bool(_GRID.search(raw)) and not _FINITE.search(raw)) or
            bool(re.fullmatch(r'(?:(?:20)?\d{1,4}(?:年(?:度)?|/\d{1,2}(?:期|末)?|q(?:累計)?|(?:[.]\d+)?[万億兆]?円|[.]?\d*%)\s*)+',raw)) or
            (len(raw)<65 and raw.count('—')>=2) or
            (len(raw)<48 and not _FINITE.search(raw) and
            bool(re.search(r'\s[+$¥△▲\-]?\(?\d{1,3}(?:,\d{3})+\)?(?:円|億円|百万円)?$',raw))))
def _marker(v):
    if _QA_HEADER.match(v):return ''
    if _Q.match(v):return 'question'
    if _A.match(v):return 'answer'
    return ''

def _edges(lines):
    ix=[i for i,x in enumerate(lines) if x.strip()]
    return set(ix[:2]+ix[-2:])

def _key(line):
    return re.sub(r'\s+(?:page\s*)?\d{1,3}$','',normalize(line))

def _head(v):
    return (0<len(v)<82 and not _EOL.search(v) and not _BULLET.match(v)
            and not _marker(v) and not _FINITE.search(v) and not _table(v)
            and not re.search(r'[、,:]$|^(?:代表取締役|常務執行役員|役員|株式会社|\d+\s*万円|登壇役員|\(\d+\)\s*)',v)
            and not re.match(r'^(?:and |of |the company |to |in |but |on |our |a |an |we |this )',v)
            and (len(v)<32 or len(v.split())>=3))

def _pieces(block):
    limit=410 if re.search(rf'[{_CJK}]',block) else 680
    while len(block)>limit:
        stops=[m.end() for m in _BREAK.finditer(block,0,limit)]
        i=stops[-1] if stops else max(block.rfind('\n',0,limit),block.rfind(' ',0,limit))
        if i<=0:i=limit
        yield block[:i].strip()
        block=block[i:].strip()
    if block:yield block

def _blocks(raw,skip,qa_state):
    """境界は元の文字位置で管理し、行をまたぐ場合も抜粋を改変しない。"""
    lines=raw.splitlines(keepends=True)
    edges=_edges(lines)
    title=''; candidates=[];legal=False
    start=None; pos=0; previous='';is_bullet=False
    def flush():
        nonlocal start,previous,is_bullet
        if start is not None:
            block=raw[start:pos].strip()
            for part in _pieces(block):
                candidates.append((start,part,qa_state['role'],qa_state['number'],is_bullet))
        start=None;previous='';is_bullet=False
    for i,line in enumerate(lines):
        v=normalize(line)
        clean=_LEADING.sub('',v)
        role=_marker(clean)
        if qa_state['role']=='question' and re.match(r'^(?:[ＡA]\s+|回答\s+|答\s+)',line.lstrip()):
            role='answer'
        # Footnote letters and stock classes (A) do not start a reply.
        if role=='answer' and qa_state['role']=='narrative':role=''
        if not title and i<3 and _DATE.match(v) and ('決算' in v):title=line.strip()[:88]
        if not clean or (i in edges and _key(line) in skip and not role and not _QA_END.match(clean)):
            flush()
        elif _LEGAL.search(v):
            flush(); legal=True;qa_state['role']='narrative'
        elif legal and not (_LEGAL_BACK.search(v) or role):
            pass
        elif _QA_HEADER.match(clean) or _QA_END.match(clean):
            flush();qa_state['role']='narrative';legal=False
            if not title and _QA_HEADER.match(clean):title=line.strip()[:88]
        elif (_PAGE_NO.match(v) or _FURNITURE.search(v) or _DATE.match(v) or _BAD.match(v)
                or _STOPPER.match(v) and not role):
            flush()
        elif not role and _table(clean):
            flush()
        else:
            legal=False
            bullet=bool(_BULLET.match(line.strip()))
            if role:
                flush()
                if role=='question':
                    qa_state['number']+=1
                qa_state['role']=role
            if bullet or previous and _EOL.search(previous) and qa_state['role']=='narrative':
                flush()
            head=not role and not bullet and _head(v)
            # A short top line immediately followed by a wrapped phrase is often a sentence.
            if head and i+1<len(lines) and re.search(r'(?:[のはがをとでなにし、]| of| due to| from| by| and| in| for| to| with| as| than)$',v):
                head=False
            if head and qa_state['role']=='narrative' and start is None and (len(v)<31 or i<6):
                if not title and i<7:title=line.strip()[:88]
            elif head and qa_state['role']=='narrative' and start is not None and is_bullet and len(v)<18 and len(previous)<54 and not previous.endswith(('、',',','て','の','や','に','と','か','を','で','が','は','し')):
                flush()
            else:
                if start is None:
                    start=pos; is_bullet=bullet
                previous=v
        pos+=len(line)
    flush()
    return title,candidates

def enrich(pages):
    """ページ順の原文に、抜粋・トピック・資料内Q&A対応番号を追加する。"""
    pages=list(pages)
    edges=Counter()
    for page in pages:
        lines=page['text'].splitlines()
        edges.update({_key(lines[i]) for i in _edges(lines) if len(lines[i])<110 and not _EOL.search(lines[i])})
    skip={key for key,n in edges.items() if n>=max(2,(len(pages)+4)//5)}
    qa_state=dict(role='narrative',number=0)
    seen=set();result=[]
    for page in pages:
        title,blocks=_blocks(page['text'],skip,qa_state)
        keep=[];selected=[]
        for n,(_,text,role,num,bullet) in enumerate(blocks):
            key=normalize(text)
            if not key or _LEGAL.search(key) or _FURNITURE.search(key):continue
            tags=_topics(key)
            letters=len(_WORD.findall(key))
            cjk=bool(re.search(rf'[{_CJK}]',key))
            if role!='narrative':
                if letters<2 or not _WORD.search((_Q if role=='question' else _A).sub('',key)):continue
                tags.append('質疑応答')
            else:
                if not tags or letters<(9 if cjk else 18):continue
                if text.count('\n')>=4 and len(key.split())<20 and not _EOL.search(key) and not bullet:continue
                if not (bullet or _FINITE.search(key) or _EOL.search(key) or len(key)>85):continue
            marker=(role,num if role!='narrative' else None,key)
            if marker in seen:continue
            seen.add(marker)
            item=dict(text=text,topics=tags,role=role)
            if role!='narrative' and num:item['qa']=num
            if role!='narrative':selected.append((n,item))
            else:
                score=(3*int(TOPICS[0] in tags)+2*int(TOPICS[1] in tags)+2*int(TOPICS[6] in tags)
                       +min(3,len(tags))+int(bullet)+int(_EOL.search(key) is not None))
                keep.append((score,n,item))
        selected.extend((n,q) for score,n,q in sorted(keep,key=lambda x:(-x[0],x[1]))[:6])
        excerpts=[v for _,v in sorted(selected,key=lambda pair:pair[0])]
        tags={tag for e in excerpts for tag in e['topics']}
        result.append(dict(page,heading=title,topics=[t for t in TOPICS if t in tags],passages=excerpts))
    return result
