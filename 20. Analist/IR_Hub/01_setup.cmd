@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
set "PYLAUNCHER_DRYRUN="
set "venv=app\.venv\Scripts\python.exe"
set "base="
set "tag="
set "probe=import sys,sysconfig,importlib.util as u; p=sysconfig.get_platform(); print(sys.executable, sys.version.split()[0], p); sys.exit(0 if sys.implementation.name=='cpython' and (3,11) <= sys.version_info < (3,15) and p=='win-amd64' and all(u.find_spec(m) for m in ('venv','ensurepip')) else 2)"
echo [1/3] Python を確認しています。推奨は Python 3.12 の Windows x64 版です。
set "candidate=%~1"
if defined candidate goto supplied
set "candidate=%venv%"
call :probe
if defined base goto install

rem The Python Install Manager and legacy launcher both support version selectors.
for /f "delims=" %%P in ('where.exe "$PATH:py.exe" 2^>nul') do (
    set "candidate=%%P"
    for %%V in (3.12 3.13 3.14 3.11) do (
        set "tag=-%%V"
        call :probe
        if defined base goto create
    )
)
set "tag="
for /f "delims=" %%P in ('where.exe "$PATH:python.exe" "$PATH:python3.exe" 2^>nul') do (
    set "candidate=%%P"
    call :probe
    if defined base goto create
)

rem Read only the standard CPython install keys, including per-user installations.
for %%V in (3.12 3.13 3.14 3.11) do (
    for %%K in (HKCU HKLM) do (
        for /f "tokens=1,2,*" %%A in ('reg.exe query "%%K\Software\Python\PythonCore\%%V\InstallPath" /reg:64 2^>nul') do (
            if /i "%%B"=="REG_SZ" (
                set "candidate=%%C"
                call :probe
                if defined base goto create
            )
        )
    )
)
for %%V in (312 313 314 311) do (
    for %%P in ("%LOCALAPPDATA%\Programs\Python\Python%%V" "%ProgramFiles%\Python%%V" "%ProgramW6432%\Python%%V" "%SystemDrive%\Python%%V") do (
        set "candidate=%%~P\python.exe"
        call :probe
        if defined base goto create
    )
)
for %%V in (3.12 3.13 3.14 3.11) do (
    set "candidate=%LOCALAPPDATA%\Python\pythoncore-%%V-64\python.exe"
    call :probe
    if defined base goto create
)
echo.
echo 起動できる環境を自動検出できませんでした。Python がインストール済みでも、登録先によっては検出できません。
echo 対象は CPython 3.11～3.14 の Windows x64 版で、venv と ensurepip が必要です。
echo インストール済みの場合は、信頼できる python.exe のフルパスを入力してください。
echo 例　C:\Program Files\Python312\python.exe
set "candidate="
set /p "candidate=フルパス（空欄で導入手順を表示）  "
if not defined candidate goto missing
set "candidate=%candidate:"=%"
:supplied
call :probe
if defined base goto create
echo 指定先が見つからないか、対応する Python を起動できませんでした。
:missing
echo.
echo Python の導入が必要な場合は、公式の Python Install Manager を利用できます。
echo https://www.python.org/downloads/windows/
echo 導入後、新しいコマンドプロンプトで次のコマンドを実行してください。
echo   py install 3.12
echo   py -3.12 --version
echo 完了後に 01_setup.cmd をもう一度実行してください。
goto fail

:probe
if not defined candidate exit /b 1
if exist "%candidate%\python.exe" set "candidate=%candidate%\python.exe"
if not exist "%candidate%" exit /b 1
for %%N in ("%candidate%") do set "leaf=%%~nxN"
if /i "%leaf%"=="py.exe" if defined tag goto test
if /i not "%leaf%"=="python.exe" if /i not "%leaf%"=="python3.exe" exit /b 1
rem Avoid invoking the Windows Store placeholder for an uninstalled Python.
if /i "%candidate%"=="%LOCALAPPDATA%\Microsoft\WindowsApps\python.exe" exit /b 1
if /i "%candidate%"=="%LOCALAPPDATA%\Microsoft\WindowsApps\python3.exe" exit /b 1
:test
"%candidate%" %tag% -I -X utf8 -c "%probe%" 2>nul
if not "%errorlevel%"=="0" exit /b 1
set "base=%candidate%"
exit /b 0

:create
echo [2/3] アプリ専用の Python 環境を準備しています。
"%base%" %tag% -I -X utf8 -m venv app\.venv
if errorlevel 1 goto venv_error
goto pip
:install
echo [2/3] アプリ専用の Python 環境を再利用します。
:pip
"%venv%" -I -m pip --version
if errorlevel 1 "%venv%" -I -m ensurepip --upgrade
if errorlevel 1 goto venv_error
echo [3/3] 必要なパッケージを確認します。インストールにはインターネット接続が必要です。
"%venv%" -I -X utf8 -m pip install --disable-pip-version-check -r app\requirements.txt
if errorlevel 1 goto pip_error
"%venv%" -I -c "import tkinter" >nul 2>&1
if errorlevel 1 echo 注意　Tk を読み込めないため、ファイル選択画面を使う場合は Python の Tcl/Tk を確認してください。
"%venv%" -X utf8 app\text_main.py --help
if errorlevel 1 goto app_error
echo input\Companies.xlsx に対象のISINと企業名を登録します。
echo 完了しました。更新は 02_run.cmd、設定や閲覧は 03_menu.cmd を使用してください。
set "rc=0"
goto done
:venv_error
echo アプリ専用環境の準備に失敗しました。書き込み権限、Python の venv と ensurepip、上のエラーを確認してください。
goto fail
:pip_error
echo パッケージの導入に失敗しました。ネットワークと上のエラーを確認してください。
goto fail
:app_error
echo Python の導入後、アプリの起動確認で停止しました。設定ファイルと上のエラーを確認してください。
:fail
set "rc=1"
:done
pause
popd
exit /b %rc%
