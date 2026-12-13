"""読み書き・同時起動の抑止。保存は同一フォルダ内の一時ファイルから置換する。"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib, json, os, uuid
from pathlib import Path

def now():
    return datetime.now(timezone(timedelta(hours=9))).isoformat(timespec='seconds')

def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def content(obj):
    return (json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf-8')

def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name('.'+uuid.uuid4().hex+'.tmp')
    try:
        with tmp.open('xb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)

def save(path,obj):
    write(path,content(obj))

def file_hash(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

@contextmanager
def lock(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'run.lock').open('a+b') as f:
        if not f.tell():f.write(b'1');f.flush()
        f.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as err:
            raise RuntimeError('同じ保存先で処理中です。少し待ってから再実行してください。') from err
        yield

def child(base,rel):
    p=(base/rel).resolve()
    if not p.is_relative_to(base.resolve()) or p==base.resolve():
        raise ValueError('保存先から外れるパスです')
    return p
