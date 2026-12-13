"""任意のオフライン検査。数値欄のみ英語Tesseractで画像から独立に読む。"""
import io,re,subprocess,os
from PIL import ImageOps,ImageStat,Image

def digit_ocr(im,box,size,exe):
    w,h=size
    tile=im.crop([round(n*r) for n,r in zip(box,(im.width/w,im.height/h)*2)]).convert('L')
    if tile.width<3 or tile.height<3 or tile.width>tile.height*28:return ''
    if ImageStat.Stat(tile).median[0]<148:tile=ImageOps.invert(tile)
    tile=ImageOps.autocontrast(tile,cutoff=1)
    tile=tile.resize((max(1,int(57*tile.width/tile.height)),57))
    pane=Image.new('L',(max(370,tile.width+40),84),255);pane.paste(tile,((pane.width-tile.width)//2,12))
    buf=io.BytesIO();pane.save(buf,format="PNG")
    res=subprocess.run([exe,'stdin','stdout','-l','eng','--psm','7','-c','tessedit_char_whitelist=0123456789.,+-'],
                       input=buf.getvalue(),capture_output=True,timeout=20,env=dict(os.environ,OMP_THREAD_LIMIT='1'))
    if res.returncode:raise RuntimeError(res.stderr.decode('utf-8','replace')[:100])
    return res.stdout.decode('utf-8','replace').strip()
