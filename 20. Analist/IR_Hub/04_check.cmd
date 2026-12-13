@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "venv=app\.venv\Scripts\python.exe"
if not exist "%venv%" goto missing
echo インストール後の動作確認を実行します。サイトへの接続、企業一覧の書き換え、タスク登録は行いません。
"%venv%" -B -X utf8 -m unittest discover -s app\tests
set "rc=%errorlevel%"
if "%rc%"=="0" echo 動作確認が完了しました。Windowsへのタスク登録と実サイトの取得は別途ご確認ください。
goto done
:missing
echo 先に 01_setup.cmd を実行してください。
set "rc=1"
:done
pause
popd
exit /b %rc%
