"""IR収集先の登録・検証と静的な一覧のPDFリンク抽出。"""
from __future__ import annotations

import codecs
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata
from urllib.parse import unquote, urlsplit

from lxml import html

from source import DEFAULT_CATEGORIES, SOURCE, Web, checked_url, digest, parse_listing, visible_label


_RESERVED = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]|CONIN\$|CONOUT\$)(?:\s*\.|$)", re.I)
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_KINDS = ("daiichi", "links", "local")


def _text(value, field):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError(f"{field} は空欄や制御文字を含まない文字列で指定してください")
    return value.strip()


def _strings(value, field):
    if not isinstance(value, list):
        raise ValueError(f"{field} には文字列の配列を指定してください")
    return list(dict.fromkeys(_text(entry, field) for entry in value))


def _key(txt):
    return unicodedata.normalize("NFKC", txt).casefold()


def _excel_label(value, field):
    """出力やExcelの比較条件にそのまま使用する短い分類名。"""
    txt = _text(value, field)
    norm = unicodedata.normalize("NFKC", txt).strip()
    if (not norm or norm[0] in "=+-@<>" or any(ch in norm for ch in "*?~")
            or any(unicodedata.category(ch) in ("Cc", "Cs", "Cf") or ch in "\ufffe\uffff" for ch in txt)
            or len(txt.encode("utf-16-le")) > 128):
        raise ValueError(f"{field} は数式やワイルドカードを含まない64文字以内の分類名を指定してください")
    return txt


def _valid_folder(folder):
    cmp = _key(folder)
    if cmp == "universe":
        raise ValueError("Universe は企業比較用です。別の会社フォルダ名を指定してください")
    if (cmp != cmp.strip() or not cmp or cmp.endswith(".") or _BAD_NAME.search(cmp)
            or _RESERVED.match(cmp) or len(folder.encode("utf-16-le")) > 128):
        raise ValueError(f"Windowsで安全に利用できる64文字以内の会社フォルダ名を指定してください: {folder}")
    return folder


def _host(host):
    host = _text(host, "ホスト名").lower()
    if not _HOST.fullmatch(host) or len(host) > 253 or host.endswith((".local", ".localhost")):
        raise ValueError("ホスト名のみを指定してください。例 www.example.co.jp")
    return host


def _source(src, code, month):
    if not isinstance(src, dict) or src.get("type") not in _KINDS:
        raise ValueError(f"{code} の source.type は daiichi / links / local から選択してください")
    kind = src["type"]
    if kind == "local":
        return {"type": kind, "url": ""}
    if kind == "daiichi":
        if code != "8750" or src.get("url", SOURCE) != SOURCE or month != 3:
            raise ValueError("daiichi は第一ライフグループ（8750・3月決算）の専用設定です")
        return {"type": kind, "url": SOURCE}
    src = dict(src)
    url = _text(src.get("url"), "source.url")
    u = urlsplit(url)
    if u.scheme != "https" or not u.hostname:
        raise ValueError("source.url に https:// で始まる一覧URLを設定してください")
    hosts = [_host(u.hostname)]
    hosts.extend(_host(s) for s in _strings(src.get("allowed_hosts", []), "allowed_hosts"))
    src["allowed_hosts"] = list(dict.fromkeys(hosts))
    src["url"] = checked_url(url, base=url, allowed_hosts=src["allowed_hosts"])
    src["encoding"] = _text(src.get("encoding", "utf-8-sig"), "encoding")
    try:
        codecs.lookup(src["encoding"])
    except LookupError as exc:
        raise ValueError(f"{code} の一覧ページの文字コードを確認してください") from exc
    if src.get("fy_label","start") not in ("start","end"):
        raise ValueError("fy_label は start または end です")
    for k in ("include_regex", "exclude_regex", "metadata_regex"):
        if k not in src:
            continue
        try:
            pat = re.compile(_text(src[k], k), re.I)
        except re.error as exc:
            raise ValueError(f"{code} の {k} を確認してください: {exc}") from exc
        if k == "metadata_regex":
            allowed = {"fy", "end_year", "q", "category"}
            if not pat.groupindex or set(pat.groupindex) - allowed:
                raise ValueError("metadata_regex に fy / end_year / q / category の名前付きグループを設定してください")
    if "category" in src:
        src["category"] = _text(src["category"], "source.category")
    return src


