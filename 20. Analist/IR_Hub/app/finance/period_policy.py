"""SEC開示は実際の52・53週制の期間を使用する。従来のPDF取込は専用規則を維持。"""
from datetime import date
import re
import international

def sec(ident):
    return bool(re.fullmatch('SEC[0-9]{10}',ident))

def money(ident):
    return ('百万','USD') if sec(ident) else international.money(ident)

def check(row):
    if not sec(row[0]) or row[6:8]!=['百万','USD'] or row[15]!='US GAAP':
        return False
    ye,cut,pub=map(date.fromisoformat,(row[8],row[11],row[16]))
    days={'FY':365,'Q1_YTD':91,'H1_YTD':182,'Q3_YTD':273}.get(row[9])
    if days is None or cut>ye or pub<cut:return False
    if row[9]=='FY' and ye!=cut:return False
    if abs((ye-cut).days-(365-days))>22:return False
    if row[3] in international.BALANCE:return not row[10]
    return bool(row[10]) and abs((cut-date.fromisoformat(row[10])).days+1-days)<=20
