# -*- coding: utf-8 -*-
"""整轮运行总时长上限(queue_timeout_min)回归。

背景(2026-09 实测):MAA 卡死后靠单任务 max_run_min 兜底,但整轮仍可能被
反复卡顿拖到 4-5 小时。总上限到点应:当前任务强制收尾(杀助手+游戏)、
剩余任务不再启动、并行任务不再拉起,queue_finished 带 result="timeout"。
"""
import os
import sys
import threading
import time
import unittest
from unittest.mock import patch

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import runner_core as rc


def make_runner(stop=None, cap=0, events=None):
    runner = rc.Runner(lambda _m: None, stop, events,
                       queue_timeout_min=cap)
    return runner


def helper_plugin(name, **over):
    p = {
        "name": name,
        "launcher": __file__,
        "args": [],
        "wait_mode": "helper",
        "helper_processes": ["%s.exe" % name],
        "game_processes": [],
        "max_run_min": 120,
    }
    p.update(over)
    return p


class TestWaitResults(unittest.TestCase):
    """_wait_until_all_gone / _wait_until_any_appear 的 queue_timeout 结局。"""

    def test_all_gone_returns_queue_timeout_when_expired(self):
        runner = make_runner()
        runner._queue_deadline = time.time() - 1
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: True
        try:
            self.assertEqual(runner._wait_until_all_gone(["A.exe"]),
                             "queue_timeout")
        finally:
            rc._tasklist_running = orig

    def test_disabled_cap_keeps_old_timeout_result(self):
        """未启用总上限(0):到单任务上限仍返回旧的 "timeout"。"""
        runner = make_runner(cap=0)
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: True
        try:
            self.assertEqual(
                runner._wait_until_all_gone(["A.exe"], timeout_min=0.0001),
                "timeout")
        finally:
            rc._tasklist_running = orig

    def test_any_appear_exits_early_when_expired(self):
        runner = make_runner()
        runner._queue_deadline = time.time() - 1
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: True
        try:
            self.assertFalse(runner._wait_until_any_appear(["A.exe"], 15))
        finally:
            rc._tasklist_running = orig