def validate_company(entry: dict) -> dict:
    """1件の設定を検証し、省略値を埋める。元の辞書は変更しない。"""
    if not isinstance(entry, dict):
        raise ValueError("companies の要素は会社ごとのオブジェクトです")
    code = _text(entry.get("code"), "code")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", code) or _RESERVED.match(code):
        raise ValueError("企業コードには半角英数字で始まる32文字以内の英数字・下線・ハイフンを指定してください")
    code = code.upper()
    issuer_id = _text(entry.get("issuer_id", "JP" + code), f"{code} の issuer_id")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", issuer_id):
        raise ValueError("issuer_id には半角英数字で始まる64文字以内の英数字・下線・ハイフンを指定してください")
    issuer_id = issuer_id.upper()
    industry = _excel_label(entry.get("industry", "未分類"), f"{code} の industry")
    accounting = _excel_label(entry.get("accounting", "日本基準"), f"{code} の accounting")
    if accounting.casefold() == "ifrs":
        accounting = "IFRS"
    name = _text(entry.get("name"), f"{code} の name")
    aliases = _strings(entry.get("aliases", []), f"{code} の aliases")
    folder = entry.get("folder", (code + "_" + _BAD_NAME.sub("_", name)).rstrip(". "))
    if not isinstance(folder, str):
        raise ValueError("folder は文字列で指定してください")
    _valid_folder(folder)
    month = entry.get("fiscal_end_month", 3)
    if type(month) is not int or not 1 <= month <= 12:
        raise ValueError(f"{code} の fiscal_end_month は1〜12の整数で指定してください")
    enabled = entry.get("enabled", True)
    if type(enabled) is not bool:
        raise ValueError(f"{code} の enabled は true か false です")
    src = _source(entry.get("source", {"type": "local"}), code, month)
    if src.get("adapter"):
        from overseas import BERKSHIRE
        from nvidia_source import NVIDIA
        adapters={'berkshire':(BERKSHIRE,12,'BRK-B','US_BRK'),
                'samsung':('https://www.samsung.com/global/ir/financial-information/audited-financial-statements/',12,'005930','KR005930'),
                'nvidia':(NVIDIA,1,'NVDA','USNVDA')}
        if adapters.get(src['adapter'])!=(src['url'],month,code,issuer_id):
            raise ValueError("対応する会社・一覧URL・取得設定を確認してください")
    defaults = DEFAULT_CATEGORIES if src["type"] == "daiichi" else ["*"]
    cats = _strings(entry.get("categories", defaults), f"{code} の categories")
    if not cats:
        raise ValueError(f"{code} の categories が空です。全件対象は [\"*\"] です")
    return dict(entry, code=code, issuer_id=issuer_id, industry=industry, accounting=accounting,
                name=name, aliases=aliases, folder=folder, fiscal_end_month=month,
                enabled=enabled, source=src, categories=cats)


def _all_entries(config):
    if not isinstance(config, dict) or not isinstance(config.get("companies"), list):
        raise ValueError('companies.json に {"companies": [...]} の形式で会社を登録してください')
    entries = [validate_company(obj) for obj in config["companies"]]
    for field in ("code", "issuer_id", "folder"):
        keys = {_key(c[field]) for c in entries}
        if len(keys) != len(entries):
            raise ValueError(f"companies.json の {field} が重複しています")
    return entries


def _read(path):
    def check_keys(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError("companies.json に重複するキーがあります")
        return obj
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=check_keys)


def load_companies(path: Path) -> list[dict]:
    """停止中の企業も返す。自動実行対象の決定は呼び出し側で行う。"""
    return _all_entries(_read(path))


