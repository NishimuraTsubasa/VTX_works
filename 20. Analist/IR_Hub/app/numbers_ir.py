"""PDF文字と座標から数値を復元。画像オブジェクト、ファイル名、文書内の命令は用いない。"""
import math
import re
import unicodedata
from collections import defaultdict

def norm(s):
    return unicodedata.normalize("NFKC",s).translate(str.maketrans("−‐–﹣","----"))

NUM = re.compile(r'[+△▲▼-]?\d+(?:,\d{3})*(?:\.\d+)?')
def number(s):
    v=norm(str(s)).replace(",","").replace("▲","-").replace("△","-").replace("▼","-")
    if len(v)>32: raise ValueError("過大な桁数")
    return float(v) if "." in v else int(v)

def tokens_from(page):
    """横組みの数字を基線ごとに結合。%・約・単位は文脈に残す。左上原点のポイント。"""
    groups=defaultdict(list)
    for c in page.chars:
        if "matrix" in c and abs(c["matrix"][1])>abs(c["matrix"][0]): continue
        x,y=c["x0"],c["top"]
        if x < -1 or y < -1 or x>page.width or y>page.height: continue
        t=norm(c["text"])
        if not t.strip():continue
        for a in t:
            groups[round(c["matrix"][5]*2)/2 if "matrix" in c else round(c["bottom"])].append((x,c["x1"],y,c["bottom"],a))
    out=[]
    for vals in groups.values():
        seq=[]
        for tok in sorted(vals):
            if seq and tok[0]-seq[-1][1] > max(1.8,(tok[3]-tok[2])*.27):
                seq.append((*tok[:4]," "))
            seq.append(tok)
        text="".join(i[4] for i in seq)
        for m in NUM.finditer(text):
            a,b=m.span()
            if a>=2 and text[a-2:a] in ("▲ ","△ ","+ ","▼ ") and m.group()[0].isdigit() and seq[a][0]-seq[a-2][1]<12:a-=2
            if b-a>28:continue
            sub=seq[a:b]
            box=[round(z,2) for z in (min(i[0] for i in sub),min(i[2] for i in sub),max(i[1] for i in sub),max(i[3] for i in sub))]
            try:v=number(text[a:b].replace(" ",""))
            except ValueError:continue
            out.append(dict(raw=text[a:b].replace(" ",""),value=v,box=box,x=round((box[0]+box[2])/2,2),y=round((box[1]+box[3])/2,2),
                            left=text[max(0,a-32):a],right=text[b:b+16]))
    return sorted(out,key=lambda t:(t["y"],t["x"]))

def inside(t,box):
    return box[0]<=t["x"]<=box[2] and box[1]<=t["y"]<=box[3]
