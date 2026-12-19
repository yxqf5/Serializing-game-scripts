import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import log_watcher as lw
import runner_core as rc


LAUNCH = '[05:00:30.620] 尝试自动启动游戏 路径为 C:/Game/ZenlessZoneZero.exe'
RETRY = ('[05:00:44.850] 指令[ 进入游戏 ] 节点 检测游戏窗口 -> 画面识别 '
         '返回状态 返回重试')
CLICK = RETRY.replace('返回重试', '点击进入游戏')


class StartupLogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'log.txt'
        self.path.write_text(f'{LAUNCH}\n{RETRY}\n', encoding='utf-8')
        self.watcher = lw.OneDragonLogWatcher(str(self.path), encoding='utf-8')
        self.watcher.start()

    def append(self, *lines):
        with self.path.open('a', encoding='utf-8') as stream:
            stream.write('\n'.join(lines) + '\n')
        self.watcher.poll()

    def test_reads_only_current_launch_and_waits_for_silence(self):
        with patch.object(self.watcher, 'idle_seconds', return_value=120):
            self.assertIsNone(self.watcher.startup_stall_line())
        self.append(LAUNCH, RETRY)
        with patch.object(self.watcher, 'idle_seconds', return_value=119):
            self.assertIsNone(self.watcher.startup_stall_line())
        with patch.object(self.watcher, 'idle_seconds', return_value=120):
            self.assertEqual(self.watcher.startup_stall_line(), RETRY)

    def test_login_and_later_other_operations_prevent_retry(self):
        self.append(LAUNCH, RETRY, CLICK, '指令[ 进入游戏 ] 执行成功 返回状态 登录成功', RETRY)
        with patch.object(self.watcher, 'idle_seconds', return_value=120):
            self.assertIsNone(self.watcher.startup_stall_line())

    def test_version_check_is_not_a_startup_stall(self):
        checking = '指令[ 进入游戏 ] 节点 画面识别 -> 点击进入游戏 返回状态 版本校对中'
        self.append(LAUNCH, RETRY, CLICK, checking)
        with patch.object(self.watcher, 'idle_seconds', return_value=180):
            self.assertIsNone(self.watcher.startup_stall_line())

    def test_unrelated_log_writes_refresh_silence(self):
        self.append(LAUNCH, RETRY)
        self.watcher._last_activity -= 121
        self.assertEqual(self.watcher.startup_stall_line(), RETRY)
        self.append('正常写入诊断信息')
        self.assertIsNone(self.watcher.startup_stall_line())


class RunRetryTests(unittest.TestCase):
    def test_one_retry_cleans_up_and_keeps_task_deadline(self):
        self.check_retry(['startup_stalled', 'completed'], retry=True)

    def test_second_stall_fails_without_third_attempt(self):
        self.check_retry(['startup_stalled', 'startup_stalled'], retry=True)

    def test_no_retry_when_prior_game_is_still_present(self):
        self.check_retry(['startup_stalled'], retry=False)

    def check_retry(self, results, retry):
        runner = rc.Runner(lambda _log: None, threading.Event())
        launcher = 'C:/OneDragon/OneDragon-Launcher.exe'
        plugin = {'launcher': launcher, 'log_file': 'log.txt', 'name': 'ZZZ', 'max_run_min': 20}
        deadlines = []
        owner = Mock()
        owner.startup_relaunch_ready.return_value = retry

        def attempt(_plugin, _name, _event_base, _launcher):
            deadlines.append(runner._tls.task_deadline)
            return results[len(deadlines) - 1]

        with (patch.object(rc._process_scope, 'owner', owner, create=True),
              patch.object(rc, 'plugin_skip_reason', return_value=None),
              patch.object(runner, '_log_checklist_warnings'),
              patch.object(runner, '_run_task_attempt', side_effect=attempt)):
            actual = runner._run_one_body(1, 1, plugin, 'ZZZ', {})
        self.assertEqual(actual, 'completed')
        self.assertEqual(len(deadlines), len(results))
        self.assertEqual(len(set(deadlines)), 1)
        self.assertEqual(owner.cleanup_owned.call_count, results.count('startup_stalled'))
        if results[-1] == 'startup_stalled':
            self.assertEqual(runner._tls.final_status, rc.TASK_INCOMPLETE)

    def test_watchdog_does_not_close_unowned_or_preexisting_game(self):
        owner = rc._ProcessOwnership.__new__(rc._ProcessOwnership)
        owner._baseline_names = set()
        owner._owned = {}
        owner._roots = {}
        owner.observe = Mock(return_value={100: ('zenlesszonezero.exe', 0)})
        self.assertFalse(owner.may_restart_startup_game())
        owner._owned[100] = 123
        self.assertTrue(owner.may_restart_startup_game())
        owner._baseline_names.add('zenlesszonezero.exe')
        self.assertFalse(owner.may_restart_startup_game())

    def test_wait_surfaces_stall_only_when_owned_without_a_completed_task(self):
        runner = rc.Runner(lambda _log: None, threading.Event())
        watcher = SimpleNamespace(startup_stall_line=lambda: RETRY, poll=lambda: None)
        owner = Mock()
        owner.may_restart_startup_game.return_value = True
        with (patch.object(rc._process_scope, 'owner', owner, create=True),
              patch.object(rc, '_tasklist_running', return_value=True)):
            result = runner._wait_until_all_gone(['ZenlessZoneZero.exe'], watcher=watcher)
            self.assertEqual(result, 'startup_stalled')
        owner.may_restart_startup_game.return_value = False
        with (patch.object(rc._process_scope, 'owner', owner, create=True),
              patch.object(rc, '_tasklist_running', side_effect=[True, False]),
              patch.object(rc.time, 'sleep')):
            result = runner._wait_until_all_gone(['ZenlessZoneZero.exe'], watcher=watcher)
            self.assertEqual(result, 'gone')


if __name__ == '__main__':
    unittest.main()
