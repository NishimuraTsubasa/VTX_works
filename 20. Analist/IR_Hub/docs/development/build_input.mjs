import {Workbook,SpreadsheetFile,FileBlob} from '@oai/artifact-tool'
import fs from 'node:fs/promises'
import {execFileSync} from 'node:child_process'
// 空の雛形を開発用の別フォルダに再生成する。通常の運用とPC移行には不要。
// node build_input.mjs 出力ディレクトリ 作業ディレクトリ
// @oai/artifact-tool、lxml と、任意で IRHUB_TOOLS に検証用スクリプトの場所を指定。
import path from 'node:path'
const outputDir=path.resolve(process.argv[2]||'template')+'/'
const stage=path.resolve(process.argv[3]||'preview')+'/'
const target=outputDir+'Companies.xlsx'
const tools=process.env.IRHUB_TOOLS && path.resolve(process.env.IRHUB_TOOLS)+'/'
const py=process.env.CODEX_PRIMARY_RUNTIME_PYTHON || 'python'
await fs.mkdir(outputDir,{recursive:true})
await fs.mkdir(stage,{recursive:true})
try { await fs.access(target); throw Error('既存の入力ブックを上書きできません。別の出力先を指定してください。') }
catch(e) { if(e.code!=='ENOENT') throw e }
const b=Workbook.create()
const c=b.worksheets.add('Companies'),guide=b.worksheets.add('記入例')
const v=(cell,value)=>cell.values=[[value]]
const ink='#233B50', muted='#336B87', blue='#0057A0', body='#263C49', teal='#056565'
const font=(color=body,bold=false,size=10)=>({name:'Helvetica Neue',size,color,bold})
const col=i=>String.fromCharCode(65+i)
const inputHeader=['ISIN','Name','Results_URL','IR_URL','Website','Approved','Code']
const header=c.getRange('A1:G1');header.values=[inputHeader]
header.format.font=font(ink,true);header.format.fill='#F2F2F2';header.format.rowHeight=20
header.format.verticalAlignment='center';header.format.horizontalAlignment='center'
header.format.borders={bottom:{style:'thin',color:muted}}
c.showGridLines=true;c.tabColor=muted
;[19,31,40,32,28,15,12].forEach((w,i)=>{
 const key=col(i); c.getRange(key+':'+key).format.columnWidth=w
})
const spare=c.getRange('A2:G2')
spare.format.font=font(blue);spare.setNumberFormat('@');spare.format.horizontalAlignment='left';spare.format.verticalAlignment='center'
spare.format.rowHeight=14
c.dataValidations.add({range:'F2:F1048576',rule:{type:'list',values:['yes','no']}})
c.freezePanes.freezeRows(1);c.freezePanes.freezeColumns(1)
const g=a=>guide.getRange(a)
guide.showGridLines=false;guide.tabColor='#7D9CAE'
;[2.83203125,24,60,72].forEach((w,i)=>g(col(i)+':'+col(i)).format.columnWidth=w)
const whole=g('B2:D23');whole.format.font=font();whole.format.verticalAlignment='center';whole.format.rowHeight=14
v(g('B2'),'決算資料の収集設定')
g('B2').format.font=font(ink,true,14);g('B2:D2').format.rowHeight=25;g('B2:D2').format.borders={bottom:{style:'thin',color:muted}}
v(g('B3'),'記入例');g('B3').format.font=font(teal,true)
v(g('C3'),'収集対象は input/Companies.xlsx の「Companies」シートに入力した銘柄だけです。')
function bar(row,labels){
 const h=g('B'+row+':D'+row); h.values=[labels];h.format.font=font(ink,true);h.format.fill='#F2F2F2';h.format.rowHeight=14;h.format.horizontalAlignment='center'
 v(g('A'+row),'x');g('A'+row).format.font=font('#B3BFBF')
}
function block(row,rows){
 const last=row+rows.length-1
 g('B'+row+':D'+last).values=rows;g('B'+row+':B'+last).format.font=font(teal,true)
 g('C'+row+':C'+last).format.font=font(blue)
}
const url='https://www.daiichilife-group.com/investor/library/download/'
bar(5,['Companies の列','第一ライフグループの記入例','入力方法'])
block(6,[
 ['A   ISIN','JP3476480003','必須。英数字 12 文字の ISIN を重複なく入力します。'],
 ['B   Name','株式会社第一ライフグループ','正式な会社名を入力します。登録済みの会社名を使う場合は省略できます。'],
 ['C   Results_URL',url,'決算資料の一覧です。入力した URL の中で最優先します。'],
 ['D   IR_URL','空欄','決算資料の一覧が不明な場合に、公式の IR ページを指定します。'],
 ['E   Website','空欄','C 列と D 列を指定しない場合に、企業の公式サイトを使用します。'],
 ['F   Approved','no','公式サイトと利用条件を確認し、取得を認める場合に yes を選びます。'],
 ['G   Code','8750','現地の証券コードです。先頭のゼロを残して入力します。']
])
g('C8').format.font={...font(blue),underline:'single'}
g('C9:C10').format.font=font('#697880')
v(g('C13'),'このシートは入力例です。実際の銘柄は「Companies」の 2 行目から、1 行に 1 銘柄ずつ値で入力してください。')
g('C13').format.font={...font(muted),italic:true}
bar(15,['目的','操作','確認すること'])
block(16,[
 ['銘柄の登録','A 列に ISIN、B 列に会社名を入力','一覧にない会社は C 列に公式の決算資料一覧の URL も入力します。'],
 ['PDF の自動取得','F 列で yes を選び、保存して Excel を閉じる','空欄または no の銘柄は PDF を取得しません。'],
 ['取得候補の確認','03_menu.cmd で 6 を選択','収集前に対象の企業や資料の候補を確認できます。'],
 ['収集の実行','02_run.cmd を起動','決算資料の本文を収集し、新着と改訂の一覧を Excel に出力します。'],
 ['定期実行','03_menu.cmd で 7 を選択','既定は毎週月曜日の午前 10 時です。設定を確認し、タスクを登録します。'],
 ['手元の PDF の取込','03_menu.cmd で 2 を選択','登録した銘柄の PDF を取り込めます。'],
 ['本文の閲覧','03_menu.cmd で 3 を選択','会社やテーマで絞り込み、原本を確認できます。']
])
g('C16:C22').format.font=font(body)
b.recalculate()
const opts={kind:'table',include:'values,formulas',tableMaxRows:25,tableMaxCols:7,maxChars:8500}
for(const range of ['Companies!A1:G2','記入例!B2:D22']){
 const chk=await b.inspect({...opts,range});await fs.writeFile(stage+range.split('!')[0]+'.ndjson',chk.ndjson)
}
console.log((await b.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!',options:{useRegex:true,maxResults:100}})).ndjson)
await (await SpreadsheetFile.exportXlsx(b)).save(target)
const roles=['--middle','--print-input','Companies','--print-output','記入例']
if(tools)execFileSync(py,[tools+'set_default_font.py',target,...roles],{stdio:'inherit'})
// Use the native default column style for text IDs throughout Excel and native URL relationship.
const repair=String.raw`
from lxml import etree as E
from zipfile import ZipFile, ZIP_DEFLATED
from pathlib import Path
import sys
saved,url=Path(sys.argv[1]),sys.argv[2]
temp=saved.with_suffix('.tmp')
x='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
pr='http://schemas.openxmlformats.org/package/2006/relationships'
r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
xml=lambda t:E.tostring(t,encoding='utf-8',xml_declaration=True)
with ZipFile(saved) as src,ZipFile(temp,'w',ZIP_DEFLATED) as dst:
    for n in src.namelist():
        data=src.read(n)
        if n=='xl/worksheets/sheet1.xml':
            ws=E.fromstring(data)
            rows=ws.find(x+'sheetData')
            print('native rows',len(rows),len(rows[1]),'pane',ws.find('.//'+x+'pane').attrib)
            assert not any(c.find(x+'v') is not None for c in rows[1])
            for cell in ws.find(x+'cols'):
                if int(cell.get('min'))<=7:cell.set('style',rows[1][int(cell.get('min'))-1].get('s'))
            rows.remove(rows[1]);data=xml(ws)
        elif n=='xl/worksheets/sheet2.xml':
            ws=E.fromstring(data)
            h=E.Element(x+'hyperlinks')
            E.SubElement(h,x+'hyperlink',ref='C8',attrib={'{'+r+'}id':'rId1'})
            ws.find(x+'sheetData').addnext(h)
            rels=E.Element('{'+pr+'}Relationships',nsmap={None:pr})
            E.SubElement(rels,'{'+pr+'}Relationship',Id='rId1',Type=r+'/hyperlink',Target=url,TargetMode='External')
            dst.writestr('xl/worksheets/_rels/sheet2.xml.rels',xml(rels))
            data=xml(ws)
        dst.writestr(n,data)
temp.replace(saved)
`
execFileSync(py,['-c',repair,target,url],{stdio:'inherit'})
if(tools){
execFileSync(py,[tools+'check_style.py',target,...roles,'--title','記入例!B2:D2','--gutter','記入例!A','--neutral-header','Companies!A1:G1','--neutral-header','記入例!B5:D5','--neutral-header','記入例!B15:D15'],{stdio:'inherit'})
execFileSync(py,[tools+'check_formulas.py',target],{stdio:'inherit'})
execFileSync(py,[tools+'check_worksheet_order.py',target],{stdio:'inherit'})
}
const reopened=await SpreadsheetFile.importXlsx(await FileBlob.load(target))
for(const [sheetName,range,filename] of [['Companies','A1:G5','input.png'],['記入例','A1:D23','guide.png']]){
 const png=await reopened.render({sheetName,range,format:'png',scale:1})
 await fs.writeFile(stage+filename,new Uint8Array(await png.arrayBuffer()))
}
const test=reopened.worksheets.getItem('Companies')
test.getRange('A2:G3').values=[['JP3476480003','株式会社第一ライフグループ',url,null,null,'no','8750'],['KR7005930003',null,null,null,null,null,'005930']]
reopened.recalculate();await (await SpreadsheetFile.exportXlsx(reopened)).save(stage+'parser-test.xlsx')
