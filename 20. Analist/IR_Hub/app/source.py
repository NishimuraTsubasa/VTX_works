"""許可した公開 IR サイトの HTML・PDF 取得と第一ライフグループの表解析。"""
from __future__ import annotations

import hashlib
import re
import time
import unicodedata
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

from lxml import html

SOURCE = "https://www.daiichilife-group.com/investor/library/download/"
HOST = urlsplit(SOURCE).hostname
DEFAULT_CATEGORIES = ["決算短信", "決算・経営説明会", "決算電話会議", "決算資料"]


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def blocked_host(host):
    """JPXグループやTDnetの既知のホストは手動設定や転送先でも除外。"""
    host=(host or '').lower().rstrip('.')
    return any(host==h or host.endswith('.'+h) for h in (
        'jpx.co.jp','jpx.jp','jpxgroup.co.jp','jpxresearch.co.jp','jpx-jquants.com',
        'jpx-data.com','jpx-jquants.jp','jquants.com','tdnet.info','tdnet.co.jp',
        'tdnet.jp','tse.or.jp','tse.co.jp','jasdaq.co.jp','ose.or.jp'))

def checked_url(href: str, *, base=SOURCE, allowed_hosts=(HOST,)) -> str:
    """初期URL、PDFリンク、リダイレクト先の全てで同じ許可先を使う。"""
    if not isinstance(href, str) or re.search(r'[\\\x00-\x1f\x7f]', href):
        raise ValueError("不正な取得先です")
    u = urlsplit(urljoin(base, href.strip()))
    if (u.scheme != "https" or not u.hostname or blocked_host(u.hostname) or u.hostname not in allowed_hosts
            or u.port not in (None, 443) or u.username is not None):
        raise ValueError("許可した HTTPS ホスト以外です: " + href[:180])
    return urlunsplit(("https", u.hostname, quote(u.path, safe="/%:@-._~!$&'()*+,;="),
                       quote(u.query, safe="=&?/%:@-._~!$'()*+,;"), ""))


def normal(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))


def visible_label(a):
    parts = a.xpath('.//text()[not(ancestor::*[contains(@class,"filesize") or '
                    'contains(@class,"visually-hidden") or @aria-hidden="true"])]')
    s = re.sub(r"\s+", " ", "".join(parts)).strip()
    s = re.split(r"\s*(?:\[\s*PDF\b|PDFファイルが|新規ウィンドウ)", s, flags=re.I)[0]
    return s.strip() or "資料"


def grid(table):
    """結合セルを展開。同じセルが占める各位置には同じ要素を保持する。"""
    slots, result = {}, []
    rows = table.xpath("./thead/tr | ./tbody/tr | ./tr")
    for row_i, row in enumerate(rows):
        col_i = 0
        for cell in row.xpath("./th|./td"):
            while (row_i, col_i) in slots:
                col_i += 1
            height, width = int(cell.get("rowspan", 1)), int(cell.get("colspan", 1))
            if not (1 <= height <= 200 and 1 <= width <= 32):
                raise ValueError("想定外の結合セルです")
            for rr in range(row_i, row_i + height):
                for cc in range(col_i, col_i + width):
                    if (rr, cc) in slots:
                        raise ValueError("表のセル配置が重複しています")
                    slots[rr, cc] = cell
            col_i += width
        result.append({c: cell for (r, c), cell in slots.items() if r == row_i})
    return result


def year_info(table):
    heads = table.xpath("preceding::h2[1]")
    title = normal(heads[0].text_content()) if heads else ""
    m = re.search(r"(20\d{2})年度", title)
    end = re.search(r"(20\d{2})年3月期", title)
    by_id = re.search(r"table-(20\d{2})\b", table.get("aria-labelledby", ""))
    years = set()
    if m:
        years.add(int(m[1]))
    if end:
        years.add(int(end[1]) - 1)
    if by_id:
        years.add(int(by_id[1]))
    if len(years) != 1:
        raise ValueError("年度を一意に判定できません: " + title)
    return years.pop()


def parse_listing(raw: bytes):
    tree = html.fromstring(raw.decode("utf-8-sig"))
    items, seen_tables = {}, 0
    for table in tree.xpath("//table"):
        if ("table__matrix" not in table.get("class", "").split()
                and "四半期" not in table.text_content()):
            continue
        fy = year_info(table)
        quarters = {}
        for row in grid(table):
            headers = {c: normal(e.text_content()) for c, e in row.items() if e.tag == "th"}
            if not quarters:
                for c, label in headers.items():
                    match = re.fullmatch(r"第?([1-4])四半期", label)
                    if match:
                        quarters[c] = int(match[1])
                if quarters and sorted(quarters.values()) != [1, 2, 3, 4]:
                    raise ValueError(f"FY{fy} の四半期の列が変わりました")
                continue
            distinct = []
            for c in sorted(row):
                if c < min(quarters) and row[c] not in distinct:
                    distinct.append(row[c])
            row_labels = [re.sub(r"※.*$", "", normal(x.text_content())) for x in distinct]
            if not row_labels or not row_labels[0]:
                raise ValueError(f"FY{fy} の資料区分が取得できません")
            category = row_labels[0]
            entity = row_labels[1] if len(row_labels) > 1 else "グループ"
            for c, q in quarters.items():
                if c not in row:
                    raise ValueError(f"FY{fy} {category} で四半期の列が足りません")
                cell = row[c]
                if c != min(cc for cc in quarters if row.get(cc) is cell):
                    continue
                # 複数四半期を横断する共通セルに単一の四半期を付与しない。
                quarter = q if int(cell.get("colspan", 1)) == 1 else None
                for a in cell.xpath(".//a[@href]"):
                    href = a.get("href").strip()
                    if not urlsplit(href).path.lower().endswith(".pdf"):
                        continue
                    url = checked_url(href)
                    key = digest(url.encode("utf-8"))[:20]
                    label = visible_label(a)
                    hint = re.search(r"\[\s*PDF\s*[:：]\s*([^\]]+)\]", a.text_content(), re.I)
                    period = f"{fy+1}年3月期"
                    title = " / ".join([period, f"第{quarter}四半期" if quarter else "年度共通",
                                        category, entity, label])
                    record = dict(document_id=key, fiscal_year=fy, fiscal_period=period,
                                  quarter=quarter, category=category, company=entity,
                                  label=label, title=title, source_url=url,
                                  listed_size=hint[1].strip() if hint else "")
                    if key in items and items[key]["source_url"] != url:
                        raise ValueError("資料IDが重複しました")
                    items.setdefault(key, record)
        if not quarters:
            raise ValueError(f"FY{fy} の四半期見出しが見つかりません")
        seen_tables += 1
    if not seen_tables or not items:
        raise ValueError("年度別の四半期表またはPDFが見つかりません。HTMLの変更をご確認ください")
    return list(items.values())


