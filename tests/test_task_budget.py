# -*- coding: utf-8 -*-
"""单任务超时预算（task_budgets）回归。

背景(2026-10-18 实测):绝区零脚本卡死,一直拖到整轮总时长上限 120 分钟才
被收尾,排在后面的游戏全部没跑。预算按各游戏日志里的成功耗时统计给出
(run_stats.resolve_task_budgets):单个游戏超过自己的预算仍没结束 =
本次卡住(异常),立即关游戏+助手继续下一个任务,而不是拖到整轮上限。
"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import datetime

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import log_saver
import runner_core as rc
import run_stats as rs


def write_task_run(log_dir, date, hms_start, game, minutes, ok,
                   parallel=False, record_no=None):
    """写入一条只含单个任务块的运行记录(块行与 Runner 输出同构)。"""
    d = datetime.datetime.strptime(date, "%Y-%m-%d")
    start = datetime.datetime.strptime(hms_start, "%H:%M:%S")
    end = start + datetime.timedelta(minutes=minutes)
    now = d.replace(hour=end.hour, minute=end.minute, second=end.second)
    if end < start:
        now += datetime.timedelta(days=1)
    if record_no is None:
        record_no = log_saver.today_record_count(log_dir, now=now) + 1
    hms0 = start.strftime("%H:%M:%S")
    if parallel:
        header = "[%s] [%s] ========== ⇉ [并行] %s ==========" % (game, hms0, game)
    else:
        header = "[%s] ========== (1/1) %s ==========" % (hms0, game)
    conclusion = ("[%s] [任务完成] %s · 已完成" if ok
                  else "[%s] [任务未完成] %s · 未完成")
    lines = [
        "[%s] 开始串行执行，共 1 个游戏。" % hms0,
        header,
        "[%s] [启动] stub.exe" % hms0,
        conclusion % (end.strftime("%H:%M:%S"), game),
    ]
    record = log_saver.build_run_markdown(
        record_no, start, end, "completed" if ok else "partial",
        [(game, "completed" if ok else "incomplete")], lines)
    log_saver.append_run_record(log_dir, record, now=now)


class TestCollectTaskRecords(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log_dir = self.dir.name

    def test_serial_and_parallel_blocks(self):
        write_task_run(self.log_dir, "2026-10-10", "05:00:00", "游戏A",
                       15, ok=True)
        write_task_run(self.log_dir, "2026-10-10", "08:00:00", "游戏B",
                       40, ok=True, parallel=True)
        write_task_run(self.log_dir, "2026-10-11", "05:00:00", "游戏A",
                       10, ok=False)
        records = rs.collect_task_records(self.log_dir)
        self.assertEqual([r["name"] for r in records], ["游戏A", "游戏B", "游戏A"])
        self.assertEqual([r["ok"] for r in records], [True, True, False])
        self.assertAlmostEqual(records[0]["minutes"], 15.0)
        self.assertAlmostEqual(records[1]["minutes"], 40.0)
        self.assertAlmostEqual(records[2]["minutes"], 10.0)

    def test_cross_midnight_block(self):
        write_task_run(self.log_dir, "2026-10-10", "23:50:00", "游戏A",
                       30, ok=True)
        records = rs.collect_task_records(self.log_dir)
        self.assertAlmostEqual(records[0]["minutes"], 30.0)

    def test_unfinished_block_dropped(self):
        """被用户中止/日志截断(只有标题没有结论)的块不参与统计。"""
        now = datetime.datetime(2026, 10, 10, 6, 0, 0)
        record = log_saver.build_run_markdown(
            1, now, now, "stopped", [("游戏A", "unknown")],
            ["[05:00:00] ========== (1/1) 游戏A ==========",
             "[05:00:01] [启动] stub.exe"])
        log_saver.append_run_record(self.log_dir, record, now=now)
        self.assertEqual(rs.collect_task_records(self.log_dir), [])

    def test_success_minutes_groups_by_name(self):
        write_task_run(self.log_dir, "2026-10-10", "05:00:00", "游戏A", 15, True)
        write_task_run(self.log_dir, "2026-10-11", "05:00:00", "游戏A", 9, True)
        write_task_run(self.log_dir, "2026-10-11", "05:00:00", "游戏B", 40, False)
        out = rs.task_success_minutes(rs.collect_task_records(self.log_dir))
        self.assertEqual(out, {"游戏A": [15.0, 9.0]})   # 失败的 B 不参与

    def test_interleaved_parallel_serial_blocks(self):
        """并行任务与串行任务的日志行交错时,耗时按游戏名正确归属。

        旧实现用单个 cur 指针:并块 A 的结论行会把「正在等待的串行块 S」
        提前闭合,S 的耗时被记成 A 的,预算统计随之失真(预算偏小会把
        正常任务误杀)。真实形态:并行块先开,串行块后开,先收的是串行块。
        """
        now = datetime.datetime(2026, 10, 10, 6, 0, 0)
        lines = [
            "[05:00:00] 开始执行：共 2 个游戏，其中 1 个并行同时启动。",
            "[并行B] [05:00:00] ========== ⇉ [并行] 并行B ==========",
            "[05:00:03] ========== (1/1) 串行A ==========",
            "[05:00:10] [启动] a.exe",
            "[05:23:00] [任务完成] 串行A · 已完成",
            "[并行B] [05:41:00] [任务完成] 并行B · 已完成",
        ]
        record = log_saver.build_run_markdown(
            1, datetime.datetime(2026, 10, 10, 5, 0, 0), now, "completed",
            [("串行A", "completed"), ("并行B", "completed")], lines)
        log_saver.append_run_record(self.log_dir, record, now=now)
        records = rs.collect_task_records(self.log_dir)
        by_name = {r["name"]: r["minutes"] for r in records}
        self.assertEqual(len(records), 2)
        self.assertAlmostEqual(by_name["串行A"], 22.95)  # 05:00:03 → 05:23:00
        self.assertAlmostEqual(by_name["并行B"], 41.0)   # 05:00:00 → 05:41:00

    def test_same_day_second_run_same_game_overwrites_pending(self):
        """同一天同名游戏连跑两次:每个标题行开启新块,旧未决块被覆盖。"""
        now = datetime.datetime(2026, 10, 10, 12, 0, 0)
        lines = [
            "[08:00:00] ========== (1/1) 游戏A ==========",
            "[08:30:00] [任务完成] 游戏A · 已完成",
            "[11:00:00] ========== (1/1) 游戏A ==========",
            "[11:10:00] [任务完成] 游戏A · 已完成",
        ]
        record = log_saver.build_run_markdown(
            1, datetime.datetime(2026, 10, 10, 8, 0, 0), now, "completed",
            [("游戏A", "completed")], lines)
        log_saver.append_run_record(self.log_dir, record, now=now)
        records = rs.collect_task_records(self.log_dir)
        self.assertEqual([r["minutes"] for r in records], [30.0, 10.0])


class TestSuggestBudget(unittest.TestCase):
    def test_insufficient_samples(self):
        self.assertIsNone(rs.suggest_task_budget_min([10, 10]))
        self.assertIsNone(rs.suggest_task_budget_min([]))

    def test_budget_formula(self):
        # 平均 10、最慢 12: max(20, 27, 20) = 27
        self.assertEqual(rs.suggest_task_budget_min([9, 10, 10, 11, 12]), 27)

    def test_floor_for_fast_games(self):
        # 平均 2、最慢 3: max(4, 18, 20) = 20
        self.assertEqual(rs.suggest_task_budget_min([1, 2, 2, 2, 3]), 20)

    def test_ceiling(self):
        self.assertEqual(rs.suggest_task_budget_min([60, 62, 64, 66, 68]), 90)

    def test_outlier_tail_trimmed(self):
        """完成但没收尾的拖尾长记录(中位数 3 倍以上)不抬高预算。"""
        # 崩铁 2026-10 实测形态:正常 8~19 分钟,混着 95~120 的拖尾
        vals = [8, 8, 8, 9, 11, 19, 27, 95, 95, 98, 120]
        budget = rs.suggest_task_budget_min(vals)
        trimmed = [8, 8, 8, 9, 11, 19, 27]
        expect = max(sum(trimmed) / len(trimmed) * 2, max(trimmed) + 15, 20)
        self.assertEqual(budget, int(round(min(expect, 90))))
        self.assertLessEqual(budget, 45)

    def test_window_uses_recent_only(self):
        """只看最近 TASK_WINDOW 次:老版本时代的耗时不影响当前预算。"""
        old = [60] * rs.TASK_WINDOW
        recent = [10] * rs.TASK_WINDOW
        self.assertEqual(rs.suggest_task_budget_min(old + recent), 25)

    def test_all_tails_fall_back_to_raw(self):
        """全是拖尾(无正常样本可留)时退回原样本,宁松勿紧而不是 None。"""
        vals = [100, 300, 900]
        self.assertIsNotNone(rs.suggest_task_budget_min(vals))


class TestResolveTaskBudgets(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log_dir = self.dir.name

    def test_filters_to_requested_names(self):
        for day, m in [("2026-10-01", 15), ("2026-10-02", 15),
                       ("2026-10-03", 14)]:
            write_task_run(self.log_dir, day, "05:00:00", "游戏A", m, True)
            write_task_run(self.log_dir, day, "06:00:00", "游戏B", m + 20, True)
        out = rs.resolve_task_budgets(self.log_dir, ["游戏A"])
        self.assertEqual(list(out), ["游戏A"])
        self.assertEqual(out["游戏A"]["min"], 30)     # max(14.7*2, 15+15, 20)
        self.assertEqual(out["游戏A"]["n"], 3)
        # 不限名字时两个游戏都给
        out2 = rs.resolve_task_budgets(self.log_dir)
        self.assertEqual(set(out2), {"游戏A", "游戏B"})

    def test_no_budget_without_samples(self):
        write_task_run(self.log_dir, "2026-10-01", "05:00:00", "游戏A", 15, False)
        self.assertEqual(rs.resolve_task_budgets(self.log_dir, ["游戏A"]), {})


def helper_plugin(name, **over):
    p = {
        "name": name,
        "launcher": __file__,
        "args": [],
        "wait_mode": "helper",
        "helper_processes": ["%s.exe" % name],
        "game_processes": ["G-%s.exe" % name],
    }
    p.update(over)
    return p


def game_plugin(name, **over):
    p = helper_plugin(name, **{"wait_mode": "game"})
    p.update(over)
    return p


class TestRunnerTaskBudget(unittest.TestCase):
    """预算到点:关游戏+助手、任务报未完成、队列继续跑后面的任务。"""

    BUDGETS = {"T1": {"min": 0.0002, "avg": 15, "n": 30}}   # ~12ms

    @staticmethod
    def _make_running_fake(spec):
        """spec: {进程名: "always"|"once"|"never"} → _tasklist_running 替身。

        "once" = 第一次探测在运行、之后消失:模拟游戏正常被助手跑完关闭,
        这样后面排队的健康任务不用真等 start_timeout 分钟。
        """
        calls = {}

        def fake(name):
            mode = spec.get(name, "never")
            if mode == "always":
                return True
            if mode == "once":
                n = calls.get(name, 0)
                calls[name] = n + 1
                return n == 0
            return False

        return fake

    def _run(self, plugins, spec=None):
        logs, events, killed = [], [], []
        runner = rc.Runner(lambda m, level=None: logs.append(m), None,
                           events.append, settle_sec=0,
                           task_budgets=self.BUDGETS)
        orig = rc._tasklist_running
        rc._tasklist_running = self._make_running_fake(spec or {})
        try:
            with patch.object(rc.subprocess, "Popen") as popen, \
                    patch.object(rc, "_kill",
                                 side_effect=lambda name, _log, label="助手",
                                 level=None: killed.append((name, label))), \
                    patch("time.sleep", new=lambda _s: None):
                runner.run_all(plugins)
        finally:
            rc._tasklist_running = orig
        return "\n".join(logs), events, killed, popen

    def test_helper_mode_kills_and_continues(self):
        p1 = helper_plugin("T1")
        p2 = helper_plugin("T2")
        text, events, killed, popen = self._run(
            [p1, p2], {"T1.exe": "always", "G-T1.exe": "always"})
        # 卡住的任务:游戏+助手都被关
        self.assertIn(("T1.exe", "助手"), killed)
        self.assertIn(("G-T1.exe", "游戏"), killed)
        # 报「判定为卡住」而不是旧的「疑似脚本异常后常驻」
        self.assertIn("判定为卡住，强制收尾", text)
        self.assertNotIn("疑似脚本异常后常驻", text)
        self.assertIn("该游戏近 30 次成功平均约 15 分钟", text)
        # 任务报未完成,队列继续跑完第二个任务(而不是像总上限那样截断)
        finished = [e for e in events if e.get("type") == "task_finished"]
        self.assertEqual(len(finished), 2)
        self.assertEqual(finished[0].get("task_status"), rc.TASK_INCOMPLETE)
        self.assertEqual(popen.call_count, 2)
        self.assertEqual(events[-1].get("result"), "completed")

    def test_game_mode_kills_game_and_continues(self):
        p1 = game_plugin("T1", game_processes=["G-T1.exe"])
        p2 = game_plugin("T2", game_processes=["G-T2.exe"])
        text, events, killed, _popen = self._run(
            [p1, p2], {"T1.exe": "always", "G-T1.exe": "always",
                       "G-T2.exe": "once"})
        self.assertIn(("G-T1.exe", "游戏"), killed)
        self.assertIn("超过该游戏正常上限", text)
        self.assertIn("继续后续任务", text)
        finished = [e for e in events if e.get("type") == "task_finished"]
        self.assertEqual(len(finished), 2)
        self.assertEqual(finished[0].get("task_status"), rc.TASK_INCOMPLETE)

    def test_game_never_appears_expires_budget(self):
        """启动等待阶段就超预算(启动器卡死):同样收尾并继续。"""
        p1 = game_plugin("T1", game_processes=["G-T1.exe"], start_timeout_min=15)
        text, events, killed, popen = self._run([p1], {"T1.exe": "always"})
        self.assertIn("等待游戏启动已超过该游戏正常上限", text)
        self.assertIn(("T1.exe", "助手"), killed)
        finished = [e for e in events if e.get("type") == "task_finished"]
        self.assertEqual(finished[0].get("task_status"), rc.TASK_INCOMPLETE)

    def test_explicit_max_run_min_overrides_budget(self):
        """插件显式配置 max_run_min:手动值优先于统计预算,同样按整任务
        硬上限收尾(到点关游戏+助手继续下一个,而不是旧的阶段超时语义)。"""
        p1 = helper_plugin("T1", max_run_min=0.0002)
        text, _events, killed, _popen = self._run(
            [p1], {"T1.exe": "always", "G-T1.exe": "always"})
        self.assertIn("（手动设定）", text)
        self.assertIn("判定为卡住，强制收尾", text)
        self.assertNotIn("疑似脚本异常后常驻", text)
        self.assertIn(("T1.exe", "助手"), killed)
        self.assertIn(("G-T1.exe", "游戏"), killed)

    def test_manual_without_stats_budget_also_caps(self):
        """没配统计预算(新游戏)但手动设了上限:同样到点收尾。"""
        logs, killed = [], []
        runner = rc.Runner(lambda m, level=None: logs.append(m), None,
                           None, settle_sec=0)
        p1 = helper_plugin("NoStats", max_run_min=0.0002)
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: True
        try:
            with patch.object(rc.subprocess, "Popen"), \
                    patch.object(rc, "_kill",
                                 side_effect=lambda name, _log, label="助手",
                                 level=None: killed.append((name, label))), \
                    patch("time.sleep", new=lambda _s: None):
                runner.run_all([p1])
        finally:
            rc._tasklist_running = orig
        text = "\n".join(logs)
        self.assertIn(("NoStats.exe", "助手"), killed)
        self.assertIn("（手动设定）", text)
        self.assertIn("判定为卡住，强制收尾", text)

    def test_healthy_task_within_budget(self):
        """预算内正常结束(助手自己退出):不触发任何收尾。"""
        p1 = helper_plugin("T1")
        text, events, killed, _popen = self._run([p1])
        self.assertNotIn("判定为卡住，强制收尾", text)
        self.assertEqual(killed, [])
        finished = [e for e in events if e.get("type") == "task_finished"]
        self.assertEqual(finished[0].get("result"), "completed")

    def test_run_all_logs_budget_summary(self):
        p1 = helper_plugin("T1")
        p2 = helper_plugin("T2", max_run_min=45)
        logs = []
        runner = rc.Runner(lambda m, level=None: logs.append(m), None,
                           None, settle_sec=0,
                           task_budgets={"T1": {"min": 45, "avg": 14.4, "n": 12}})
        orig = rc._tasklist_running
        rc._tasklist_running = lambda name: False
        try:
            with patch.object(rc.subprocess, "Popen"), \
                    patch.object(rc, "_kill", side_effect=lambda *a, **k: None):
                runner.run_all([p1, p2])
        finally:
            rc._tasklist_running = orig
        text = "\n".join(logs)
        self.assertIn("[预算] 单任务超时上限：T1 45 分钟(统计)；T2 45 分钟(手动)", text)


if __name__ == "__main__":
    unittest.main()
