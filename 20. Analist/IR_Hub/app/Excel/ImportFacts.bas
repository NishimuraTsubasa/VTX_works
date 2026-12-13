Attribute VB_Name = "modInvestFacts"
Option Explicit

' 受け側を別名で .xlsm として保存。この標準モジュールを取り込み、Alt+F8 から ImportFacts を実行。
' 信頼できる、閉じた .xlsx だけを選択。入力側のファイルや既存の明細行は上書きしない。
' Windows 版 Excel 用。通信や自動保存は行わない。前回の数値明細も含めて両側の列を検査する。
Private Const N_COL As Long = 24
Private Const MAX_IN As Long = 50000
Private Const MAX_TOTAL As Long = 200000
Private Const TAB_NAME As String = "数値明細"
Private Const TABLE_NAME As String = "tblFacts"

Private Type ImportStats
    nInput As Long
    nAdd As Long
    nSkip As Long
    nConflict As Long
    examples As String
End Type

Private Sub StopImport(ByVal reason As String)
    Err.Raise vbObjectError + 2301, "ImportFacts", reason
End Sub

Private Function FactsTable(ByVal book As Workbook) As ListObject
    Dim labels As Variant, t As ListObject, c As Long, marks As Variant
    labels = Split("企業ID,証券コード,企業名,指標ID,指標名,数値,単位,通貨,決算期末,期間区分,対象開始日,対象終了日," & _
                   "実績予想,集計範囲,セグメント,会計基準,公表日,版,採用区分,原文科目,資料名,PDF頁,出典URL,備考", ",")
    If book.Date1904 Then StopImport book.Name & " は1904年基準です。1900年基準のブックを使用してください。"
    On Error Resume Next
    Set t = book.Worksheets(TAB_NAME).ListObjects(TABLE_NAME)
    On Error GoTo 0
    If t Is Nothing Then StopImport book.Name & " に「数値明細」の tblFacts がありません。"
    If t.SourceType <> xlSrcRange Or t.ShowTotals Or Not t.ShowHeaders Then _
        StopImport book.Name & " は見出し付き、集計行なしの通常のテーブルにしてください。"
    If t.ListColumns.Count <> N_COL Then StopImport book.Name & " の列数が24列と異なります。"
    For c = 1 To N_COL
        If t.ListColumns(c).Name <> labels(c - 1) Then _
            StopImport book.Name & " の列 " & c & " は「" & labels(c - 1) & "」を指定してください。"
    Next c
    If Not t.DataBodyRange Is Nothing Then
        marks = t.DataBodyRange.HasFormula
        If IsNull(marks) Then StopImport book.Name & " の明細に数式が混在しています。値だけを使用してください。"
        If marks Then StopImport book.Name & " の明細に数式が含まれています。"
    End If
    Set FactsTable = t
End Function

Private Function ReadInput(ByVal path As String) As Workbook
    Dim openBook As Workbook, shortName As String
    If LCase$(Right$(path, 5)) <> ".xlsx" Then StopImport "取込元は .xlsx に限ります。"
    shortName = Mid$(path, InStrRev(path, Application.PathSeparator) + 1)
    For Each openBook In Application.Workbooks
        If StrComp(openBook.FullName, path, vbTextCompare) = 0 Or StrComp(openBook.Name, shortName, vbTextCompare) = 0 Then _
            StopImport openBook.Name & " を閉じてから再実行してください。"
    Next openBook
    Set ReadInput = Application.Workbooks.Open(Filename:=path, UpdateLinks:=0, ReadOnly:=True, _
        IgnoreReadOnlyRecommended:=True, AddToMru:=False, Notify:=False)
End Function

' 値と識別子を検査。長さ付き文字列を連結し、名称や備考の区切り記号による誤一致を防ぐ。
Private Function RowKeys(ByRef a As Variant, ByVal i As Long, ByVal whereAt As String, _
                         ByRef signature As String, ByRef key As String) As Boolean
    Dim c As Long, txt As String, part As String, anyValue As Boolean
    Dim missing As Long, v As Variant
    signature = vbNullString
    key = vbNullString
    For c = 1 To N_COL
        v = a(i, c)
        If IsError(v) Then StopImport whereAt & " の列 " & c & " がエラーです。"
        txt = CStr(v)
        If Len(Trim$(txt)) = 0 Then
            If c <> 11 And c <> 24 Then missing = c
        Else
            anyValue = True
            Select Case c
                Case 6, 9, 11, 12, 17, 22
                    If VarType(v) <> vbDouble Then StopImport whereAt & " の列 " & c & " を数値またはExcel日付で入力してください。"
                    If c <> 6 Then
                        If v <= 0 Or v <> Fix(v) Then StopImport whereAt & " の列 " & c & " の日付または頁が不正です。"
                        If c <> 22 And v > 2958465 Then StopImport whereAt & " の日付が範囲外です。"
                    End If
                Case Else
                    If Left$(LTrim$(txt), 1) = "=" Then StopImport whereAt & " の列 " & c & " の先頭に等号があります。"
                    a(i, c) = txt
            End Select
        End If
        part = CStr(Len(txt)) & ":" & txt
        signature = signature & part
        Select Case c
            Case 1, 4, 7 To 17
                key = key & part
        End Select
    Next c
    If Not anyValue Then Exit Function
    If missing > 0 Then StopImport whereAt & " の必須列 " & missing & " が空欄です。"
    If Len(Trim$(CStr(a(i, 11)))) > 0 Then
        If a(i, 11) > a(i, 12) Then StopImport whereAt & " の開始日が終了日より後です。"
    End If
    Select Case CStr(a(i, 19))
        Case "採用", "旧版", "要確認"
        Case Else
            StopImport whereAt & " の採用区分を 採用、旧版、要確認 のいずれかにしてください。"
    End Select
    RowKeys = True