class OfficialOnly(HTTPRedirectHandler):
    def __init__(self, check=checked_url):
        super().__init__()
        self.check = check

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = self.check(urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, target)


def retry_delay(header, default):
    if not header:
        return default
    try:
        return max(default, int(header))
    except ValueError:
        try:
            return max(default, (parsedate_to_datetime(header) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return default


class RateLimit(Exception):
    pass


class Web:
    def __init__(self, cfg, *, base=SOURCE, allowed_hosts=(HOST,)):
        hosts = frozenset(allowed_hosts)
        self.check = lambda address: checked_url(address, base=base, allowed_hosts=hosts)
        self.opener = build_opener(OfficialOnly(self.redirect_target))
        self.timeout = cfg["timeout_seconds"]
        self.interval = cfg["request_interval_seconds"]
        self.next_request = 0
        self.robots = {}
        self.pdf_max = cfg["max_pdf_mb"] * 1024 ** 2

    def redirect_target(self, url):
        url=self.check(url)
        if getattr(self,'check_robots',False) and urlsplit(url).hostname in self.robots:self.allowed(url)
        return url

    def allowed(self,url):
        from urllib.robotparser import RobotFileParser
        host=urlsplit(url).hostname
        if host not in self.robots:
            rule=RobotFileParser('https://'+host+'/robots.txt')
            try:
                body,_=self._send(rule.url)
                rule.parse(body.decode('utf-8-sig','replace').splitlines())
            except HTTPError as err:
                if err.code not in (404,410):raise ValueError('robots.txt が確認できません') from err
                rule.allow_all=True
            self.robots[host]=rule
            pace=rule.crawl_delay('IRHub')
            if pace:
                self.interval=max(self.interval,pace)
                self.next_request=max(self.next_request,time.monotonic()+pace)
        if not self.robots[host].can_fetch('IRHub',url):
            raise ValueError('robots.txt で収集が認められていないURLです')
        return url

    def get(self, url, *, pdf=False, validators=None, package=False):
        url = self.check(url)
        if getattr(self,'check_robots',False):self.allowed(url)
        return self._send(url,pdf=pdf,validators=validators,package=package)

    def _send(self,url,*,pdf=False,validators=None,package=False):
        url=self.check(url)
        headers = {"User-Agent": "IRHub/9.0 (periodic public IR download)",
                   "Accept": "application/pdf" if pdf else ("*/*" if package else "text/html"),
                   "Accept-Encoding": "identity"}
        if validators:
            if validators.get("etag"):
                headers["If-None-Match"] = validators["etag"]
            if validators.get("last_modified"):
                headers["If-Modified-Since"] = validators["last_modified"]
        limit = self.pdf_max if pdf or package else 5 * 1024 ** 2
        for attempt in range(3):
            delay = 3 * 2 ** attempt
            time.sleep(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + self.interval
            try:
                req = Request(url, headers=headers)
                with self.opener.open(req, timeout=self.timeout) as res:
                    self.check(res.url)
                    if res.status != 200:
                        raise ValueError(f"HTTP {res.status}")
                    length = int(res.headers.get("Content-Length") or 0)
                    if length > limit:
                        raise ValueError(f"サイズ上限超過 {length:,} bytes")
                    data = res.read(limit + 1)
                    if len(data) > limit:
                        raise ValueError("受信サイズ上限を超えました")
                    if length and length != len(data):
                        raise OSError("受信が途中で終了しました")
                    if pdf:
                        check_pdf(data)
                    return data, {"etag": res.headers.get("ETag", ""),
                                  "last_modified": res.headers.get("Last-Modified", ""),
                                  "final_url": res.url}
            except HTTPError as exc:
                exc.close()
                if exc.code == 304 and validators:
                    return None, {}
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    raise
                delay = retry_delay(exc.headers.get("Retry-After"), delay)
                if delay > 90 or (exc.code == 429 and attempt == 2):
                    raise RateLimit(f"HTTP {exc.code} のため今回の残りの取得を中止しました") from exc
                if attempt == 2:
                    raise
            except (URLError, TimeoutError, HTTPException, OSError):
                if attempt == 2:
                    raise
            self.next_request = max(self.next_request, time.monotonic() + delay)


def check_pdf(data):
    if not data.lstrip()[:8].startswith(b"%PDF-") or b"%%EOF" not in data[-8192:]:
        raise ValueError("PDFの先頭または終端が不正です。HTML応答・ダウンロード中断の可能性があります")
