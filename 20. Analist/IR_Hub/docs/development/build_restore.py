"""Generate an offline restoration manual from a clean release, or verify it."""
from __future__ import annotations
import argparse
import base64
import hashlib
import inspect
import json
from pathlib import Path
import re


def restore(manual, destination=None):
    """書き出しを始める前に全文とファイル別の照合を済ませる。"""
    import base64
    import hashlib
    import json
    import os
    from pathlib import Path, PurePosixPath, PureWindowsPath
    import re

    def require(condition, reason):
        if not condition:
            raise ValueError(reason)

    doc = Path(manual).read_text(encoding="utf-8-sig")
    match = re.search(r"(?m)^IR_HUB_DOC_CHECKSUM = '([a-f0-9]{64})'$", doc)
    require(match, "復元用の検査値を見つけられません。元の .md を指定してください。")
    check = doc[:match.start(1)] + "0" * 64 + doc[match.end(1):]
    digest = lambda b: hashlib.sha256(b).hexdigest()
    require(digest(check.encode("utf-8")) == match[1], "Markdownに変更や欠落があります。未編集の .md を使ってください。")
    mark = "\n<!-- IRHUB9_PAYLOAD_V1 -->\n" + chr(96) * 3 + "json\n"
    pos = doc.index(mark) + len(mark)
    end = doc.index("\n" + chr(96) * 3 + "\n", pos)
    manifest = json.loads(doc[pos:end])
    pos = end + 5
    require(manifest["format"] == "IRHub9.files.1", "復元形式が異なります。")
    parts = {}
    dirs = set()
    seen = set()

    def validate(name):
        p = PurePosixPath(name)
        require(name and p.parts and name == p.as_posix() and not p.is_absolute(), "不正な相対パス")
        require(not PureWindowsPath(name).anchor, "ドライブやルートは指定できません。")
        for segment in p.parts:
            require(segment not in (".", "..") and segment[-1] not in " ."
                    and not re.search(r'[<>:"\\|?*\x00-\x1f]', segment)
                    and not re.match(r"(?i)^(?:CON|PRN|AUX|CLOCK\$|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]) *(?:\.|$)", segment),
                    "使用できないパスです　" + name)
        require(name.casefold() not in seen, "重複パスです　" + name)
        seen.add(name.casefold())
        require(p.parent == PurePosixPath(".") or p.parent.as_posix() in dirs, "親フォルダがありません　" + name)

    for name in manifest["directories"]:
        validate(name)
        dirs.add(name)
    for f in manifest["files"]:
        name = f["path"]
        validate(name)
        require(type(f["fence"]) is int and 3 <= f["fence"] <= len(doc), "区切りの指定が不正です。")
        fence = chr(96) * f["fence"]
        prefix = "\n### " + chr(96) + name + chr(96) + "\n\n" + fence + f["language"] + "\n"
        require(doc.startswith(prefix, pos), "開始位置が不正です　" + name)
        pos += len(prefix)
        n = f["characters"]
        require(type(n) is int and 0 <= n <= len(doc) - pos, "サイズを確認してください。")
        data = doc[pos:pos+n]
        pos += n
        suffix = ("" if data.endswith("\n") else "\n") + fence + "\n"
        require(doc.startswith(suffix, pos), "終端が不正です　" + name)
        pos += len(suffix)
        kind = f["encoding"]
        if kind == "base64":
            raw = base64.b64decode(data.replace("\n", ""), validate=True)
        else:
            breaks = {"L": "\n", "W": "\r\n", "R": "\r"}
            if kind == "mixed":
                sequence = f["newlines"]
                require(data.count("\n") == len(sequence), "改行数が不正です。")
                fields = data.split("\n")
                data = "".join(s + breaks[t] for s, t in zip(fields, sequence)) + fields[-1]
            else:
                data = data.replace("\n", breaks[kind])
            raw = data.encode("utf-8")
        require(len(raw) == f["bytes"] and digest(raw) == f["sha256"], "内容が一致しません　" + name)
        parts[name] = raw
    require(pos == len(doc), "末尾に想定外の内容があります。")
    self_name = "docs/IR_Hub_v9_Restore.md"
    validate(self_name)
    parts[self_name] = doc.encode("utf-8")
    print(f"照合済み　{len(parts)-1} ファイル、{len(dirs)} フォルダ。復元用Markdownも保存対象です。")
    if destination is None:
        return
    root = Path(destination).absolute()
    require(not os.path.lexists(root), "復元先が既に存在します。別の新しいフォルダ名を指定してください。")
    root.mkdir(mode=0o700)
    root = root.resolve(strict=True)
    for name in [*manifest["directories"], *parts]:
        target = root / name
        require(target.parent.resolve(strict=True) == target.parent and target.is_relative_to(root),
                "復元先の外を参照するパスを検出しました。")
        if name in dirs:
            target.mkdir()
        else:
            with target.open("xb") as handle:
                handle.write(parts[name])
            require(digest(target.read_bytes()) == digest(parts[name]), "保存後の照合に失敗しました　" + name)
    print("復元完了　" + str(root))
    print("docs/移行手順.md を確認してください。セットアップやタスク登録は実行していません。")


