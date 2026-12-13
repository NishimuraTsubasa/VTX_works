"""Windows登録を実行せず、メニューとPowerShellへの引数を検証する。"""
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
import schedule_win as sw


def reply(**kw):
    return subprocess.CompletedProcess([], 0, stdout=json.dumps(kw), stderr='')


class Schedule(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "日本語 & A's (work)"
        path = self.root / 'app'
        scripts = path / '.venv/Scripts'
        scripts.mkdir(parents=True)
        (scripts / 'pythonw.exe').touch()
        (path / 'text_main.py').touch()
        self.log = StringIO()
        cm = redirect_stdout(self.log)
        cm.__enter__()
        self.addCleanup(cm.__exit__, None, None, None)
        self.cfg = self.root / 'config/schedule.json'
        self.monday = datetime(2026, 12, 14, 9, 0)

    def menu(self, *answers):
        with patch('builtins.input', side_effect=answers):
            sw.configure(self.root)

    def test_default(self):
        self.assertEqual(sw.describe(self.root), '毎週月曜日 10:00')
        self.assertFalse(self.cfg.exists())
        # 運用開始後もテストを実行できるよう、利用者の設定は初期値と比較しない。
        sw._load(APP.parent)
        self.assertEqual(sw._first_time(sw._DEFAULT, self.monday), '2026-12-14T10:00:00')
        self.assertEqual(sw._first_time(sw._DEFAULT, self.monday.replace(hour=10)), '2026-12-21T10:00:00')

    def test_saved_setting_no_autoregistration(self):
        with patch('subprocess.run', side_effect=AssertionError('registration')):
            self.menu('2', '金曜日、１, 7,月曜日', '８：２０', '2')
            self.assertEqual(sw.describe(self.root), '毎週月・金・日曜日 08:20')
            settings = sw._load(self.root)
            self.assertEqual(settings['weekdays'], [1, 5, 7])
            p = sw._registration(self.root, settings, self.monday)
            self.assertEqual(p['IR9_START'], '2026-12-18T08:20:00')
            self.assertEqual(p['IR9_WEEK'], '35')
            self.assertEqual(p['IR9_KIND'], '3')
            self.assertNotIn('work', self.cfg.read_text(encoding='utf-8'))
            self.menu('1', '00:00', '2')
            self.assertEqual(sw.describe(self.root), '毎日 00:00')
            self.assertEqual(sw._first_time(sw._load(self.root), self.monday), '2026-12-15T00:00:00')
            self.assertEqual(sw._registration(self.root, sw._load(self.root), self.monday)['IR9_KIND'], '2')

    def test_monthly(self):
        self.menu('3','31','23:59','2')
        self.assertEqual(sw.describe(self.root), '毎月31日 23:59')
        p = sw._registration(self.root, sw._load(self.root), datetime(2027, 2, 1))
        self.assertEqual(p['IR9_START'], '2027-03-31T23:59:00')
        self.assertEqual(p['IR9_MONTH'], '1073741824')
        self.assertEqual(p['IR9_KIND'], '4')
        self.assertEqual(sw._actual(dict(triggers=1, kind=4, start=p['IR9_START'], month=1073741824)), sw.describe(self.root))
        self.menu('3','29','10:00','2')
        for year, month in [(2027,3),(2028,2)]:
            start = sw._first_time(sw._load(self.root), datetime(year,2,1))
            self.assertEqual(start, f'{year}-0{month}-29T10:00:00')

    def test_invalid_and_cancel(self):
        self.menu('1', '11:05', '2')
        old = self.cfg.read_bytes()
        for answers in [('2','水,0'), ('2','8'), ('3','0','10:00'), ('3','32','10:00'),
                        ('1','24:00'), ('1','1010'), ('1','4:60'), ('9',), ('1','','9')]:
            with self.assertRaises(ValueError):
                self.menu(*answers)
        self.menu('0')
        self.menu('3','14','11:20','')
        self.assertEqual(self.cfg.read_bytes(), old)
        for field,value in [('frequency',None), ('weekdays',[]), ('weekdays',[True]),
                            ('day_of_month',True), ('day_of_month',32), ('time','2:03')]:
            with self.assertRaises(ValueError):
                sw._validate(dict(sw._DEFAULT, **{field:value}))

    def test_safe_registration(self):
        ok = reply(state='present', enabled=True, next='2026-12-14 10:00', running=False,
                   result=267011, kind=3, weekdays=2, month=0, start='2026-12-14T10:00:00',
                   triggers=1, path='pythonw.exe')
        with patch.object(sw.sys,'platform','win32'), patch('subprocess.run', return_value=ok) as run:
            self.menu('','','','1')
            args=run.call_args.args[0]
            opts=run.call_args.kwargs
            env=opts['env']
            self.assertTrue(args[0].lower().endswith('powershell.exe'))
            self.assertEqual(args[-2], '-Command')
            self.assertNotIn('日本語', args[-1])
            self.assertFalse(opts.get('shell'))
            self.assertEqual(env['IR9_ROOT'], str(self.root.resolve()))
            self.assertEqual(env['IR9_EXE'], str(self.root.resolve()/'app/.venv/Scripts/pythonw.exe'))
            self.assertEqual(env['IR9_MODE'], 'register')
            self.assertEqual(env['IR9_WEEK'], '2')
            self.assertEqual(env['IR9_ARGS'], f'-X utf8 "{self.root.resolve() / "app/text_main.py"}" sync --scheduled')
            self.assertIn('StartWhenAvailable = $true', args[-1])
            self.assertIn('MultipleInstances = 2', args[-1])
            self.assertIn('LogonType = 3', args[-1])
            self.assertIn('$action.WorkingDirectory = $env:IR9_ROOT', args[-1])
            self.assertEqual(sw._task_name(self.root), env['IR9_TASK'])
            self.assertNotEqual(sw._task_name(self.root.parent), env['IR9_TASK'])
            self.assertIn('未実行',self.log.getvalue())
            self.menu('1', '15:00', '2')
            sw.status(self.root)
            self.assertIn('違いがあります', self.log.getvalue())
            self.assertEqual(run.call_args.kwargs['env']['IR9_MODE'],'status')
            self.assertEqual(run.call_args.kwargs['env']['IR9_TASK'],env['IR9_TASK'])
            run.return_value = reply(state='removed')
            sw.unregister(self.root)
            self.assertEqual(run.call_args.kwargs['env']['IR9_MODE'],'unregister')
            self.assertEqual(sw.describe(self.root),'毎日 15:00')
            run.return_value = reply(state='missing')
            sw.status(self.root)
            sw.unregister(self.root)
            self.assertIn('未登録', self.log.getvalue())

    def test_error_handling(self):
        with patch.object(sw.sys,'platform','linux'):
            with self.assertRaises(RuntimeError):
                self.menu('2','水','18:30','1')
        self.assertEqual(sw.describe(self.root),'毎週水曜日 18:30')
        with patch.object(sw.sys,'platform','win32'),patch('subprocess.run') as run:
            run.return_value=subprocess.CompletedProcess([],1,stderr='denied')
            with self.assertRaisesRegex(RuntimeError, 'denied'):
                sw.register(self.root)
            run.return_value=subprocess.CompletedProcess([],0,stdout='invalid')
            with self.assertRaisesRegex(RuntimeError, '登録結果'):
                sw.status(self.root)
            run.side_effect=subprocess.TimeoutExpired('shell', 60)
            with self.assertRaises(RuntimeError):
                sw.unregister(self.root)

    def test_fallback(self):
        exe = self.root/'app/.venv/Scripts/pythonw.exe'
        exe.unlink()
        with self.assertRaises(RuntimeError):
            sw._registration(self.root,sw._DEFAULT,self.monday)
        exe.with_name('python.exe').touch()
        self.assertTrue(sw._registration(self.root,sw._DEFAULT,self.monday)['IR9_EXE'].endswith('python.exe'))
        self.cfg.parent.mkdir()
        self.cfg.write_bytes(b'broken')
        self.assertIn('読み込めません', sw.describe(self.root))
        self.menu('1','11:30','2')
        self.assertEqual(sw.describe(self.root), '毎日 11:30')


if __name__ == '__main__':
    unittest.main()
