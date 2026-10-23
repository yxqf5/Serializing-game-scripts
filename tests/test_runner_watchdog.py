# -*- coding: utf-8 -*-
"""等待兜底回归:脚本失败后常驻不退时,超时/日志失败证据能强制收尾并继续队列。

背景(2026-09-16 实测):MaaEnd 冷启动没等到游戏窗口,「任务启动失败」后
GUI 常驻不退,helper 等待无超时,整个串行队列被拖了 3 小时。
"""
import os
import sys
import threading
import unittest
from unittest.mock import patch

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import runner_core as rc


class StubWatcher:
    """日志监控替身:has_pending_evidence / finish 结果可编程。"""
    path = ""

    def __init__(self, pending=False, status=None):
        self._pending = pending
        self._status = status
        self.polls = 0

    def poll(self):
        self.polls += 1

    def has_pending_evidence(self):
        return self._pending

    def has_done_evidence(self):
        return False

    def idle_seconds(self):
        return 0.0

    def finish(self):
        return {"daily_done": [], "daily_pending": ["任务启动失败: 未找到窗口"] if self._pending else [],
                "stamina": [], "truncated": {}, "task_status": self._status}


def make_runner(stop=None, watcher=None):
    runner = rc.Runner(lambda _m: None, stop or threading.Event())
    if watcher is not None:
        runner._start_log_watcher = lambda p: watcher
    return runner


def run_plugin(plugin, watcher=None):
    """跑单个任务并返回 (result, out, killed);进程探测/杀进程全部打桩。"""
    runner = make_runner(watcher=watcher)
    killed = []

    def fake_tasklist(name):
        # 助手与游戏都被认为常驻运行(卡死场景)
        return True

    rc_tasklist = rc._tasklist_running
    rc._tasklist_running = fake_tasklist
    try:
        with patch.object(rc.subprocess, "Popen"), patch.object(
                rc, "_kill", side_effect=lambda name, _log, label="助手",
                level=None: killed.append((name, label))):
            runner._wait_until_any_appear = lambda _p, _t, on_tick=None: True
            out = {}
            result = runner._run_one(1, 1, plugin, out=out)
    finally:
        rc._tasklist_running = rc_tasklist
    return result, out, killed


class TestHelperWaitGuard(unittest.TestCase):
    """helper 模式(等助手退出)的兜底。"""

    def _plugin(self, **over):
        p = {
            "name": "测试脚本",
            "launcher": __file__,
            "args": [],
            "wait_mode": "helper",
            "helper_processes": ["Helper.exe"],
            "game_processes": ["Game.exe"],
            "log_file": "stub.log",
            "daily_done_patterns": ["完成关键词"],
            "daily_pending_patterns": ["失败关键词"],
        }
        p.update(over)
        return p

    def test_timeout_forces_cleanup_and_continues(self):
        """脚本常驻不退:超过 max_run_min 强制收尾,杀助手+游戏,报未完成。"""
        result, out, killed = run_plugin(self._plugin(max_run_min=0.0001))
        self.assertEqual(result, "completed")   # 不再卡死,正常继续队列
        self.assertEqual(out.get("task_status"), rc.TASK_INCOMPLETE)
        self.assertIn(("Helper.exe", "助手"), killed)
        self.assertIn(("Game.exe", "游戏"), killed)

    def test_pending_evidence_aborts_when_enabled(self):
        """日志出现失败证据 + abort_on_pending:立即收尾并标记未完成。"""
        p = self._plugin(abort_on_pending=True, max_run_min=120)
        result, out, killed = run_plugin(p, watcher=StubWatcher(pending=True))
        self.assertEqual(result, "completed")
        self.assertEqual(out.get("task_status"), rc.TASK_INCOMPLETE)
        self.assertIn(("Helper.exe", "助手"), killed)
        self.assertIn(("Game.exe", "游戏"), killed)

    def test_pending_evidence_ignored_when_disabled(self):
        """未开启 abort_on_pending(如 MAA 的瞬时 SubTaskError):行为与旧版一致。"""
        p = self._plugin(max_run_min=120)
        watcher = StubWatcher(pending=True, status=rc.TASK_INCOMPLETE)
        # 无 abort_on_pending:失败证据不触发强杀;助手正常消失走旧收尾
        runner = make_runner(watcher=watcher)
        rc_tasklist = rc._tasklist_running
        rc._tasklist_running = lambda name: name.lower() == "game.exe"
        killed = []
        try:
            with patch.object(rc.subprocess, "Popen"), patch.object(
                    rc, "_kill", side_effect=lambda name, _log, label="助手",
                    level=None: killed.append((name, label))):
                out = {}
                result = runner._run_one(1, 1, p, out=out)
        finally:
            rc._tasklist_running = rc_tasklist
        self.assertEqual(result, "completed")
        self.assertEqual(out.get("task_status"), rc.TASK_INCOMPLETE)  # 来自日志判定
        self.assertEqual(killed, [("Game.exe", "游戏")])  # 只兜底关游戏

    def test_helper_gone_quick_exit_still_kills_game(self):
        """脚本秒退但游戏还开着:游戏被兜底关闭(既有行为回归)。"""
        runner = make_runner()
        rc_tasklist = rc._tasklist_running
        rc._tasklist_running = lambda name: name.lower() == "game.exe"
        killed = []
        try:
            with patch.object(rc.subprocess, "Popen"), patch.object(
                    rc, "_kill", side_effect=lambda name, _log, label="助手",
                    level=None: killed.append((name, label))):
                out = {}
                result = runner._run_one(1, 1, self._plugin(), out=out)
        finally:
            rc._tasklist_running = rc_tasklist
        self.assertEqual(result, "completed")
        self.assertIn(("Game.exe", "游戏"), killed)
        self.assertNotIn(("Helper.exe", "助手"), killed)

    def test_timeout_with_done_evidence_keeps_completed(self):
        """超时收尾但日志已有完成证据(如收尾的自动退出任务失效):不冤枉为未完成。"""
        p = self._plugin(max_run_min=0.0001)
        result, out, _ = run_plugin(p, watcher=StubWatcher(status=rc.TASK_COMPLETED))
        self.assertEqual(out.get("task_status"), rc.TASK_COMPLETED)