End Function

' 採用キーは公表日を含む。別日の訂正は別の公表履歴として保持し、同日・同条件の異なる採用行は保留。
Private Sub ScanRows(ByVal t As ListObject, ByVal existing As Boolean, ByVal seen As Object, _
                     ByVal adopted As Object, ByRef pending As Variant, ByRef stats As ImportStats)
    Dim a As Variant, i As Long, c As Long, n As Long, first As Long, sourceName As String
    Dim whereAt As String, signature As String, key As String, selected As Boolean
    If t.DataBodyRange Is Nothing Then Exit Sub
    n = t.DataBodyRange.Rows.Count
    If existing Then
        If n > MAX_TOTAL Then StopImport "受け側の行数が20万行を超えます。"
    Else
        stats.nInput = stats.nInput + n
        If stats.nInput > MAX_IN Then StopImport "選択した取込元の合計が5万行を超えます。ファイルを分けてください。"
    End If
    a = t.DataBodyRange.Value2
    first = t.DataBodyRange.Row
    sourceName = t.Parent.Parent.Name
    For i = 1 To n
        whereAt = sourceName & " の " & (first + i - 1) & " 行目"
        If RowKeys(a, i, whereAt, signature, key) Then
            selected = (a(i, 19) = "採用")
            If seen.Exists(signature) And Not existing Then
                stats.nSkip = stats.nSkip + 1
            ElseIf selected And adopted.Exists(key) Then
                stats.nConflict = stats.nConflict + 1
                If stats.nConflict <= 3 Then
                    stats.examples = stats.examples & vbCrLf & Left$(whereAt, 90) & " ／ " & _
                        Left$(CStr(a(i, 1)) & " " & CStr(a(i, 4)), 60) & " ／ 公表日 " & _
                        Format$(CDate(a(i, 17)), "yyyy-mm-dd") & vbCrLf & "  既出　" & Left$(adopted(key), 90)
                End If
            Else
                seen(signature) = True
                If selected Then adopted.Add key, whereAt
                If Not existing Then
                    stats.nAdd = stats.nAdd + 1
                    For c = 1 To N_COL
                        pending(stats.nAdd, c) = a(i, c)
                    Next c
                End If
            End If
        End If
    Next i
End Sub

' 入力をすべて検査してから一括で追記。空き領域以外へは書き込まない。
Private Sub CommitRows(ByVal t As ListObject, ByRef pending As Variant, ByVal n As Long)
    Dim block As Variant, flags As Variant, i As Long, c As Long
    Dim target As Range, top As Range, other As ListObject, oldCount As Long
    Dim reason As String, restoreError As Boolean, ws As Worksheet
    If n = 0 Then Exit Sub
    oldCount = t.Range.Rows.Count
    Set top = t.Range.Cells(1, 1)
    If oldCount - 1 + n > MAX_TOTAL Then StopImport "取込後の明細が上限の20万行を超えます。"
    If top.Row + oldCount + n - 1 > t.Parent.Rows.Count Then StopImport "明細の下に空き行が不足しています。"
    Set target = top.Offset(oldCount, 0).Resize(n, N_COL)
    If Application.WorksheetFunction.CountA(target) <> 0 Then StopImport "明細の下に既存の値や数式があります。"
    flags = target.MergeCells
    If IsNull(flags) Then StopImport "追記先に結合セルがあります。"
    If flags Then StopImport "追記先に結合セルがあります。"
    For Each other In t.Parent.ListObjects
        If Not Application.Intersect(target, other.Range) Is Nothing Then StopImport "追記先に別のテーブルがあります。"
    Next other
    ReDim block(1 To n, 1 To N_COL)
    For i = 1 To n
        For c = 1 To N_COL
            block(i, c) = pending(i, c)
        Next c
    Next i
    On Error GoTo UndoWrite
    t.Resize top.Resize(oldCount + n, N_COL)
    For c = 1 To N_COL
        Select Case c
            Case 9, 11, 12, 17
                target.Columns(c).NumberFormat = "yyyy-mm-dd"
            Case 6, 22
                target.Columns(c).NumberFormat = "General"
            Case Else
                target.Columns(c).NumberFormat = "@"
        End Select
    Next c
    target.Value2 = block
    flags = target.HasFormula
    If IsNull(flags) Then StopImport "書き込み後に数式を検出しました。"
    If flags Then StopImport "書き込み後に数式を検出しました。"
    If Application.WorksheetFunction.Count(target.Columns(6)) <> n Then StopImport "追記した数値の件数が一致しません。"
    For Each ws In ThisWorkbook.Worksheets
        ws.Calculate
    Next ws
    Exit Sub
