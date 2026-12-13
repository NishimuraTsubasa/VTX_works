@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "venv=app\.venv\Scripts\python.exe"
if not exist "%venv%" goto missing
"%venv%" -I -c "import sys" >nul 2>&1
if errorlevel 1 goto missing
"%venv%" -X utf8 app\text_main.py sync
set "rc=%errorlevel%"
if "%rc%"=="2" echo 未取得の資料や保留銘柄があります。処理済みの資料は閲覧できます。
if "%rc%"=="1" echo 処理エラーです。上のメッセージと docs\使い方.md を確認してください。
goto done
:missing
echo アプリ専用の Python を起動できません。最初に 01_setup.cmd を実行してください。
echo 見本の examples\Research\index.html はセットアップなしで開けます。
set "rc=1"
:done
pause
popd
exit /b %rc%
