# -*- coding: utf-8 -*-
"""run_stats 回归:从日志估算「正常完整运行」平均耗时 + 时长上限归一化。

口径(与模块 docstring 一致):只统计「全部完成」且队列规模等于最大队列
的运行记录,避免补跑短记录/卡死长记录把平均值带偏。
"""
import os
import sys
import tempfile
import unittest
import datetime

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import log_saver
import run_stats as rs


def write_record(log_dir, date, start_hms, end_hms, result, games, done,
                 record_no=None):
    """用 log_saver 正常管线写入一条运行记录(保证与真实日志同构)。"""
    d = datetime.datetime.strptime(date, "%Y-%m-%d")
    start = datetime.datetime.strptime(start_hms, "%H:%M:%S")
    end = datetime.datetime.strptime(end_hms, "%H:%M:%S")
    tasks = [("游戏%d" % i, "completed" if i <= done else "incomplete")
             for i in range(1, games + 1)]
    now = d.replace(hour=end.hour, minute=end.minute, second=end.second)
    if record_no is None:
        record_no = log_saver.today_record_count(log_dir, now=now) + 1
    record = log_saver.build_run_markdown(record_no, start, end, result,
                                          tasks, ["[log] line"])
    log_saver.append_run_record(log_dir, record, now=now)


class TestParseRecordTitle(unittest.TestCase):
    def test_normal(self):
        parsed = rs.parse_record_title(
            "运行记录 · 第 1 次 · 05:00:15 → 08:04:33 · 部分未完成")
        self.assertIsNotNone(parsed)
        start, end, result = parsed
        self.assertEqual(start.strftime("%H:%M:%S"), "05:00:15")
        self.assertEqual(end.strftime("%H:%M:%S"), "08:04:33")
        self.assertEqual(result, "部分未完成")

    def test_cross_midnight(self):
        """23:59 → 00:25 按跨天计(结束 +1 天)。"""
        start, end, _ = rs.parse_record_title(
            "运行记录 · 第 2 次 · 23:59:01 → 00:25:21 · 全部完成")
        self.assertEqual((end - start).total_seconds(), 26 * 60 + 20)

    def test_invalid(self):
        self.assertIsNone(rs.parse_record_title("运行日志 · 2026-09-29"))
        self.assertIsNone(rs.parse_record_title(""))
        self.assertIsNone(rs.parse_record_title(None))
        self.assertIsNone(rs.parse_record_title(
            "运行记录 · 第 1 次 · 99:00:00 → 08:00:00 · 全部完成"))