def extract_cli():
    import argparse
    import sys
    p = argparse.ArgumentParser(description="IR Hub 9 の復元と検査")
    p.add_argument("manual", nargs="?", default="IR_Hub_v9_Restore.md")
    p.add_argument("--out", default="IR_Hub_v9", help="未作成の復元先フォルダ")
    p.add_argument("--check", action="store_true", help="検査のみ")
    args = p.parse_args()
    try:
        restore(args.manual, None if args.check else args.out)
    except Exception as exc:
        sys.exit("復元を停止しました　" + str(exc))


SELF = "docs/IR_Hub_v9_Restore.md"
START = "# IRHUB9_EXTRACT_START"
STOP = "# IRHUB9_EXTRACT_END"
LANGS = {
    ".py":"python",".cmd":"bat",".bat":"bat",".ps1":"powershell",".json":"json",
    ".txt":"text",".md":"markdown",".xml":"xml",".htm":"html",".html":"html",
    ".js":"javascript",".mjs":"javascript",".css":"css",".ini":"ini",".sh":"bash",
    ".yaml":"yaml",".yml":"yaml",".toml":"toml",".bas":"vb",".svg":"xml"
}
BINARY = {".xlsx",".zip",".pdf",".png",".jpg",".jpeg",".gz",".ico",".gif",".xlsm",".7z"}


