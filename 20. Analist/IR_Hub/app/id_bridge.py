"""企業一覧のISIN形式検査。銘柄マスターや通信は持たない。"""
import unicodedata, re

def normalize_isin(value: str) -> str:
    """ISO 6166の文字種、長さ、チェックデジットを検査。銘柄の実在は別途照合。"""
    if not isinstance(value, str):
        raise ValueError('ISINは文字列で入力してください')
    key = ''.join(unicodedata.normalize('NFKC',value).upper().split())
    if not re.fullmatch('[A-Z]{2}[A-Z0-9]{9}[0-9]',key):
        raise ValueError('ISINは英字2桁から始まる12桁の英数字で入力してください')
    digits = ''.join(str(int(char,36)) for char in key)
    total = 0
    for n, char in enumerate(reversed(digits)):
        x = int(char) * (1 + n % 2)
        total += x if x < 10 else x - 9
    if total % 10:
        raise ValueError('ISINの検査数字が一致しません。入力を確認してください')
    return key