class TestEstimate(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log_dir = self.dir.name

    def test_empty_dir(self):
        stats = rs.estimate_stats(self.log_dir)
        self.assertEqual(stats["n"], 0)
        self.assertIsNone(rs.suggest_timeout_min(self.log_dir))
        self.assertIn("暂无", rs.describe_estimate(stats))

    def test_filters_to_normal_full_runs(self):
        """只统计「全部完成」+ 最大队列;补跑短记录与部分未完成不参与。"""
        write_record(self.log_dir, "2026-09-28", "05:00:00", "06:15:00",
                     "completed", games=5, done=5)          # 75 分钟,计入
        write_record(self.log_dir, "2026-09-28", "07:00:00", "07:33:00",
                     "completed", games=5, done=5)          # 33 分钟,计入
        write_record(self.log_dir, "2026-09-29", "05:00:00", "08:20:00",
                     "partial", games=5, done=3)            # 卡死长记录,排除
        write_record(self.log_dir, "2026-09-29", "10:00:00", "10:10:00",
                     "completed", games=2, done=2)          # 补跑小队列,排除
        write_record(self.log_dir, "2026-09-29", "11:00:00", "11:05:00",
                     "stopped", games=5, done=1)            # 用户停止,排除
        stats = rs.estimate_stats(self.log_dir)
        self.assertEqual(stats["n"], 2)
        self.assertEqual(stats["avg"], 54.0)
        self.assertEqual(stats["min"], 33.0)
        self.assertEqual(stats["max"], 75.0)
        self.assertEqual(rs.suggest_timeout_min(self.log_dir), 54)
        self.assertIn("正常完整运行 2 次", rs.describe_estimate(stats))
        self.assertIn("平均 54 分钟", rs.describe_estimate(stats))

    def test_only_small_queues_counts_them_as_full(self):
        """日志里只有小队列记录时,它就是当前最大队列,照常统计。"""
        write_record(self.log_dir, "2026-09-29", "10:00:00", "10:10:00",
                     "completed", games=2, done=2)
        stats = rs.estimate_stats(self.log_dir)
        self.assertEqual(stats["n"], 1)
        self.assertEqual(stats["avg"], 10.0)

    def test_corrupt_file_ignored(self):
        with open(os.path.join(self.log_dir, "2026-09-28.md"), "w",
                  encoding="utf-8") as f:
            f.write("这不是合法的运行日志")
        self.assertEqual(rs.estimate_stats(self.log_dir)["n"], 0)


class TestNormalize(unittest.TestCase):
    def test_invalid_falls_back_to_default(self):
        self.assertEqual(rs.normalize_timeout_min(None, 120), 120)
        self.assertEqual(rs.normalize_timeout_min("", 120), 120)
        self.assertEqual(rs.normalize_timeout_min("  ", 120), 120)
        self.assertEqual(rs.normalize_timeout_min("abc", 120), 120)
        self.assertEqual(rs.normalize_timeout_min(-5, 120), 120)
        self.assertIsNone(rs.normalize_timeout_min("abc"))

    def test_valid_values(self):
        self.assertEqual(rs.normalize_timeout_min(0, 120), 0)      # 显式不限制
        self.assertEqual(rs.normalize_timeout_min(90, 120), 90)
        self.assertEqual(rs.normalize_timeout_min("90", 120), 90)
        self.assertEqual(rs.normalize_timeout_min(90.4, 120), 90)
        self.assertEqual(rs.normalize_timeout_min(99999, 120),
                         rs.MAX_TIMEOUT_MIN)

    def test_resolve_prefers_settings_then_logs_then_fallback(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        write_record(d.name, "2026-09-28", "05:00:00", "06:15:00",
                     "completed", games=5, done=5)   # 平均 75 → 建议 75
        self.assertEqual(rs.resolve_queue_timeout_min({}, d.name), 75)
        self.assertEqual(
            rs.resolve_queue_timeout_min({"queue_timeout_min": 0}, d.name), 0)
        self.assertEqual(
            rs.resolve_queue_timeout_min({"queue_timeout_min": 200}, d.name),
            200)
        # 无日志 → 兜底默认
        d2 = tempfile.TemporaryDirectory()
        self.addCleanup(d2.cleanup)
        self.assertEqual(rs.resolve_queue_timeout_min({}, d2.name),
                         rs.FALLBACK_TIMEOUT_MIN)

    def test_format_minutes(self):
        self.assertEqual(rs.format_minutes(45), "45 分钟")
        self.assertEqual(rs.format_minutes(75), "1 小时 15 分钟")
        self.assertEqual(rs.format_minutes(120), "2 小时")


class TestDirFingerprintCache(unittest.TestCase):
    """目录指纹缓存:设置页/开跑对同一目录的重复统计不再反复读盘解析。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.log_dir = d.name
        self._reads = 0
        self._orig_read = rs._read_log_texts

        def counting(log_dir):
            self._reads += 1
            return self._orig_read(log_dir)

        rs._read_log_texts = counting

    def tearDown(self):
        rs._read_log_texts = self._orig_read
        # 每个测试用独立临时目录,清空缓存避免跨用例串数据
        with rs._collect_lock:
            rs._collect_cache["run"].clear()
            rs._collect_cache["task"].clear()

    def test_unchanged_dir_reads_disk_once(self):
        write_record(self.log_dir, "2026-09-28", "05:00:00", "06:15:00",
                     "completed", games=2, done=2)
        first = rs.collect_run_records(self.log_dir)
        self.assertEqual(self._reads, 1)
        # 设置页同一次 refresh 里 resolve + estimate 各调一遍 → 第二遍命中缓存
        rs.resolve_queue_timeout_min({}, self.log_dir)
        rs.estimate_stats(self.log_dir)
        self.assertEqual(self._reads, 1, "目录未变不应重复读盘解析")
        self.assertEqual(rs.collect_run_records(self.log_dir), first)

    def test_new_log_invalidates_cache(self):
        write_record(self.log_dir, "2026-09-28", "05:00:00", "06:15:00",
                     "completed", games=2, done=2)
        rs.collect_run_records(self.log_dir)
        # 新一轮日志落盘(mtime/size 变化) → 指纹变化 → 重新读取
        write_record(self.log_dir, "2026-09-29", "05:00:00", "05:30:00",
                     "completed", games=2, done=2)
        records = rs.collect_run_records(self.log_dir)
        self.assertEqual(self._reads, 2)
        self.assertEqual(len(records), 2)

    def test_run_and_task_kinds_cached_independently(self):
        write_record(self.log_dir, "2026-09-28", "05:00:00", "06:15:00",
                     "completed", games=2, done=2)
        rs.collect_run_records(self.log_dir)
        rs.collect_task_records(self.log_dir)
        self.assertEqual(self._reads, 2, "两类口径各自行缓存")
        rs.collect_run_records(self.log_dir)
        rs.collect_task_records(self.log_dir)
        self.assertEqual(self._reads, 2, "两类口径都命中各自缓存")


if __name__ == "__main__":
    unittest.main()
