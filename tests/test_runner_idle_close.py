# -*- coding: utf-8 -*-
"""完成证据 + 日志静默超时自动收尾（idle_close）回归。

背景（2026-10 实测）：March7th 2026-10-04 起跑完后不再关闭游戏，
StarRail.exe 常驻，game 模式只能干等到整轮 120 分钟总上限，把后面的
明日方舟/终末地挤出队列。日志出现完成证据且超过 idle_close_min（默认
5 分钟）无新输出时，应自动关闭游戏与助手进程并继续队列；日志仍有新
输出（idle 不足）或没有完成证据时，不得强关。
"""
import os
import sys
import unittest
from unittest.mock import patch

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import runner_core as rc


class IdleStubWatcher:
    """完成证据与静默秒数可编程的日志监控替身。"""
    path = r"X:\fake\log.txt"

    def __init__(self, done=True, idle=9999.0, status=None):
        self._done = done
        self._idle = idle
        self._status = status
        self.polls = 0

    def poll(self):
        self.polls += 1

    def has_pending_evidence(self):
        return False

    def has_done_evidence(self):
        return self._done

    def idle_seconds(self):
        return self._idle

    def finish(self):
        if self._status is not None:
            status = self._status
        else:
            status = rc.TASK_COMPLETED if self._done else rc.TASK_UNKNOWN
        return {"daily_done": ["每日实训已完成"] if self._done else [],
                "daily_pending": [], "stamina": [], "truncated": {},
                "task_status": status, "reward_compact": []}


def run_plugin(plugin, watcher=None):
    """跑单个任务并返回 (result, out, killed, logs)；进程探测/杀进程/休眠全部打桩。"""
    logs = []
    runner = rc.Runner(lambda m, level=None: logs.append(m), None,
                       settle_sec=0)
    if watcher is not None:
        runner._start_log_watcher = lambda p: watcher
    killed = []
    clock = [1000.0]

    def advance(seconds):
        clock[0] += max(0.001, float(seconds))
    orig = rc._tasklist_running
    # 助手与游戏都视为常驻运行（跑完没收尾的卡死场景）
    rc._tasklist_running = lambda name: True
    try:
        with patch.object(rc.subprocess, "Popen"), \
                patch.object(rc, "_kill",
                             side_effect=lambda name, _log, label="助手",
                             level=None: killed.append((name, label))), \
                patch.object(rc.time, "time", new=lambda: clock[0]), \
                patch.object(rc.time, "sleep", new=advance):
            runner._wait_until_any_appear = lambda _p, _t, on_tick=None: True
            out = {}
            result = runner._run_one(1, 1, plugin, out=out)
    finally:
        rc._tasklist_running = orig
    return result, out, killed, "\n".join(logs)


def game_plugin(**over):
    p = {
        "name": "测试游戏",
        "launcher": __file__,
        "args": [],
        "wait_mode": "game",
        "game_processes": ["Game.exe"],
        "helper_processes": ["Helper.exe"],
        "log_file": "stub.log",
        "daily_done_patterns": ["每日实训已完成"],
        "max_run_min": 120,
    }
    p.update(over)
    return p


def helper_plugin(**over):
    p = {
        "name": "测试脚本",
        "launcher": __file__,
        "args": [],
        "wait_mode": "helper",
        "helper_processes": ["Helper.exe"],
        "game_processes": ["Game.exe"],
        "log_file": "stub.log",
        "daily_done_patterns": ["收到停止自身请求"],
        "max_run_min": 120,
    }
    p.update(over)
    return p


class TestIdleCloseMinParsing(unittest.TestCase):
    def test_default(self):
        self.assertEqual(rc.Runner._idle_close_min({}), rc.DEFAULT_IDLE_CLOSE_MIN)
        self.assertEqual(rc.Runner._idle_close_min({"idle_close_min": "x"}),
                         rc.DEFAULT_IDLE_CLOSE_MIN)
        self.assertEqual(rc.Runner._idle_close_min({"idle_close_min": -1}),
                         rc.DEFAULT_IDLE_CLOSE_MIN)

    def test_override_and_disable(self):
        self.assertEqual(rc.Runner._idle_close_min({"idle_close_min": 10}), 10)
        self.assertEqual(rc.Runner._idle_close_min({"idle_close_min": 2.5}), 2.5)
        self.assertEqual(rc.Runner._idle_close_min({"idle_close_min": 0}), 0)