class TestGameWaitGuard(unittest.TestCase):
    """game 模式(等游戏关闭)的兜底。"""

    def _plugin(self, **over):
        p = {
            "name": "测试游戏模式",
            "launcher": __file__,
            "args": [],
            "wait_mode": "game",
            "game_processes": ["Game.exe"],
            "helper_processes": ["Helper.exe"],
            "start_timeout_min": 1,
        }
        p.update(over)
        return p

    def test_timeout_kills_game_and_marks_incomplete(self):
        """游戏一直不关(脚本失效):超时后杀游戏,报未完成,不再无限等。"""
        result, out, killed = run_plugin(self._plugin(max_run_min=0.0001))
        self.assertEqual(result, "completed")
        self.assertEqual(out.get("task_status"), rc.TASK_INCOMPLETE)
        self.assertIn(("Game.exe", "游戏"), killed)

    def test_pending_evidence_aborts_when_enabled(self):
        p = self._plugin(abort_on_pending=True)
        result, out, killed = run_plugin(p, watcher=StubWatcher(pending=True,
                                                                status=rc.TASK_INCOMPLETE))
        self.assertEqual(result, "completed")
        self.assertEqual(out.get("task_status"), rc.TASK_INCOMPLETE)
        self.assertIn(("Game.exe", "游戏"), killed)


class TestWaitUntilAllGone(unittest.TestCase):
    """_wait_until_all_gone 返回值契约。"""

    def test_returns_gone_when_no_procs(self):
        runner = rc.Runner(lambda _m: None)
        self.assertEqual(runner._wait_until_all_gone([]), "gone")

    def test_returns_gone_when_all_exited(self):
        runner = rc.Runner(lambda _m: None)
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: False
        try:
            self.assertEqual(runner._wait_until_all_gone(["A.exe"]), "gone")
        finally:
            rc._tasklist_running = orig

    def test_returns_stopped_when_stop_set(self):
        stop = threading.Event()
        stop.set()
        runner = rc.Runner(lambda _m: None, stop)
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: True
        try:
            self.assertEqual(runner._wait_until_all_gone(["A.exe"]), "stopped")
        finally:
            rc._tasklist_running = orig

    def test_returns_failed_on_pending_evidence(self):
        runner = rc.Runner(lambda _m: None)
        runner._start_log_watcher = lambda p: StubWatcher(pending=True)
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: True
        try:
            self.assertEqual(runner._wait_until_all_gone(
                ["A.exe"], abort_on_pending=True, watcher=StubWatcher(pending=True)),
                "failed")
        finally:
            rc._tasklist_running = orig

    def test_returns_timeout_past_deadline(self):
        runner = rc.Runner(lambda _m: None)
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: True
        try:
            self.assertEqual(runner._wait_until_all_gone(["A.exe"], timeout_min=0.0001),
                             "timeout")
        finally:
            rc._tasklist_running = orig


class TestPendingLogWatcherGuard(unittest.TestCase):
    def test_missing_log_file_all_run_keeps_unknown(self):
        """日志文件整轮未出现(路径配错/脚本没跑):不硬判「未完成」。

        watcher 待跟随整轮没等到文件时,即便其独立契约会给 incomplete
        (配了完成关键词没看到完成行),runner 也按 unknown 交给
        「未能确认」兜底,避免把日志路径配错误报成任务失败。
        """
        watcher = StubWatcher(status="incomplete")
        watcher.path = None
        runner = make_runner(watcher=watcher)
        status = runner._report_task_result(
            {"name": "X", "daily_done_patterns": ["完成"]}, watcher)
        self.assertEqual(status, rc.TASK_UNKNOWN)


class TestMaxRunMin(unittest.TestCase):
    def test_config_override(self):
        self.assertEqual(rc.Runner._max_run_min({"max_run_min": 30}), 30)

    def test_falls_back_to_default(self):
        self.assertEqual(rc.Runner._max_run_min({}), rc.DEFAULT_MAX_RUN_MIN)
        self.assertEqual(rc.Runner._max_run_min({"max_run_min": "abc"}),
                         rc.DEFAULT_MAX_RUN_MIN)
        self.assertEqual(rc.Runner._max_run_min({"max_run_min": -5}),
                         rc.DEFAULT_MAX_RUN_MIN)


class TestLogWatcherPendingEvidence(unittest.TestCase):
    def test_has_pending_evidence(self):
        from log_watcher import ScriptLogWatcher
        w = ScriptLogWatcher(daily_pending_patterns=["任务启动失败"])
        self.assertFalse(w.has_pending_evidence())
        w._classify_line("WARN [Task] 实例 全套日常: 任务启动失败: 未找到窗口: Endfield")
        self.assertTrue(w.has_pending_evidence())


if __name__ == "__main__":
    unittest.main()