def record(path, rel):
    raw = path.read_bytes()
    info = dict(path=rel, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    text = None
    if path.suffix.lower() not in BINARY:
        try:
            val = raw.decode("utf-8")
            if not re.search(r"[\x00-\x08\x0b\x0e-\x1f]", val):
                text = val
        except UnicodeDecodeError:
            pass
    if text is None:
        info.update(encoding="base64", language="text")
        data = base64.b64encode(raw).decode("ascii")
        body = "\n".join(data[i:i+100] for i in range(0,len(data),100))
    else:
        tags = {"\r\n":"W","\n":"L","\r":"R"}
        sequence = "".join(tags[ch] for ch in re.findall(r"\r\n|\r|\n",text))
        if not sequence or len(set(sequence)) == 1:
            info["encoding"] = sequence[:1] or "L"
        else:
            info.update(encoding="mixed", newlines=sequence)
        info["language"] = LANGS.get(path.suffix.lower(),"text")
        body = text.replace("\r\n","\n").replace("\r","\n")
    fence = max([3] + [len(m[0])+1 for m in re.finditer(chr(96)+"+",body)])
    info.update(fence=fence, characters=len(body))
    tick = chr(96)
    pre = "\n### " + tick + rel + tick + "\n\n" + tick*fence + info["language"] + "\n"
    post = ("" if body.endswith("\n") else "\n") + tick*fence + "\n"
    return info, pre + body + post


def create(folder, out):
    folder=folder.resolve(strict=True)
    out=out.resolve()
    if not folder.is_dir() or (out.is_relative_to(folder) and out.relative_to(folder).as_posix()!=SELF):
        raise ValueError("出力は配布元の外か docs/IR_Hub_v9_Restore.md にします。")
    dirs=[]
    files=[]
    chunks=[]
    for p in sorted(folder.rglob("*"),key=lambda x:x.relative_to(folder).as_posix()):
        rel=p.relative_to(folder).as_posix()
        if rel==SELF:
            continue
        if p.is_symlink() or getattr(p,"is_junction",lambda:False)():
            raise ValueError("リンクを配布用フォルダから外してください　"+rel)
        if p.name in {"__pycache__",".venv",".git"} or p.suffix in {".pyc",".pyo"}:
            raise ValueError("作業用ファイルを配布用フォルダから外してください　"+rel)
        if p.is_dir():
            dirs.append(rel)
            continue
        if not p.is_file():
            raise ValueError("通常のファイルではありません　"+rel)
        info,payload=record(p,rel)
        files.append(info)
        chunks.append(payload)
    guide=(folder/"docs"/"移行手順.md").read_text(encoding="utf-8-sig").strip()
    manifest=dict(format="IRHub9.files.1",directories=dirs,files=files)
    packed=json.dumps(manifest,ensure_ascii=False,indent=2)
    t=chr(96)*3
    placeholder="IR_HUB_DOC_CHECKSUM = '" + "0"*64 + "'"
    script="\n".join([START,placeholder,"",inspect.getsource(restore),"",inspect.getsource(extract_cli),"",'if __name__ == "__main__":','    extract_cli()',STOP])
    compile(script,"restore_ir_hub.py","exec")
    command='''py -3.12 -I -X utf8 -c "from pathlib import Path; s=Path('IR_Hub_v9_Restore.md').read_text(encoding='utf-8-sig'); a=s.index('\\n# IRHUB9_EXTRACT_START\\n'); b=s.index('\\n# IRHUB9_EXTRACT_END\\n',a); open('restore_ir_hub.py','x',encoding='utf-8').write(s[a:b])"'''
    intro=f"""# IR Hub v9　別PC用の復元手順と全ソース

このファイルだけで配布時の {len(files)} ファイルと {len(dirs)} フォルダを復元できます。復元時にこの文書自身も §docs/IR_Hub_v9_Restore.md§ に入ります。**ZIPが手元にある場合は、展開後に §docs/移行手順.md§ を開いてください。以下の復元操作は不要です。**

配布後に登録した銘柄、取得資料、処理履歴、個別設定は別途引き継ぎます。新しいPCではPythonと依存パッケージを用意し、定期実行を使う場合はタスクを登録し直します。ファイルの復元はPython標準ライブラリだけで動き、通信は発生しません。

## 別のPCのChatGPTに渡す依頼文

このMarkdownをファイルのまま添付し、次のように依頼してください。チャット本文への全文貼り付けや、プレビューからのコピーでは末尾が欠けることがあります。

> 添付したMarkdownをローカルファイルとして最後まで読み、復元用Pythonコードを確認してください。元ファイルを保持し、新しい作業場所で下記の手順を実行し、空フォルダとMarkdown自身を含む IR_Hub_v9 を復元してください。検査が失敗した場合は推測で補わず、欠落を報告してください。復元したフォルダ全体をZIPにして渡してください。自動巡回、タスク登録、他のPCの設定の変更は行わず、セットアップと引き継ぎの手順も案内してください。

## Markdownだけがある場合の復元

1. 受け取った §IR_Hub_v9_Restore.md§ を新しい作業フォルダに置きます。Windowsでそのフォルダを開き、アドレス欄に §cmd§ と入れてEnterを押します。以下はPython 3.12の例です。
2. 入手元と下の復元用コードを確認し、次の3行を上から1行ずつ実行します。最初の行はコードを新しいファイルに取り出します。2行目は検査だけを行います。3行目は再検査後に復元します。手動で取り出す場合、下のPythonコードブロックだけをUTF-8で §restore_ir_hub.py§ として保存し、2行目から始めます。

{t}bat
{command}
py -3.12 -I -X utf8 restore_ir_hub.py IR_Hub_v9_Restore.md --check
py -3.12 -I -X utf8 restore_ir_hub.py IR_Hub_v9_Restore.md
{t}

3. 「復元完了」と出たら §IR_Hub_v9/docs/移行手順.md§ に従います。復元先や取り出し先が既にある場合は上書きしません。新しい作業場所を使用してください。新しい復元先を指定する場合は3行目の末尾に §--out IR_Hub_v9_copy§ を加えます。

ファイル名を変更した場合は上記の入力名に戻してください。配布元の内容を検査するため、本文は編集しないでください。改行がLFとCRLFの間で変換されても復元できます。SHA-256で内容の破損を検出します。発行者の認証機能はありません。

## 復元用Pythonコード

{t}python
{script}
{t}

---

{guide}

---

## 配布内容の一覧と復元用データ

フォルダ名、相対パス、元のバイト数、SHA-256、復元用の文字数と改行形式を記録しています。L はLF、W はCRLF、R はCRを示します。ソースコードはテキスト、ExcelやPDFはBase64で格納しています。ファイルの編集は復元後に行ってください。
""".replace("§",chr(96))
    doc = intro+"\n<!-- IRHUB9_PAYLOAD_V1 -->\n"+t+"json\n"+packed+"\n"+t+"\n"+"".join(chunks)
    checksum=hashlib.sha256(doc.encode("utf-8")).hexdigest()
    doc=doc.replace(placeholder,placeholder.replace("0"*64,checksum),1)
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_bytes(doc.encode("utf-8"))
    restore(out)
    print(out,out.stat().st_size,"bytes")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description="IR Hub v9 単一Markdownの作成または照合")
    parser.add_argument("--verify",type=Path)
    parser.add_argument("folder",nargs="?",type=Path)
    parser.add_argument("output",nargs="?",type=Path)
    args=parser.parse_args()
    if args.verify and not args.folder and not args.output:
        restore(args.verify)
    elif args.folder and args.output and not args.verify:
        create(args.folder,args.output)
    else:
        parser.error("build_restore.py <folder> <out.md> または build_restore.py --verify <out.md>")