class TestWaitUntilAllGoneIdle(unittest.TestCase):
    """_wait_until_all_gone 的 idle_done 返回值契约。"""

    def _gone(self, watcher, **kw):
        runner = rc.Runner(lambda _m: None)
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: True
        try:
            with patch("time.sleep", new=lambda _s: None):
                return runner._wait_until_all_gone(
                    ["A.exe"], watcher=watcher, timeout_min=0.0001, **kw)
        finally:
            rc._tasklist_running = orig

    def test_returns_idle_done_when_done_and_silent(self):
        self.assertEqual(
            self._gone(IdleStubWatcher(done=True, idle=301), idle_close_min=5),
            "idle_done")

    def test_threshold_boundary_inclusive(self):
        self.assertEqual(
            self._gone(IdleStubWatcher(done=True, idle=300.0), idle_close_min=5),
            "idle_done")

    def test_active_log_falls_through_to_timeout(self):
        self.assertEqual(
            self._gone(IdleStubWatcher(done=True, idle=299), idle_close_min=5),
            "timeout")

    def test_no_done_evidence_falls_through_to_timeout(self):
        self.assertEqual(
            self._gone(IdleStubWatcher(done=False, idle=9999), idle_close_min=5),
            "timeout")

    def test_disabled_by_zero(self):
        self.assertEqual(
            self._gone(IdleStubWatcher(done=True, idle=9999), idle_close_min=0),
            "timeout")

    def test_finish_on_done_takes_priority(self):
        self.assertEqual(
            self._gone(IdleStubWatcher(done=True, idle=9999),
                       idle_close_min=5, finish_on_done=True),
            "done")


class TestGameModeIdleClose(unittest.TestCase):
    """game 模式（等游戏关闭）：完成证据 + 静默 → 自动关游戏/助手继续队列。"""

    def test_idle_done_closes_game_and_helper(self):
        result, out, killed, text = run_plugin(
            game_plugin(), watcher=IdleStubWatcher(done=True, idle=9999))
        self.assertEqual(result, "completed")
        self.assertEqual(out.get("task_status"), rc.TASK_COMPLETED)
        self.assertIn(("Game.exe", "游戏"), killed)
        self.assertIn(("Helper.exe", "助手"), killed)
        self.assertIn("无新日志", text)
        self.assertIn("[任务完成] 测试游戏 · 已完成", text)

    def test_active_log_not_force_closed(self):
        """游戏还在且日志仍有新输出：不触发 idle 收尾，走单任务超时兜底。"""
        result, out, killed, text = run_plugin(
            game_plugin(max_run_min=0.0001),
            watcher=IdleStubWatcher(done=True, idle=3))
        self.assertEqual(result, "completed")
        self.assertNotIn("无新日志", text)
        self.assertIn("强制收尾并关闭游戏", text)
        self.assertIn(("Game.exe", "游戏"), killed)
        # 收尾时已有完成证据：仍按已完成判定
        self.assertIn("[任务完成] 测试游戏 · 已完成", text)

    def test_no_done_evidence_not_closed_by_idle(self):
        result, out, killed, text = run_plugin(
            game_plugin(max_run_min=0.0001),
            watcher=IdleStubWatcher(done=False, idle=9999))
        self.assertEqual(out.get("task_status"), rc.TASK_INCOMPLETE)
        self.assertNotIn("无新日志", text)
        self.assertIn(("Game.exe", "游戏"), killed)

    def test_disabled_by_idle_close_min_zero(self):
        result, out, killed, text = run_plugin(
            game_plugin(max_run_min=0.0001, idle_close_min=0),
            watcher=IdleStubWatcher(done=True, idle=9999))
        self.assertNotIn("无新日志", text)
        self.assertIn("强制收尾并关闭游戏", text)


class TestHelperModeIdleClose(unittest.TestCase):
    """helper 模式（等助手退出）：完成证据 + 静默 → 清理常驻助手和游戏。"""

    def test_idle_done_cleans_helper_and_game(self):
        result, out, killed, text = run_plugin(
            helper_plugin(), watcher=IdleStubWatcher(done=True, idle=9999))
        self.assertEqual(result, "completed")
        self.assertEqual(out.get("task_status"), rc.TASK_COMPLETED)
        self.assertIn(("Helper.exe", "助手"), killed)
        self.assertIn(("Game.exe", "游戏"), killed)
        self.assertIn("无新日志", text)
        self.assertIn("[任务完成] 测试脚本 · 已完成", text)


if __name__ == "__main__":
    unittest.main()