class TestRunAllQueueTimeout(unittest.TestCase):
    """run_all 整层行为:到点收尾当前任务、不再启动剩余任务。"""

    def _run(self, plugins, cap, proc_running=True):
        events = []
        runner = make_runner(cap=cap, events=events.append)
        killed = []
        orig = rc._tasklist_running
        # proc_running=True:助手与游戏都视为常驻(卡死场景),等待循环会一直
        # 转到整轮死线到期;免掉真实 sleep 让死线(毫秒级)立刻追上
        rc._tasklist_running = lambda name: proc_running
        try:
            with patch.object(rc.subprocess, "Popen") as popen, \
                    patch.object(rc, "_kill",
                                 side_effect=lambda name, _log, label="助手",
                                 level=None: killed.append((name, label))), \
                    patch("time.sleep", new=lambda _s: None):
                runner.run_all(plugins)
            return events, killed, popen
        finally:
            rc._tasklist_running = orig

    def test_timeout_kills_current_and_skips_rest(self):
        p1 = helper_plugin("T1", game_processes=["G1.exe"])
        p2 = helper_plugin("T2")
        events, killed, popen = self._run([p1, p2], cap=0.0001)
        # 当前任务被强制收尾(杀助手+游戏),第二个任务从未启动
        self.assertIn(("T1.exe", "助手"), killed)
        self.assertIn(("G1.exe", "游戏"), killed)
        self.assertNotIn(("T2.exe", "助手"), killed)
        self.assertEqual(popen.call_count, 1)
        kinds = [e.get("type") for e in events]
        self.assertEqual(kinds.count("task_started"), 1)
        self.assertEqual(events[-1].get("type"), "queue_finished")
        self.assertEqual(events[-1].get("result"), "timeout")

    def test_without_cap_all_tasks_run(self):
        """不限制(0)时两个脚本都运行；无日志证据时完成状态仍未确认。"""
        p1 = helper_plugin("T1")
        p2 = helper_plugin("T2")
        events, killed, popen = self._run([p1, p2], cap=0, proc_running=False)
        self.assertEqual(events[-1].get("result"), "partial")
        self.assertEqual(events[-1].get("unknown_count"), 2)
        self.assertEqual(popen.call_count, 2)
        self.assertEqual(killed, [])

    def test_task_marked_incomplete_on_queue_timeout(self):
        """被总上限掐掉的任务报「未完成」,不假装完成。"""
        p1 = helper_plugin("T1")
        events, _killed, _popen = self._run([p1], cap=0.0001)
        finished = [e for e in events if e.get("type") == "task_finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0].get("task_status"), rc.TASK_INCOMPLETE)


class TestParallelQueueTimeout(unittest.TestCase):
    def test_parallel_skips_launch_after_deadline(self):
        """错峰等待/整轮到点后,并行任务不再拉起新进程。"""
        events = []
        runner = make_runner(events=events.append)
        runner._queue_deadline = time.time() - 1
        p = helper_plugin("P1")
        results, lock = [], threading.Lock()
        with patch.object(rc.subprocess, "Popen") as popen:
            runner._run_parallel_plugin(0, p, results, lock, 0.0)
        self.assertEqual(popen.call_count, 0)
        self.assertEqual(results, [("P1", "skipped", rc.TASK_INCOMPLETE, None)])
        self.assertEqual(events[-1]["type"], "task_finished")
        self.assertEqual(events[-1]["task_status"], rc.TASK_INCOMPLETE)


class RewardStubWatcher:
    """finish() 带 reward_compact 的日志监控替身。"""
    path = ""

    def poll(self):
        pass

    def has_pending_evidence(self):
        return False

    def has_done_evidence(self):
        return False

    def idle_seconds(self):
        return 0.0

    def finish(self):
        return {"daily_done": ["完成关键词"], "daily_pending": [],
                "stamina": [], "truncated": {},
                "task_status": rc.TASK_COMPLETED,
                "reward_compact": ["龙门币×40000", "声望×1728"]}


class TestSummaryRewards(unittest.TestCase):
    """汇总行 ✅/❌ 名字后追加 📦 领取资源。"""

    def test_log_daily_summary_renders_rewards(self):
        logs = []
        runner = rc.Runner(lambda m, level=None: logs.append(m))
        runner._log_daily_summary([
            ("明日方舟", rc.TASK_COMPLETED, "龙门币×40000 声望×1728"),
            ("终末地", rc.TASK_INCOMPLETE, None),
        ])
        text = "\n".join(logs)
        self.assertIn("✅ 已完成 · 明日方舟　📦 龙门币×40000 声望×1728", text)
        self.assertIn("❌ 未完成 · 终末地", text)
        self.assertNotIn("终末地　📦", text)

    def test_two_tuple_rows_still_render(self):
        """旧的 2 元组行(无 rewards)兼容。"""
        logs = []
        runner = rc.Runner(lambda m, level=None: logs.append(m))
        runner._log_daily_summary([("绝区零", rc.TASK_COMPLETED)])
        self.assertIn("✅ 已完成 · 绝区零", "\n".join(logs))

    def test_reward_flows_end_to_end(self):
        """watcher.reward_compact → out → 汇总行 + 任务完成行 + task_finished 事件。"""
        logs, events = [], []
        runner = rc.Runner(lambda m, level=None: logs.append(m), None,
                           events.append, settle_sec=0)
        runner._start_log_watcher = lambda p: RewardStubWatcher()
        p = helper_plugin("T1", game_processes=[],
                          log_file="stub.log",
                          daily_done_patterns=["完成关键词"])
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: False
        try:
            with patch.object(rc.subprocess, "Popen"), \
                    patch.object(rc, "_kill", side_effect=lambda n, _l,
                                 label="助手", level=None: None):
                runner.run_all([p])
        finally:
            rc._tasklist_running = orig
        text = "\n".join(logs)
        self.assertIn("✅ 已完成 · T1　📦 龙门币×40000 声望×1728", text)
        # 完成结论行(简短信息)也带 📦
        self.assertIn("[任务完成] T1 · 已完成　📦 龙门币×40000 声望×1728", text)
        finished = [e for e in events if e.get("type") == "task_finished"]
        self.assertEqual(finished[0].get("rewards"), "龙门币×40000 声望×1728")


class DoneStubWatcher:
    """has_done_evidence=True 的日志监控替身（任务完成但脚本常驻不退）。"""
    path = ""

    def poll(self):
        pass

    def has_pending_evidence(self):
        return False

    def has_done_evidence(self):
        return True

    def idle_seconds(self):
        return 0.0  # 日志一直有新输出：不触发 idle 收尾

    def finish(self):
        return {"daily_done": ["kind: tasks-completed"], "daily_pending": [],
                "stamina": [], "truncated": {},
                "task_status": rc.TASK_COMPLETED, "reward_compact": []}


class TestFinishOnDone(unittest.TestCase):
    """finish_on_done:日志出现完成证据即提前收尾,不再空等常驻脚本退出。"""

    def _run(self, **over):
        logs, events, killed = [], [], []
        runner = rc.Runner(lambda m, level=None: logs.append(m), None,
                           events.append, settle_sec=0)
        runner._start_log_watcher = lambda p: DoneStubWatcher()
        p = helper_plugin("T1", game_processes=["G1.exe"], log_file="stub.log",
                          daily_done_patterns=["tasks-completed"], **over)
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: True
        try:
            with patch.object(rc.subprocess, "Popen"), \
                    patch.object(rc, "_kill",
                                 side_effect=lambda name, _log, label="助手",
                                 level=None: killed.append((name, label))), \
                    patch("time.sleep", new=lambda _s: None):
                runner.run_all([p])
        finally:
            rc._tasklist_running = orig
        return "\n".join(logs), events, killed

    def test_done_evidence_finishes_early(self):
        text, events, killed = self._run(finish_on_done=True)
        self.assertIn("[提示] 脚本日志已报告任务完成，结束等待并清理常驻进程。", text)
        self.assertIn(("T1.exe", "助手"), killed)
        self.assertIn(("G1.exe", "游戏"), killed)
        self.assertIn("[任务完成] T1 · 已完成", text)
        self.assertEqual(events[-1].get("result"), "completed")

    def test_without_finish_on_done_keeps_old_behaviour(self):
        """未开启:完成证据不触发收尾,等单任务上限才强制收尾(旧行为;
        显式 max_run_min 现在也是整任务硬上限,到点报「判定为卡住」)。"""
        text, _events, _killed = self._run(max_run_min=0.0001)
        self.assertIn("强制收尾", text)
        self.assertNotIn("结束等待并清理常驻进程", text)
        self.assertNotIn("脚本日志已报告任务完成", text)
        # 收尾时日志已有完成证据:仍按已完成判定,不冤枉为未完成
        self.assertIn("[任务完成] T1 · 已完成", text)


if __name__ == "__main__":
    unittest.main()