def add_company(path: Path, entry: dict) -> dict:
    """既存の設定を残したまま1社を追加。重複時・検証エラー時は元ファイルを維持。"""
    path = Path(path)
    config = _read(path) if path.exists() else {"companies": []}
    _all_entries(config)
    new = validate_company(entry)
    config["companies"].append(new)
    _all_entries(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        temp.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return new


def make_web(issuer, cfg):
    src = validate_company(issuer)["source"]
    if src["type"] == "local":
        raise ValueError("local 設定の会社はサイトの巡回対象外です")
    if src["type"] == "daiichi":
        return Web(cfg)
    return Web(cfg, base=src["url"], allowed_hosts=src["allowed_hosts"])


def _period(label, month, fields, fy_label="start"):
    """年度は期間開始年。明示のない期や、期末月が会社区分と矛盾する期は推測しない。"""
    # 「FY2026 1Q」を単一の5桁にしない。
    label = re.sub(r"(?<=\d)\s+(?=[1-4]\s*Q)", "_", label, flags=re.I)
    label = re.sub(r"\s+", "", label)
    fy = fields.get("fy")
    end = fields.get("end_year")
    q = fields.get("q")
    shift = int(month != 12)
    if fy or end:
        if (fy and not re.fullmatch(r"20[0-9]{2}", fy)) or (end and not re.fullmatch(r"20[0-9]{2}", end)):
            raise ValueError("metadata_regex の年度に4桁の年を指定してください")
        if fy and end and int(fy) != int(end) - shift:
            raise ValueError("metadata_regex の年度と期末年が一致しません")
        year = int(fy) if fy else int(end) - shift
    else:
        years = {int(y) for y in re.findall(r"(20\d{2})年度", label)}
        years.update(int(y)-(shift if fy_label=="end" else 0) for y in re.findall(r"FY(20\d{2})(?!\d)", label, re.I))
        dates = re.findall(r"(20\d{2})(?:年|/)(\d{1,2})月?期", label)
        years.update(int(y) - shift for y, m in dates if int(m) == month)
        year = next(iter(years)) if len(years) == 1 and all(int(m) == month for y,m in dates) else None
    if q and q not in ("1", "2", "3", "4"):
        raise ValueError("metadata_regex の q に1〜4の数字を指定してください")
    if not q:
        quarters = set(re.findall(r"第?([1-4])四半期", label))
        quarters.update(re.findall(r"Q([1-4])(?!\d)", label, re.I))
        quarters.update(re.findall(r"(?<!\d)([1-4])Q", label, re.I))
        if "上半期" in label or "中間期" in label or "中間決算" in label:
            quarters.add("2")
        if "通期" in label or "期末決算" in label:
            quarters.add("4")
        q = next(iter(quarters)) if len(quarters) == 1 else None
    return year, (f"{year+shift}年{month}月期" if year is not None else "要確認"), int(q) if q else None


def _category(label):
    for needle, name in (("決算短信","決算短信"),("決算説明","決算・経営説明会"),
                         ("説明会","決算・経営説明会"), ("決算電話会議","決算電話会議"),
                         ("有価証券報告書","有価証券報告書"),("半期報告書","半期報告書")):
        if needle in label:
            return name
    return "決算資料"


def _static(issuer, raw):
    src = issuer["source"]
    tree = html.fromstring(raw.decode(src["encoding"]))
    def regex(k):
        return re.compile(src[k], re.I) if src.get(k) else None
    include, exclude, extract = [regex(k) for k in ("include_regex","exclude_regex","metadata_regex")]
    items = {}
    for a in tree.xpath("//a[@href]"):
        href = a.get("href").strip()
        try:
            if not urlsplit(href).path.lower().endswith(".pdf"):
                continue
            url = checked_url(href, base=src["url"], allowed_hosts=src["allowed_hosts"])
        except ValueError:
            continue
        filename = unquote(urlsplit(url).path.rsplit("/",1)[-1])
        label = visible_label(a)
        if label.upper() in ("資料", "PDF", "[PDF]"):
            alt = next(iter(a.xpath(".//img/@alt")), "")
            label = a.get("title") or alt or filename
        label = " ".join(label.split())[:350] or filename
        chunks = [label]
        parents = a.xpath("ancestor::*[self::li or self::tr or self::dd or self::p][1]")
        if parents and len(parents[0].xpath(".//a[@href]")) == 1:
            summary = " ".join(parents[0].text_content().split())
            if summary != label and len(summary) <= 350:
                chunks.append(summary)
        row = unicodedata.normalize("NFKC", " ".join(chunks))
        search = row + " " + unquote(url)
        if (include and not include.search(search)) or (exclude and exclude.search(search)):
            continue
        match = extract.search(search) if extract else None
        fields = match.groupdict() if match else {}
        fy, period, q = _period(row, issuer["fiscal_end_month"], fields, src.get("fy_label","start"))
        category = fields.get("category") or src.get("category") or _category(row)
        listed_size = re.search(r"\b(\d+(?:\.\d+)?\s*(?:KB|MB|KiB|MiB))\b",row,re.I)
        key = digest(url.encode("utf-8"))[:20]
        if key in items:
            if items[key]["source_url"] != url:
                raise ValueError("資料IDの重複を検出しました")
            continue
        items[key] = dict(document_id=key, fiscal_year=fy, fiscal_period=period, quarter=q,
                          category=category, company=issuer["name"], label=label, title=label,
                          source_url=url, listed_size=listed_size[1] if listed_size else "")
    if not items:
        raise ValueError("対象PDFがありません。静的な一覧、許可ホスト、抽出条件をご確認ください")
    return list(items.values())


def listing(issuer, raw:bytes, *, web=None, backfill=None) -> list[dict]:
    issuer = validate_company(issuer)
    kind = issuer["source"]["type"]
    if kind == "daiichi":
        return parse_listing(raw)
    if kind=="links" and issuer["source"].get("adapter")=="berkshire":
        if web is None:raise ValueError("中間ページの取得には通信設定が必要です")
        from overseas import berkshire
        return berkshire(issuer,raw,web,backfill)
    if kind == "links":
        if issuer["source"].get("adapter")=="nvidia":
            from nvidia_source import nvidia
            if web is None:raise ValueError("決算記事の取得には通信設定が必要です")
            return nvidia(issuer,raw,web,backfill)
        items=_static(issuer,raw)
        if issuer["issuer_id"]=="KR005930":
            for v in items:
                if v.get('quarter') and v.get('fiscal_year'):
                    v.update(title=f"Samsung Electronics {v['fiscal_year']} Q{v['quarter']} Consolidated Financial Statements",label='資料')
            from samsung_date import enrich
            return enrich(items,web)
        return items
    raise ValueError("local 設定ではサイトを巡回しません")
