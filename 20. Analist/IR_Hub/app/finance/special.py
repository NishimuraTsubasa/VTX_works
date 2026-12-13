"""原図と照合した企業別の開示指標を数値明細に追加する。金額は百万円で統一。"""
from decimal import Decimal, InvalidOperation


METRICS = [
    ['INS_ADJ_PROFIT', 'グループ修正利益', 'KPI', '期間', '保険', '会社定義のグループ修正利益（百万円）。'],
    ['INS_ADJ_ROE', '修正ROE', 'KPI', '期間', '保険', '会社定義の修正ROE（%）。上半期は年換算。'],
    ['INS_ESR', 'グループESR', 'KPI', '時点', '保険', '経済価値ベースのソルベンシー比率（%）。公表値を使用。'],
    ['INS_ELIGIBLE_CAPITAL', '適格資本', 'KPI', '時点', '保険', 'グループESRの分子となる適格資本（百万円）。'],
    ['INS_REQUIRED_CAPITAL', '所要資本', 'KPI', '時点', '保険', 'グループESRの分母となる所要資本（百万円）。'],
    ['INS_EMBEDDED_VALUE', 'グループEV（Embedded Value）', 'KPI', '時点', '保険', '保険のエンベディッド・バリュー（百万円）。事業価値のEnterprise Valueとは別の指標。'],
    ['INS_EV_ADJ_NET_ASSETS', '修正純資産相当額', 'KPI', '時点', '保険', 'グループEVのうち修正純資産相当額（百万円）。'],
    ['INS_EV_IN_FORCE', '保有契約価値相当額', 'KPI', '時点', '保険', 'グループEVのうち保有契約価値相当額（百万円）。'],
    ['INS_NEW_BUSINESS_VALUE', 'グループ新契約価値', 'KPI', '期間', '保険', 'グループの新契約価値（VNB、百万円）。Operating VNBと区別。'],
    ['INS_NEW_BUSINESS_MARGIN', '新契約マージン', 'KPI', '期間', '保険', '会社開示のグループ新契約マージン（%）。'],
    ['DPS', '1株当たり配当金', 'KPI', '期間', '保険', '年間の1株当たり配当金（円/株）。株式分割の反映状況を備考で確認。'],
]
_LABELS = {row[0]: row[1] for row in METRICS}
_SHA = '2934b6387a8c308944ceecb6e8d30688512b97fd51c33b0437b28c35329ac014'
_FY = '2027-03-31'
# 原票の掲載箇所を指定し、実績・予想・比較・目標値の混同を防ぐ。
# IDはこのPDFの照合用に限り、出力の明細キーには使用しない。
_SLOTS = (
    ('p04_01_001', 'INS_ADJ_PROFIT', 'グループ修正利益', '億円', '上半期'),
    ('p04_02_001', 'INS_ADJ_ROE', '修正ROE', '%', '上半期'),
    ('p05_01_002', 'INS_ESR', 'グループESR', '%', '時点'),
    ('p05_02_002', 'INS_ELIGIBLE_CAPITAL', '適格資本', '兆円', '時点'),
    ('p06_02_002', 'INS_REQUIRED_CAPITAL', '所要資本', '兆円', '時点'),
    ('p13_01_002', 'INS_EMBEDDED_VALUE', 'EV', '億円', '時点'),
    ('p13_01_005', 'INS_EV_ADJ_NET_ASSETS', '修正純資産相当額', '億円', '時点'),
    ('p13_01_008', 'INS_EV_IN_FORCE', '保有契約価値相当額', '億円', '時点'),
    ('p13_02_002', 'INS_NEW_BUSINESS_VALUE', 'グループ新契約価値', '億円', '上半期'),
    ('p13_02_005', 'INS_NEW_BUSINESS_MARGIN', '新契約マージン', '%', '上半期'),
    ('p04_01_003', 'INS_ADJ_PROFIT', 'グループ修正利益', '億円', '通期'),
    ('p08_01_013', 'INS_NEW_BUSINESS_VALUE', 'グループ新契約価値', '億円', '通期'),
    ('p09_02_059', 'DPS', '1株当たり配当金', '円/株', '通期'),
)
_PERIODS = {
    '時点': ('2026年9月末', '実績', 'H1_YTD', '', '2026-09-30', '実績'),
    '上半期': ('2027年3月期 上半期', '実績', 'H1_YTD', '2026-04-01', '2026-09-30', '実績'),
    '通期': ('2027年3月期', '見通し', 'FY', '2026-04-01', _FY, '会社予想'),
}
_SCALES = {'億円': 100, '兆円': 1_000_000}


def extract_rows(doc: dict, issuer: dict) -> list[list]:
    """対象PDF・発行会社・原図照合が揃った当期分のみ。条件外の数値は原資料側に残す。"""
    d = doc.get('document') or {}
    company = doc.get('issuer') or {}
    if (d.get('sha256') != _SHA or d.get('published_on') != '2026-11-27'
            or (doc.get('quality') or {}).get('profile_mode') != 'sha256_reviewed'
            or str(company.get('code')) != '8750' or str(issuer.get('code')) != '8750'
            or issuer.get('issuer_id') != 'JP8750' or not issuer.get('name')
            or company.get('issuer_id', 'JP8750') != 'JP8750'
            or issuer.get('accounting') != '日本基準' or issuer.get('fiscal_end_month') != 3):
        return []
    source = d.get('source_url') or 'local:' + _SHA
    title = d.get('presentation_title') or d.get('title')
    facts = {f['id']: f for f in doc.get('facts', []) if f.get('id')}
    rows = []
    for slot, key, label, raw_unit, kind in _SLOTS:
        period, basis, season, start, end, status = _PERIODS[kind]
        f = facts.get(slot, {})
        expected = dict(entity='第一ライフグループ', page=int(slot[1:3]), metric=label,
                        period=period, period_kind=kind, basis=basis, unit=raw_unit,
                        qualifier='年換算' if key == 'INS_ADJ_ROE' else '',
                        scenario='', comparison='', role='代表', value_match=True,
                        pixel_match=True, review_required=False)
        if any(f.get(k) != v for k, v in expected.items()):
            continue
        raw = str(f.get('raw'))
        try:
            val = Decimal(raw.replace(',', ''))
            if not val.is_finite() or val != Decimal(str(f.get('value'))):
                continue
        except InvalidOperation:
            continue
        unit = '百万円' if raw_unit in _SCALES else raw_unit
        currency = '該当なし' if unit == '%' else 'JPY'
        val *= _SCALES.get(raw_unit, 1)
        number = int(val) if val == val.to_integral_value() else float(val)
        note = '原表 ' + raw + raw_unit
        if f['qualifier']:
            note += '（' + f['qualifier'] + '）'
        if key == 'DPS':
            note += '（株式分割考慮後の年間配当予想）'
        rows.append([issuer['issuer_id'], str(issuer['code']), issuer['name'], key, _LABELS[key],
                     number, unit, currency, _FY, season, start, end, status, '連結', '全社',
                     issuer['accounting'], d['published_on'], '当初', '採用', label, title,
                     f['page'], source, note])
    return rows