UndoWrite:
    reason = Err.Description
    On Error Resume Next
    Err.Clear
    If t.Range.Rows.Count > oldCount Then
        target.ClearContents
        If Err.Number <> 0 Then restoreError = True
        Err.Clear
        t.Resize top.Resize(oldCount, N_COL)
        If Err.Number <> 0 Then restoreError = True
    End If
    On Error GoTo 0
    If restoreError Then reason = reason & vbCrLf & "復旧に失敗しました。保存せずに閉じてください。"
    StopImport reason
End Sub

Public Sub ImportFacts()
    Dim files As Variant, item As Variant, pending As Variant, stats As ImportStats
    Dim dest As ListObject, src As Workbook, seen As Object, adopted As Object
    Dim prevCalc As XlCalculation, prevEvents As Boolean, prevScreen As Boolean
    Dim prevSecurity As Long, prevFill As Boolean, changed As Boolean
    Dim msg As String, icon As VbMsgBoxStyle
    On Error GoTo Failed
    If ThisWorkbook.ReadOnly Then StopImport "書き込み可能な .xlsm を開いてください。"
    Set dest = FactsTable(ThisWorkbook)
    If dest.Parent.ProtectContents Then StopImport "数値明細シートが保護されています。"
    files = Application.GetOpenFilename(FileFilter:="Excel (*.xlsx),*.xlsx", _
        Title:="信頼できる数値明細ファイルを選択（複数可）", MultiSelect:=True)
    If Not IsArray(files) Then Exit Sub
    prevCalc = Application.Calculation
    prevEvents = Application.EnableEvents
    prevScreen = Application.ScreenUpdating
    prevSecurity = Application.AutomationSecurity
    prevFill = Application.AutoCorrect.AutoFillFormulasInLists
    changed = True
    Application.ScreenUpdating = False
    Application.EnableEvents = False
    Application.AutomationSecurity = msoAutomationSecurityForceDisable
    Application.Calculation = xlCalculationManual
    Application.AutoCorrect.AutoFillFormulasInLists = False
    Set seen = CreateObject("Scripting.Dictionary")
    Set adopted = CreateObject("Scripting.Dictionary")
    ReDim pending(1 To MAX_IN, 1 To N_COL)
    ScanRows dest, True, seen, adopted, pending, stats
    For Each item In files
        Set src = ReadInput(CStr(item))
        If src.FileFormat <> xlOpenXMLWorkbook And src.FileFormat <> 61 Then StopImport "標準の .xlsx を指定してください。"
        If src.HasVBProject Or src.Connections.Count > 0 Then StopImport src.Name & " にマクロまたは外部接続があります。"
        If Not IsEmpty(src.LinkSources(xlExcelLinks)) Then StopImport src.Name & " に他ブックへのリンクがあります。"
        If Not IsEmpty(src.LinkSources(xlOLELinks)) Then StopImport src.Name & " にOLEリンクがあります。"
        ScanRows FactsTable(src), False, seen, adopted, pending, stats
        src.Close SaveChanges:=False
        Set src = Nothing
    Next item
    If stats.nConflict <> 0 Then
        StopImport "同じ採用条件の行が " & stats.nConflict & " 件競合しました。全件の追加を保留します。" & _
            vbCrLf & "数値、版、出典を確認し、採用行を1件にしてください。" & stats.examples
    End If
    CommitRows dest, pending, stats.nAdd
    msg = "追加 " & stats.nAdd & " 行、重複除外 " & stats.nSkip & " 行。" & vbCrLf & _
          "比較結果を確認し、必要に応じてブックを保存してください。"
    icon = vbInformation
    GoTo CleanUp
Failed:
    msg = "取込を中止しました。" & vbCrLf & Err.Description
    icon = vbExclamation
CleanUp:
    On Error Resume Next
    If Not src Is Nothing Then src.Close SaveChanges:=False
    If changed Then
        Application.AutoCorrect.AutoFillFormulasInLists = prevFill
        Application.Calculation = prevCalc
        Application.AutomationSecurity = prevSecurity
        Application.EnableEvents = prevEvents
        Application.ScreenUpdating = prevScreen
    End If
    On Error GoTo 0
    MsgBox msg, icon, "数値明細の追加"
End Sub
