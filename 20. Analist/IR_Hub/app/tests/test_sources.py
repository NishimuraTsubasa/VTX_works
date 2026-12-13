"""会社設定、年度表、社別の静的リンクの回帰試験。ネットワーク不要。"""
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.request import Request

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))
from issuers import load_companies, validate_company, add_company, make_web, listing
from source import SOURCE, OfficialOnly, checked_url, digest, parse_listing


LOCAL = {"code": "X1A", "name": "架空の会社", "source": {"type": "local"}}
WEB = dict(LOCAL, source={"type": "links", "url": "https://ir.example.org/earnings/",
                          "allowed_hosts": ["pdf.example.org"]})
CFG = {"timeout_seconds": 15, "request_interval_seconds": 1, "max_pdf_mb": 5}


class Companies(unittest.TestCase):
    def test_stable_issuer_defaults_and_changes(self):
        legacy = validate_company(LOCAL)
        self.assertEqual(legacy["issuer_id"], "JPX1A")
        self.assertEqual(legacy["industry"], "未分類")
        self.assertEqual(legacy["accounting"], "日本基準")
        renamed = validate_company(dict(legacy, name="変更後の会社", aliases=[legacy["name"]]))
        self.assertEqual(renamed["issuer_id"], legacy["issuer_id"])
        self.assertEqual(renamed["folder"], legacy["folder"])
        branch = validate_company(dict(LOCAL, issuer_id="us-abc_2", industry="情報・通信業", accounting="米国基準"))
        self.assertEqual((branch["issuer_id"], branch["industry"], branch["accounting"]),
                         ("US-ABC_2", "情報・通信業", "米国基準"))
        self.assertEqual(validate_company(dict(LOCAL, accounting="ifrs"))["accounting"], "IFRS")
        self.assertEqual(validate_company(dict(LOCAL, code="0007"))["issuer_id"], "JP0007")

    def test_duplicate_and_reserved_universe(self):
        with TemporaryDirectory() as tmp:
            registry = Path(tmp) / "companies.json"
            add_company(registry, LOCAL)
            before = registry.read_bytes()
            for changes in ({"issuer_id": "jpx1a"}, {"folder": "Universe"}, {"folder": "ＵＮＩＶＥＲＳＥ"}):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    add_company(registry, dict(LOCAL, code="TEST-B", **changes))
                self.assertEqual(before, registry.read_bytes())

    def test_invalid_investment_labels(self):
        for field in ("industry", "accounting", "issuer_id"):
            for value in (None, 1, "", " ", "x"*65, "=1+2", "＋売上", "@foo", "A\nB", "a*bc", "a?b"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    validate_company(dict(LOCAL, **{field: value}))
        with self.assertRaises(ValueError):
            validate_company(dict(LOCAL, issuer_id="JP 7203"))

    def test_documented_toyota_configuration(self):
        guide = (ROOT / "config/README.md").read_text(encoding="utf-8")
        snippets = [json.loads(s) for s in re.findall(r"```json\n(.+?)\n```", guide, re.S)]
        example = validate_company(snippets[0])
        self.assertFalse(example["enabled"])
        self.assertEqual((example["issuer_id"], example["industry"], example["accounting"]),
                         ("JP7203", "輸送用機器", "IFRS"))
        raw = """<li><a href="/pages/global_toyota/ir/financial-results/2027_2q_summary_jp.pdf">決算要旨</a></li>
        <li><a href="/pages/global_toyota/ir/financial-results/2027_2q_presentation_jp.pdf">決算報告</a></li>
        <li><a href="/pages/global_toyota/ir/financial-results/2026_4q_summary_jp.pdf">決算要旨</a></li>"""
        docs = listing(example, raw.encode("utf-8"))
        self.assertEqual([(r["fiscal_year"], r["quarter"], r["category"]) for r in docs],
                         [(2026, 2, "決算短信"), (2025, 4, "決算短信")])
        self.assertEqual(validate_company(dict(example, source=snippets[1]))["source"]["type"], "local")

    def test_registration_is_not_destructive(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "companies.json"
            added = add_company(path, dict(LOCAL, code="x1a"))
            self.assertEqual(added["code"], "X1A")
            self.assertEqual(added["folder"], "X1A_架空の会社")
            self.assertEqual(added["categories"], ["*"])
            self.assertEqual(load_companies(path), [added])
            before = path.read_bytes()
            for bad in [LOCAL, dict(LOCAL, code="NEW", folder="x1a_架空の会社")]:
                with self.assertRaises(ValueError):
                    add_company(path, bad)
                self.assertEqual(path.read_bytes(), before)
            add_company(path, dict(LOCAL, code="PRIVATE_B", enabled=False))
            self.assertFalse(load_companies(path)[1]["enabled"])

    def test_local_no_network(self):
        with self.assertRaises(ValueError):
            make_web(LOCAL, CFG)
        with self.assertRaises(ValueError):
            listing(LOCAL, b"")

    def test_folder_and_code(self):
        for name in ["..", "A/B", "A\\B", "X:", "NUL", "com1.log", "a.", "A ",
                     "a*b", "bad|folder", "Ａ／Ｂ", "ＬＰＴ９", "a"*65]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_company(dict(LOCAL, folder=name))
        for field, val in [
            ("code", 8750), ("code", "CON"), ("code", "../../temp"),
            ("code", "A/B"), ("enabled", 1), ("fiscal_end_month", 13),
            ("fiscal_end_month", True), ("aliases", "one"), ("categories", []),
        ]:
            with self.subTest(field=field, val=val), self.assertRaises(ValueError):
                validate_company(dict(LOCAL, **{field: val}))

    def test_bom_and_duplicate_keys(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"companies": [LOCAL]}), encoding="utf-8-sig")
            self.assertEqual(load_companies(path)[0]["code"], LOCAL["code"])
            path.write_text('{"companies":[],"companies":[]}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_companies(path)

    def test_site_constraints(self):
        for opts in [
            {"url": "http://other.example.org/"}, {"url": "https://a@other.example.org/"},
            {"url": "https://other.example.org:80/"}, {"url": "https://127.0.0.1/"},
            {"allowed_hosts": ["*.example.org"]}, {"allowed_hosts": ["abc.org:90"]},
            {"include_regex": "["}, {"metadata_regex": "(?P<bogus>.)"},
        ]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                validate_company(dict(WEB, source=dict(WEB["source"], **opts)))
        with self.assertRaises(ValueError):
            validate_company(dict(LOCAL, source={"type": "daiichi"}))

    def test_daiichi_preserves_grid_id(self):
        issuer = {"code": "8750", "name": "第一ライフグループ", "source": {"type": "daiichi"}}
        raw = """<h2>2027年3月期（2026年度）</h2><table class="table__matrix">
        <tr><th colspan="2"></th><th>第１四半期</th><th>第2四半期</th><th>第3四半期</th><th>第4四半期</th></tr>
        <tr><th rowspan="2">決算資料</th><th>Ａ社</th><td>－</td>
        <td><a href="a.pdf">説明要旨</a></td><td></td><td></td></tr>
        <tr><th>Ｂ社</th><td colspan="4"><a href="b.pdf">資料</a></td></tr>
        </table>""".encode()
        docs = listing(issuer, raw)
        self.assertEqual(docs, parse_listing(raw))
        self.assertEqual(len(docs), 2)
        self.assertEqual(docs[0]["document_id"], digest((SOURCE+"a.pdf").encode())[:20])
        self.assertEqual(docs[0]["fiscal_year"], 2026)
        self.assertEqual(docs[0]["quarter"], 2)
        self.assertIsNone(docs[1]["quarter"])
        self.assertEqual(docs[1]["company"], "B社")

    def test_per_company_redirects(self):
        web = make_web(WEB, CFG)
        self.assertEqual(web.check("a.pdf"), "https://ir.example.org/earnings/a.pdf")
        self.assertEqual(web.check("//pdf.example.org/a.pdf"), "https://pdf.example.org/a.pdf")
        for url in ["https://pdf.example.org.example.net/a.pdf", "http://pdf.example.org/a.pdf",
                    "https://pdf.example.org@ir.example.org/a.pdf", SOURCE]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                web.check(url)
        with self.assertRaises(ValueError):
            checked_url("https://ir.example.org/a.pdf")
        with self.assertRaises(ValueError):
            OfficialOnly(web.check).redirect_request(
                Request(WEB["source"]["url"]), None, 302, "", {}, "https://other.example.org/")

    def test_static_filter_and_skip_unknown_hosts(self):
        issuer = dict(WEB, source=dict(WEB["source"], include_regex="決算|説明会",
                                       exclude_regex="英文"))
        raw = """<ul><li>２０２７年３月期 第２四半期 <a href="q2.PDF?q=42#top">決算短信</a></li>
        <li><a href="q2.PDF?q=42">決算短信</a></li>
        <li><a href="https://pdf.example.org/a.pdf">FY2026 1Q 説明会</a></li>
        <li><a href="https://other.example.org/b.pdf">説明会</a></li>
        <li><a href="c.pdf">英文 決算短信</a></li><li><a href="d.html">決算</a></li></ul>"""
        found = listing(issuer, raw.encode())
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0]["source_url"], "https://ir.example.org/earnings/q2.PDF?q=42")
        self.assertEqual(found[0]["quarter"], 2)
        self.assertEqual(found[1]["quarter"], 1)
        self.assertEqual([x["fiscal_year"] for x in found], [2026, 2026])
        self.assertEqual([x["category"] for x in found], ["決算短信", "決算・経営説明会"])
        self.assertEqual(found[0]["company"], LOCAL["name"])

    def test_static_dates_and_url_groups(self):
        src = dict(WEB["source"], metadata_regex=r"/(?P<end_year>20[0-9]{2})/q(?P<q>[1-4])")
        issuer = dict(WEB, source=src, fiscal_end_month=12)
        docs = listing(issuer, """<a href="/2026/q4.pdf">期末</a>
            <a href="x.pdf">2026年12月期 中間決算</a>
            <a href="y.pdf">2026年3月期</a>
            <a href="z.pdf">2027/01/07 開示</a>""".encode())
        self.assertEqual([(x["fiscal_year"],x["quarter"]) for x in docs],
                         [(2026,4),(2026,2),(None,None),(None,None)])
        self.assertEqual(docs[1]["fiscal_period"],"2026年12月期")
        with self.assertRaises(ValueError):
            listing(issuer, b"<p>Maintenance</p>")


if __name__ == "__main__":
    unittest.main()
