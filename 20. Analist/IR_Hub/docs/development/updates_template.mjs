/**
 * IR Hub の変更一覧用テンプレート。通常のPCでの収集は Python だけで動作する。
 * テンプレートを改造するときのみ、@oai/artifact-tool のある環境で実行する。
 * node updates_template.mjs <出力ディレクトリ> [確認したい生成済みxlsxのパス]
 * 第2引数があると整形済みのブックを開いて見本をレンダーする。元ファイルは変更しない。
 */
import fs from "node:fs/promises";
import path from "node:path";
import { FileBlob, SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const dir = path.resolve(process.argv[2] || ".");
await fs.mkdir(dir, {recursive: true});
const inspectPath = process.argv[3];
const wb = inspectPath ? await SpreadsheetFile.importXlsx(await FileBlob.load(inspectPath)) : Workbook.create();
const blue = "#233B50", slate = "#336B87";
const font = (color = blue, bold = false, size = 10) => ({name:"Helvetica Neue", bold, size, color});
const events = {
  names: ["会社名", "区分", "分析状況", "資料名", "原本", "旧版", "本文", "構造化", "出所", "ISIN", "対象期", "資料種別", "公表日", "検出日時 (JST)", "更新ID"],
  widths: [32, 11, 17, 47, 11, 11, 11, 12, 11, 20, 24, 24, 16, 24, 18],
  last: "P", dateLabel: "D", date: "E"
};
const pages = [
  {...events, name:"今回の更新", title:"新着・改訂資料", message:"「収集状況」で未取得の銘柄も確認できます。"},
  {...events, name:"更新履歴", title:"資料の更新記録", message:"改訂前の資料は「旧版」から開けます。"},
  {name:"収集状況", title:"銘柄別の取得結果", last:"H", dateLabel:"C", date:"D",
   names:["会社名","収集結果","理由・対応","新着","改訂","変更なし","ISIN"],
   widths:[32, 20, 74, 12, 12, 15, 20],
   message:"今回の処理結果です。未取得の資料については「理由・対応」をご確認ください。"}
];

if (!inspectPath) {
  for (const spec of pages) {
    const sh = wb.worksheets.add(spec.name), at = address => sh.getRange(address);
    const last = spec.last, e = last === "P";
    sh.showGridLines = false;
    sh.freezePanes.freezeRows(6);
    sh.tabColor = spec === pages[0] ? blue : spec === pages[1] ? slate : "#8CAFC0";
    at("A1:A8").format.columnWidth = 2.83203125;
    for (const [i, width] of spec.widths.entries()) {
      sh.getRangeByIndexes(0,i+1,8,1).format.columnWidth = width;
    }
    at("B2:"+last+"8").format = {font:font(), verticalAlignment:"center", horizontalAlignment:"left"};
    at("B2").values = [[spec.title]];
    at("B2").format.font = font(blue,true,14);
    at("B2:"+last+"2").format.rowHeight = 24;
    at("B2:"+last+"2").format.borders = {bottom:{style:"thin",color:"#88ADBF"}};
    at("B3").values = [[spec.name]];
    at("B3").format.font = font(slate,true);
    at(spec.dateLabel+"3").values = [["集計日時 (JST)"]];
    at(spec.dateLabel+"3").format.font = font("#526C7D");
    at(spec.dateLabel+"3").format.horizontalAlignment = "right";
    at(spec.date+"3").setNumberFormat("yyyy-mm-dd hh:mm:ss");
    at("B3:"+last+"3").format.rowHeight = 18;
    at("B4:"+last+"4").format.rowHeight = 6;
    at("B5").values = [["未集計"]];
    at("B5").format.font = font(blue,true);
    at(spec.date+"5").values = [[spec.message]];
    at(spec.date+"5").format.font = {...font("#526C7D"),italic:true};
    at("B5:"+last+"5").format.rowHeight = 20;
    at("B6:"+last+"6").values = [spec.names];
    at("B6:"+last+"6").format = {fill:blue,font:font("#FFFFFF",true),
      horizontalAlignment:"center",verticalAlignment:"center",
      borders:{insideVertical:{style:"thin",color:"#FFFFFF"}}};
    at("B6:"+last+"8").format.rowHeight = 14;
    at("B8:"+last+"8").format.fill = "#F0F5F7";
    for (const col of e ? ["B","E","L","M"] : ["B","C","D"]) {
      at(col+"7:"+col+"8").format.wrapText = true;
    }
    if (e) {
      at("C7:D8").format.horizontalAlignment = "center";
      at("F7:J8").format.font = {...font("#16628A"),underline:"single"};
      at("F7:J8").format.horizontalAlignment = "center";
      at("K7:K8").setNumberFormat("@");
      at("K7:K8").format.horizontalAlignment = "center";
      at("N7:N8").setNumberFormat("yyyy-mm-dd");
      at("O7:O8").setNumberFormat("yyyy-mm-dd hh:mm:ss");
      at("N7:O8").format.horizontalAlignment = "right";
      at("P7:P8").setNumberFormat("@");
      at("P7:P8").format.horizontalAlignment = "center";
      at("P7:P8").format.font = font("#576F7C");
      for (const [col,text] of [["C","改訂"],["D","要再分析"]]) {
        at(col+"7:"+col+"8").conditionalFormats.addCustom('='+col+'7="'+text+'"',{
          fill:"#FFF0DB",font:{bold:true,color:"#874710"}
        });
      }
    } else {
      at("C7:C8").format.horizontalAlignment = "center";
      at("E7:G8").format.horizontalAlignment = "right";
      at("E7:G8").setNumberFormat("#,##0");
      at("H7:H8").setNumberFormat("@");
      at("H7:H8").format.horizontalAlignment = "center";
      for (const text of ["一部未取得","要確認","エラー","失敗"]) {
        at("C7:C8").conditionalFormats.addCustom('=C7="'+text+'"',{
          fill:"#FDECE9",font:{bold:true,color:"#963E31"}
        });
      }
    }
  }
}
wb.recalculate();
for (const [i, spec] of pages.entries()) {
  const range = "A1:"+spec.last+"10";
  const preview = await wb.render({sheetName:spec.name,range,scale:1,format:"png"});
  await fs.writeFile(path.join(dir,"tab"+(i+1)+".png"),new Uint8Array(await preview.arrayBuffer()));
  const check = await wb.inspect({kind:"table",range:spec.name+"!"+range,include:"values,formulas",tableMaxRows:10,tableMaxCols:16});
  await fs.writeFile(path.join(dir,"tab"+(i+1)+".txt"),check.ndjson);
}
const errors = await wb.inspect({kind:"match",searchTerm:"#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!",
  options:{useRegex:true,maxResults:50},summary:"数式エラーの確認"});
console.log(errors.ndjson);
if (!inspectPath) {
  const x = await SpreadsheetFile.exportXlsx(wb);
  await x.save(path.join(dir, "updates_template.xlsx"));
}
