"""IR Hub 9 の定期実行。保存設定と、このPCに登録されたタスクを分離する。

日付と時刻はPCの現地時間。設定上の曜日はISO順（月曜1〜日曜7）。
資格情報や絶対パスは設定ファイルに保存しない。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
from uuid import uuid4

_DAYS = '月火水木金土日'
_KINDS = {'daily': 2, 'weekly': 3, 'monthly': 4}
_DEFAULT = dict(frequency='weekly', weekdays=[1], day_of_month=1, time='10:00')


def _validate(value):
    if not isinstance(value, dict) or set(value) != set(_DEFAULT):
        raise ValueError('config/schedule.json の項目を確認してください')
    if not isinstance(value['frequency'], str) or value['frequency'] not in _KINDS:
        raise ValueError('頻度は daily、weekly、monthly のいずれかです')
    days = value['weekdays']
    if (not isinstance(days, list) or not days or
            not all(type(d) is int and 1 <= d <= 7 for d in days)):
        raise ValueError('曜日は月曜1から日曜7の番号で指定してください')
    day = value['day_of_month']
    if type(day) is not int or not 1 <= day <= 31:
        raise ValueError('毎月の日付は1〜31の整数です')
    if not isinstance(value['time'], str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', value['time']):
        raise ValueError('時刻は24時間制で指定してください（例　10:00）')
    return dict(value, weekdays=sorted(set(days)))


def _load(root):
    path = Path(root) / 'config' / 'schedule.json'
    try:
        return _validate(json.loads(path.read_text(encoding='utf-8-sig')))
    except FileNotFoundError:
        return _validate(_DEFAULT)
    except (OSError, ValueError) as err:
        raise ValueError(f'定期実行設定を読み込めません　{err}') from err


def _save(root, value):
    payload = json.dumps(_validate(value), indent=2, ensure_ascii=False) + '\n'
    path = Path(root) / 'config' / 'schedule.json'
    tmp = path.with_name(f'.schedule.{uuid4().hex}.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(payload, encoding='utf-8')
        os.replace(tmp, path)
    except OSError as err:
        raise RuntimeError(f'定期実行設定を保存できません　{err}') from err
    finally:
        tmp.unlink(missing_ok=True)


def _label(cfg):
    if cfg['frequency'] == 'weekly':
        period = '毎週' + '・'.join(_DAYS[d-1] for d in cfg['weekdays']) + '曜日'
    elif cfg['frequency'] == 'monthly':
        period = f"毎月{cfg['day_of_month']}日"
    else:
        period = '毎日'
    return f"{period} {cfg['time']}"


def describe(root):
    """保存した設定だけを表示する。ここではWindowsに接続しない。"""
    try:
        return _label(_load(root))
    except ValueError as err:
        return str(err)


def _first_time(cfg, now):
    """過去分の意図しない実行を避け、次の予定を開始日時にする。"""
    hour, minute = map(int, cfg['time'].split(':'))
    start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if start <= now:
        start += timedelta(days=1)
    # 31日指定なら日付のない月を飛ばす。
    for _ in range(64):
        if (cfg['frequency'] == 'daily' or
                (cfg['frequency'] == 'weekly' and start.isoweekday() in cfg['weekdays']) or
                (cfg['frequency'] == 'monthly' and start.day == cfg['day_of_month'])):
            return start.isoformat(timespec='seconds')
        start += timedelta(days=1)
    raise ValueError('次回実行日を計算できません')


def _task_name(root):
    key = str(Path(root).resolve()).casefold().encode('utf-8')
    return 'IRHubText_v9_' + sha256(key).hexdigest()[:12]


def _registration(root, cfg, now):
    root = Path(root).resolve()
    scripts = root / 'app' / '.venv' / 'Scripts'
    python = scripts / 'pythonw.exe'
    if not python.is_file():
        python = scripts / 'python.exe'
    main = root / 'app' / 'text_main.py'
    if not python.is_file() or not main.is_file():
        raise RuntimeError('初回セットアップと app/text_main.py の配置を確認してください')
    # Schedule.Service では日曜が最下位ビット。毎月のビット0は1日。
    return {
        'IR9_ROOT': str(root), 'IR9_EXE': str(python),
        'IR9_ARGS': f'-X utf8 "{main}" sync --scheduled',
        'IR9_START': _first_time(cfg, now),
        'IR9_KIND': str(_KINDS[cfg['frequency']]),
        'IR9_WEEK': str(sum(1 << (d % 7) for d in cfg['weekdays'])),
        'IR9_MONTH': str(1 << (cfg['day_of_month'] - 1)),
    }


# PowerShellは固定スクリプト。日本語、空白、& などを含むパスもデータとして渡す。
# https://learn.microsoft.com/windows/win32/taskschd/taskfolder-registertaskdefinition
# https://learn.microsoft.com/windows/win32/taskschd/triggercollection-create
_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
try {
    $service = New-Object -ComObject 'Schedule.Service'
    $service.Connect()
    $folder = $service.GetFolder('\')
    $name = $env:IR9_TASK
    $marker = 'IR Hub 9 - ' + $name
    $task = $null
    foreach ($item in $folder.GetTasks(1)) {
        if ($item.Name -eq $name) { $task = $item; break }
    }
    if ($task -and $task.Definition.RegistrationInfo.Description -ne $marker) {
        throw 'Task name already in use by another task.'
    }
    if ($env:IR9_MODE -eq 'register') {
        $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
        $def = $service.NewTask(0)
        $def.RegistrationInfo.Description = $marker
        $def.Principal.UserId = $user
        $def.Principal.LogonType = 3
        $def.Principal.RunLevel = 0
        $def.Settings.StartWhenAvailable = $true
        $def.Settings.MultipleInstances = 2
        $def.Settings.DisallowStartIfOnBatteries = $false
        $def.Settings.StopIfGoingOnBatteries = $false
        $def.Settings.ExecutionTimeLimit = 'PT6H'
        $kind = [int]$env:IR9_KIND
        $trigger = $def.Triggers.Create($kind)
        $trigger.StartBoundary = $env:IR9_START
        $trigger.Enabled = $true
        switch ($kind) {
            2 { $trigger.DaysInterval = 1 }
            3 { $trigger.WeeksInterval = 1; $trigger.DaysOfWeek = [int]$env:IR9_WEEK }
            4 { $trigger.MonthsOfYear = 4095; $trigger.DaysOfMonth = [int]$env:IR9_MONTH }
            default { throw 'Invalid trigger.' }
        }
        $action = $def.Actions.Create(0)
        $action.Path = $env:IR9_EXE
        $action.Arguments = $env:IR9_ARGS
        $action.WorkingDirectory = $env:IR9_ROOT
        $task = $folder.RegisterTaskDefinition($name, $def, 6, $user, $null, 3)
    }
    if (-not $task) {
        @{state='missing'} | ConvertTo-Json -Compress
    } elseif ($env:IR9_MODE -eq 'unregister') {
        $folder.DeleteTask($name, 0)
        @{state='removed'} | ConvertTo-Json -Compress
    } else {
        $def = $task.Definition
        $t = $def.Triggers.Item(1)
        $w = 0
        $m = 0
        if ($t.Type -eq 3) { $w = [int]$t.DaysOfWeek }
        if ($t.Type -eq 4) { $m = [int]$t.DaysOfMonth }
        $next = [datetime]$task.NextRunTime
        $stamp = ''
        if ($next.Year -gt 1900) { $stamp = $next.ToString('yyyy-MM-dd HH:mm') }
        @{state='present'; enabled=($task.Enabled -and $t.Enabled); next=$stamp;
          running=($task.State -eq 4); result=$task.LastTaskResult; kind=[int]$t.Type;
          weekdays=$w; month=$m; start=$t.StartBoundary; triggers=$def.Triggers.Count;
          path=$def.Actions.Item(1).Path} | ConvertTo-Json -Compress
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""


def _call(root, mode, params=None):
    if sys.platform != 'win32':
        raise RuntimeError('Windowsでタスク操作を行ってください')
    shell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    cmd = [str(shell), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', _PS]
    env = dict(os.environ, IR9_TASK=_task_name(root), IR9_MODE=mode, **(params or {}))
    try:
        result = subprocess.run(cmd, capture_output=True, encoding='utf-8', errors='replace',
                                env=env, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError) as err:
        raise RuntimeError(f'Windows タスクの操作に失敗しました　{err}') from err
    if result.returncode:
        reason = result.stderr.strip() or f'終了コード {result.returncode}'
        raise RuntimeError(f'Windows タスクの操作に失敗しました　{reason[:800]}')
    try:
        outcome = json.loads(result.stdout.lstrip('\ufeff').strip())
        if outcome.get('state') not in ('missing', 'removed', 'present'):
            raise ValueError()
        if outcome['state'] == 'present' and not {'next','enabled','path','result'}.issubset(outcome):
            raise ValueError()
        return outcome
    except (ValueError, AttributeError) as err:
        raise RuntimeError('登録結果を取得できません。タスク スケジューラで状態を確認してください') from err


def _actual(task):
    if task.get('triggers') != 1:
        return 'Windowsのトリガーを確認してください'
    try:
        freq = {value: name for name, value in _KINDS.items()}[task['kind']]
        cfg = dict(_DEFAULT, frequency=freq, time=task['start'][11:16])
        if freq == 'weekly':
            cfg['weekdays'] = [d for d in range(1, 8) if task['weekdays'] & (1 << (d % 7))]
        elif freq == 'monthly':
            mask = task['month']
            if mask <= 0 or mask & (mask-1):
                raise ValueError()
            cfg['day_of_month'] = mask.bit_length()
        return _label(_validate(cfg))
    except (KeyError, ValueError, TypeError):
        return 'Windowsのトリガーを確認してください'


def _show(root, info):
    print('タスク名　' + _task_name(root))
    if info['state'] == 'missing':
        print('このフォルダのタスクは未登録です。')
        return
    actual = _actual(info)
    print('Windowsの登録内容　' + actual + ('　有効' if info['enabled'] else '　無効'))
    if actual != describe(root):
        print('保存設定と登録内容に違いがあります。必要に応じて再登録してください。')
    if info['enabled']:
        print('次回実行予定　' + (info['next'] or '未確定') + '（PCの現地時間）')
    print('実行ファイル　' + info['path'])
    if info.get('running'):
        print('現在実行中です。')
    else:
        print('前回の実行結果　' + ('未実行' if info['result'] == 267011 else str(info['result'])))


def register(root):
    if sys.platform != 'win32':
        raise RuntimeError('Windowsでタスク操作を行ってください')
    params = _registration(root, _load(root), datetime.now())
    info = _call(root, 'register', params)
    if info['state'] != 'present':
        raise RuntimeError('Windowsへの登録を確認できませんでした')
    print('定期実行を登録・更新しました。ログオン中のユーザーで実行します。')
    _show(root, info)


def status(root):
    print('保存設定　' + describe(root))
    _show(root, _call(root, 'status'))


def unregister(root):
    info = _call(root, 'unregister')
    if info['state'] not in ('missing', 'removed'):
        raise RuntimeError('タスクの解除を確認できませんでした')
    print('登録を解除しました。' if info['state'] == 'removed' else '登録済みのタスクはありません。')
    print('保存設定、収集資料、実行中の処理は維持されます。')


def _ask(prompt):
    return unicodedata.normalize('NFKC', input(prompt)).strip()


def _weekdays(raw):
    parts = re.split(r'[,、\s]+', raw.replace('曜日', '').replace('曜', ''))
    result = []
    for part in parts:
        if part in '1234567' and len(part) == 1:
            result.append(int(part))
        elif len(part) == 1 and part in _DAYS:
            result.append(_DAYS.index(part)+1)
        else:
            raise ValueError('曜日をカンマで区切ってください（例　1,4 または 月,木）')
    return sorted(set(result))


def configure(root):
    """メニュー7。空欄で各項目を維持、最後の確定前なら変更なし。"""
    try:
        cfg = _load(root)
    except ValueError as err:
        print(err)
        print('初期値を表示します。保存すると設定を置き換えます。')
        cfg = _validate(_DEFAULT)
    print('現在の設定　' + _label(cfg) + '（PCの現地時間）')
    print('時刻にログオンしていなかった場合は、次の実行可能時に開始する設定です。')
    print('各項目は Enter で維持します。最後に保存方法を選びます。')
    choice = _ask('実行頻度　1 毎日 ／ 2 毎週 ／ 3 毎月 ／ 0 戻る　')
    if choice == '0':
        return
    if choice:
        if choice not in ('1', '2', '3'):
            raise ValueError('頻度は1、2、3から選択してください')
        cfg['frequency'] = ('daily', 'weekly', 'monthly')[int(choice)-1]
    if cfg['frequency'] == 'weekly':
        days = ','.join(str(d) for d in cfg['weekdays'])
        raw = _ask(f'曜日　1月 2火 3水 4木 5金 6土 7日（複数可、例 1,4） 現在 {days}　')
        if raw:
            cfg['weekdays'] = _weekdays(raw)
    elif cfg['frequency'] == 'monthly':
        raw = _ask(f"実行日　1〜31（その日がない月は実行しません） 現在 {cfg['day_of_month']}　")
        if raw:
            if not re.fullmatch('[0-9]{1,2}', raw):
                raise ValueError('日付は1〜31です')
            cfg['day_of_month'] = int(raw)
    raw = _ask(f"時刻　HH:MM（24時間制） 現在 {cfg['time']}　")
    if raw:
        cfg['time'] = raw.zfill(5) if re.fullmatch('[0-9]:[0-9]{2}', raw) else raw
    cfg = _validate(cfg)
    print('設定内容　' + _label(cfg))
    option = _ask('1 保存してWindowsに登録・更新 ／ 2 設定ファイルだけ保存 ／ Enter 中止　')
    if option in ('', '0'):
        print('設定と登録は変更していません。')
        return
    if option not in ('1', '2'):
        raise ValueError('保存方法は1または2です')
    _save(root, cfg)
    if option == '1':
        print('設定ファイルを保存しました。Windowsのタスクに反映します。')
        register(root)
    else:
        print('設定ファイルに保存しました。Windowsの登録内容は変わりません。')
