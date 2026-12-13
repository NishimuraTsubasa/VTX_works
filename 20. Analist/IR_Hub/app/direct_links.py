"""事前に確認した公式サイトから静的リンクだけをたどり、決算短信の候補を返す。

HTMLの並び順・見出し・ファイル名から期や発行体を確定しない。判定はPDF表紙側で行う。
"""
from __future__ import annotations

import re
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit

from lxml import html

from source import Web, blocked_host, checked_url, normal, visible_label


_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_BLOCK = re.compile(r"(?:^|\.)(?:sec\.gov|localhost|local|internal)$")
_REPORT = re.compile(r"決算(?:短信|要旨)")
_SKIP = re.compile(r"英語|英文|英訳|english|訂正|修正|補足|参考資料|説明会|プレゼン|質疑|ハイライト|"
                   r"有価証券|開示事項|お知らせ|説明資料|サマリー|個別決算|非連結|"
                   r"presentation|supplement|(?:^|[/_.-])(?:en|eng|qa|qanda)(?:[/_.-]|$)", re.I)
_URL_REPORT = re.compile(r"(?:tanshin|tansin|summary[0-9_-]*(?:jp|ja))[^/]*\.pdf$", re.I)
_RESULT = re.compile(r"決算(?:短信|要旨|資料|報告|発表|関連|情報|データ)|業績発表|"
                     r"/(?:financial[-_]?results?|kessan|tanshin|earnings?|fs)(?:[/.]|$)", re.I)
_LIBRARY = re.compile(r"IR(?:資料|ライブラリ)|財務(?:情報|資料)|ダウンロードセンター|"
                      r"/(?:ir|investors?)/library(?:/(?:index\.html?)?|\.html?)?$", re.I)
_IR = re.compile(r"^(?:IR|IR情報|株主情報|投資家(?:情報|の皆さまへ)|.*株主.*投資家.{0,12})$|"
                 r"/(?:ir|investors?|investor[-_]relations)(?:/(?:index\.html?)?|\.html?)?$", re.I)


def _rank(label, path):
    """一覧・IRを優先。明示された決算発表のHTMLも一覧への導線になり得る。"""
    text = normal(label)
    if (re.search(r"\.[a-z0-9]{1,6}$", path, re.I)
            and not re.search(r"\.(?:s?html?|aspx?|php)$", path, re.I)):
        return 0
    if (re.search(r"過去|アーカイブ|カレンダー|お問い合わせ|個人投資家|株主総会|訂正|質疑", text)
            or re.search(r"/(?:en|english|archives?|contact|calendar|edgar)/", path, re.I)):
        return 0
    if re.search(r"決算(?:説明会|発表)", text) and not _RESULT.search(path):
        return 1
    if _SKIP.search(text):
        return 0
    target = text + " " + path
    if _RESULT.search(target):
        return 4
    if _LIBRARY.search(target):
        return 3
    return 2 if _IR.search(text) or _IR.search(path) else 0


def _label(a):
    text = visible_label(a)
    if text == "資料":
        text = a.get("aria-label") or a.get("title") or a.xpath("string(.//img/@alt)") or text
    return " ".join(text.split())[:240]


def _pdf_title(a, label, path):
    if _SKIP.search(normal(label)) or _SKIP.search(path):
        return ""
    if _REPORT.search(normal(label)):
        return label
    # 表の「資料」「PDF」などは同じ行の見出しだけを参照。表全体の文言を流用しない。
    row_headers = a.xpath("ancestor::tr[1]/th[not(.//a)]")
    titles = [" ".join(th.text_content().split())[:120] for th in row_headers]
    if not titles:
        # 例：<li>決算短信 <a><img alt="PDF"></a></li>
        containers = a.xpath("ancestor::*[self::li or self::p or self::td][1][count(.//a)=1]")
        titles = [_label(node) for node in containers]
    for text in titles:
        if _REPORT.search(normal(text)) and not _SKIP.search(normal(text)):
            return (text + " " + label)[:240]
    return label if _URL_REPORT.search(path) else ""


def origin(issuer):
    """事前承認済みの起点と許可ホスト。HTMLやPDFから追加しない。"""
    src = issuer["source"]
    start = src["url"]
    hosts = {urlsplit(start).hostname, *src.get("allowed_hosts", [])}
    if len(hosts) != 1 or any(not h or not _HOST.fullmatch(h) or blocked_host(h)
                              or _BLOCK.search(h) for h in hosts):
        raise ValueError("公式サイトの承認済みホストを1つだけ指定してください")
    return checked_url(start, base=start, allowed_hosts=hosts), sorted(hosts)


def discover(issuer, raw: bytes, web: Web, *, max_pages=6, max_pdfs=14):
    """起点を含め最大6ページ・2階層。戻り値は未検証のPDF候補（掲載順）。"""
    if max_pages < 1 or max_pdfs < 1:
        return []
    src = issuer["source"]
    start, hosts = origin(issuer)

    def check(href, base):
        return checked_url(href, base=base, allowed_hosts=hosts)

    redirected = getattr(web, "jp_start_url", None)
    if isinstance(redirected, str) and redirected:
        start = check(redirected, start)
    # ページごとに候補を優先度順で処理。同順位ではHTML出現順を保つ。
    pending = {start: (0, 0, "")}
    seen, hits = set(), {}
    for _ in range(min(max_pages, 6)):
        if not pending:
            break
        url = max(pending, key=lambda key: pending[key][0])
        rank, depth, ir_url = pending.pop(url)
        seen.add(url)
        if hits and rank < 4:
            break
        try:
            if depth:
                raw, headers = web.get(url)
                url = check(headers.get("final_url", url), url)
                seen.add(url)
                pending.pop(url, None)
            if not raw or raw.lstrip().startswith(b"%PDF-"):
                continue
            try:
                content = raw.decode(src.get("encoding", "utf-8-sig"))
            except UnicodeDecodeError:
                content = raw.decode("cp932", errors="replace")
            doc = html.fromstring(content, parser=html.HTMLParser(no_network=True))
            base = check(doc.xpath("string(//base[@href][1]/@href)") or url, url)
        except HTTPError as exc:
            # 障害や拒否を「更新なし」と混同しない。存在しない枝だけは次の候補へ。
            if exc.code in (404, 410):
                continue
            raise
        if rank == 2 or (not depth and _IR.search(urlsplit(url).path)):
            ir_url = url
        for a in doc.xpath("//a[@href][not(ancestor::template or ancestor::noscript)]"):
            href = a.get("href").strip()
            if not href or href.startswith("#"):
                continue
            try:
                dest = check(href, base)
            except ValueError:
                continue
            if dest in seen or dest in hits:
                continue
            path = unquote(urlsplit(dest).path)
            label = _label(a)
            if path.lower().endswith(".pdf"):
                title = _pdf_title(a, label, path)
                if title:
                    ir = ir_url or (url if _rank("", urlsplit(url).path) >= 2 or rank >= 2 else "")
                    hits[dest] = dict(url=dest, title=title, page_url=url, ir_url=ir)
                    if len(hits) >= max_pdfs:
                        return list(hits.values())
            elif depth < 2:
                priority = _rank(label, path)
                if priority > pending.get(dest, (0,))[0]:
                    pending[dest] = (priority, depth + 1, ir_url)
        if hits and (rank == 4 or _rank("", urlsplit(url).path) == 4 or len(hits) > 1):
            break
    return list(hits.values())
