# -*- coding: utf-8 -*-
import os
import json
import sys
import tempfile
import time
import unittest
import unittest.mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import log_watcher as lw


def _write_gbk(path, text):
    with open(path, "wb") as f:
        f.write(text.encode("gbk"))


def _append_gbk(path, text):
    with open(path, "ab") as f:
        f.write(text.encode("gbk"))


class TestResolveLogFile(unittest.TestCase):
    def test_direct_path_exists(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.log")
            _write_gbk(p, "x")
            self.assertEqual(lw.resolve_log_file(p), p)

    def test_direct_path_missing(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "nope.log")
            self.assertIsNone(lw.resolve_log_file(p))

    def test_glob_picks_latest(self):
        with tempfile.TemporaryDirectory() as d:
            a = os.path.join(d, "a.log")
            b = os.path.join(d, "b.log")
            _write_gbk(a, "x")
            _write_gbk(b, "yy")
            os.utime(a, (1, 1))
            os.utime(b, (2, 2))
            self.assertEqual(lw.resolve_log_file(os.path.join(d, "*.log")), b)

    def test_empty_pattern(self):
        self.assertIsNone(lw.resolve_log_file(""))


class TestScriptLogWatcher(unittest.TestCase):
    def test_only_fresh_game_launch_line_is_a_process_witness(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "run.log")
            old = r"C:\Games\old\ZenlessZoneZero.exe"
            current = r"E:\Games\ZenlessZoneZero Game\ZenlessZoneZero.exe"
            _write_gbk(p, "[04:00:00] [INFO]: 尝试自动启动游戏 路径为 " + old + "\n")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk")
            self.assertTrue(w.start())
            w.poll()
            self.assertIsNone(w.game_launch_path)
            self.assertEqual(w.game_launch_sequence, 0)
            _append_gbk(p, "[05:00:39] [INFO]: 尝试自动启动游戏 路径为 " + current + "\n")
            w.poll()
            self.assertEqual(w.game_launch_path, current)
            self.assertEqual(w.game_launch_sequence, 1)
            w.poll()
            self.assertEqual(w.game_launch_sequence, 1)
            _append_gbk(p, "[05:30:39] [INFO]: 尝试自动启动游戏 路径为 " + current + "\n")
            w.poll()
            self.assertEqual(w.game_launch_sequence, 2)

    def test_classify_daily_and_stamina_gbk(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "run.log")
            _write_gbk(p, "2026-08-02 | INFO | 开始\n")
            w = lw.ScriptLogWatcher(
                log_file=p, encoding="gbk",
                daily_done_patterns=["每日实训已完成"],
                daily_pending_patterns=["未检测到每日实训奖励"],
                stamina_patterns=["开拓力"])
            self.assertTrue(w.start())
            w.poll()  # 已有内容不重复读
            _append_gbk(p, "2026-08-02 | INFO | 未检测到每日实训奖励\n"
                            "2026-08-02 | INFO | 开拓力: 36/300\n"
                            "2026-08-02 | INFO | 开拓力剩余36/300\n"
                            "2026-08-02 | INFO | 每日实训已完成\n"
                            "2026-08-02 | INFO | 开拓力剩余69/300\n")
            w.poll()
            result = w.finish()
            self.assertTrue(any("每日实训已完成" in line for line in result["daily_done"]))
            self.assertTrue(any("未检测到每日实训奖励" in line for line in result["daily_pending"]))
            # 体力只保留最新一条
            self.assertEqual(len(result["stamina"]), 1)
            self.assertIn("69/300", result["stamina"][0])
            # 完成与失败关键词同时命中时按已完成处理（崩铁脚本的正常行为）
            self.assertEqual(result["task_status"], lw.TASK_COMPLETED)

    def test_stamina_latest_wins_over_done(self):
        """体力行出现多次只留最新；先命中体力后命中其他分类互不干扰。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.log")
            _write_gbk(p, "")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk",
                                    daily_done_patterns=["完成"],
                                    stamina_patterns=["体力"])
            w.start()
            _append_gbk(p, "体力: 10\n每日完成\n体力: 99\n")
            w.poll()
            result = w.finish()
            self.assertEqual(len(result["stamina"]), 1)
            self.assertIn("99", result["stamina"][0])
            self.assertEqual(len(result["daily_done"]), 1)

    def test_rotation_detects_truncated_replacement(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "run.log")
            _write_gbk(p, "很长很长的旧日志内容，超过新文件长度\n")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk",
                                    daily_done_patterns=["完成"])
            self.assertTrue(w.start())
            # 模拟轮转：日志被清空并重写为更短的新内容（旧 offset 大于新大小）
            _write_gbk(p, "今日日常完成\n")
            w.poll()
            result = w.finish()
            self.assertTrue(any("今日日常完成" in line for line in result["daily_done"]))

    def test_missing_file_stays_pending_then_follows(self):
        """日志文件启动时不存在:进入待跟随态,文件出现后自动从头监控。

        固定路径的首次运行(脚本还没写过日志)、脚本启动时先删旧日志再建
        新文件的窗口期都会踩中;旧实现此时直接放弃监控,整轮任务的完成
        判定/奖励提取/finish_on_done/idle_close 全部失效。
        """
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "fresh.log")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk",
                                    daily_done_patterns=["已完成"])
            self.assertTrue(w.start())          # 待跟随态也算就绪
            self.assertIsNone(w.path)
            w.poll()
            self.assertIsNone(w.path)           # 文件还没出现:保持待跟随
            self.assertEqual(w.finish()["daily_done"], [])
            # watcher 独立契约:配了完成关键词没看到完成行=incomplete;
            # 「整轮没出现文件不硬判未完成」由 runner 的 path-is-None 守卫保证
            self.assertEqual(w.finish()["task_status"], "incomplete")
            # 脚本创建日志文件并写入
            _write_gbk(p, "09-01 08:00:00 | 日常任务已完成\n")
            w.poll()
            self.assertEqual(w.path, p)
            result = w.finish()
            self.assertTrue(any("日常任务已完成" in line for line in result["daily_done"]))
            self.assertEqual(result["task_status"], "completed")

    def test_pending_glob_follows_new_file_from_beginning(self):
        """glob 目录初始为空(March7th/BetterGI 首跑形态):新建日志被从头监控。"""
        with tempfile.TemporaryDirectory() as d:
            w = lw.ScriptLogWatcher(log_file=os.path.join(d, "*.log"),
                                    encoding="gbk", daily_done_patterns=["已完成"])
            self.assertTrue(w.start())
            self.assertIsNone(w.path)     # 目录里还没有任何日志
            p = os.path.join(d, "2026-10-23.log")
            _write_gbk(p, "[10:00:00] 日常任务已完成\n")
            w.poll()
            self.assertEqual(w.path, p)
            result = w.finish()
            self.assertTrue(any("日常任务已完成" in line for line in result["daily_done"]))

    def test_utf8_auto_decode(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "u.log")
            _write_gbk(p, "")
            w = lw.ScriptLogWatcher(log_file=p, encoding="auto",
                                    daily_done_patterns=["已完成"])
            self.assertTrue(w.start())
            with open(p, "a", encoding="utf-8") as f:
                f.write("2026-08-02 | INFO | 日常任务已完成\n")
            w.poll()
            result = w.finish()
            self.assertTrue(any("日常任务已完成" in line for line in result["daily_done"]))

    def test_dedup_keep_order(self):
        lines = ["a", "b", "a", "c"]
        self.assertEqual(lw._dedup_keep_order(lines), ["a", "b", "c"])

    def test_invalid_regex_falls_back_to_literal(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.log")
            _write_gbk(p, "")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk",
                                    daily_done_patterns=["[invalid"])
            self.assertTrue(w.start())
            _append_gbk(p, "line with [invalid\n")
            w.poll()
            result = w.finish()
            self.assertEqual(len(result["daily_done"]), 1)

    def test_json_regex_pattern(self):
        """MAA 日志 JSON 行：正则含转义引号。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "maa.log")
            _write_gbk(p, "")
            w = lw.ScriptLogWatcher(
                log_file=p, encoding="auto",
                daily_done_patterns=['TaskChainCompleted.*"taskchain":"Award"'],
                stamina_patterns=["Current Sanity: \\d+"])
            w.start()
            _append_gbk(p, 'Assistant::append_callback | TaskChainCompleted {"taskchain":"Award","taskid":6}\n'
                            'Current Sanity: 82 , Max Sanity: 205\n')
            w.poll()
            result = w.finish()
            self.assertEqual(len(result["daily_done"]), 1)
            self.assertIn("82", result["stamina"][0])

    def test_line_split_across_polls_not_missed_or_misread(self):
        """一行日志被两次 poll 截断：不误报也不漏报。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "split.log")
            _write_gbk(p, "")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk",
                                    daily_done_patterns=["每日实训已完成"])
            self.assertTrue(w.start())
            _append_gbk(p, "2026-08-02 | INFO | 每日实训")
            w.poll()  # 只写了半行：半行被缓存，不参与分类
            self.assertEqual(w._daily_done, [])
            _append_gbk(p, "已完成\n")
            w.poll()
            result = w.finish()
            self.assertEqual(len(result["daily_done"]), 1)

    def test_multibyte_char_split_across_polls_utf8(self):
        """utf-8 三字节汉字被 chunk 边界截断：不产生乱码、正常匹配。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "mb.log")
            _write_gbk(p, "")
            w = lw.ScriptLogWatcher(log_file=p, encoding="utf-8",
                                    daily_done_patterns=["已完成"])
            w.start()
            full = "任务已完成".encode("utf-8")
            with open(p, "ab") as f:
                f.write(full[:7])  # 截断在「已」的第二个字节处
            w.poll()
            with open(p, "ab") as f:
                f.write(full[7:])
            w.poll()
            result = w.finish()
            self.assertEqual(len(result["daily_done"]), 1)
            self.assertNotIn("\ufffd", result["daily_done"][0])

    def test_multibyte_char_split_across_polls_gbk(self):
        """gbk 双字节汉字被 chunk 边界截断：正常匹配。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "mbg.log")
            _write_gbk(p, "")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk",
                                    daily_done_patterns=["已完成"])
            w.start()
            full = "日常已完成".encode("gbk")
            with open(p, "ab") as f:
                f.write(full[:5])  # 截断在「已」的引导字节处
            w.poll()
            with open(p, "ab") as f:
                f.write(full[5:])
            w.poll()
            result = w.finish()
            self.assertEqual(len(result["daily_done"]), 1)

    def test_rotation_new_file_larger_than_offset(self):
        """日志被替换成更大的新文件：从新文件开头重读（旧实现会漏掉开头）。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "rot.log")
            newp = os.path.join(d, "new.log")
            _write_gbk(p, "旧日志内容，用于占满 offset\n")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk",
                                    daily_done_patterns=["新任务已完成"])
            self.assertTrue(w.start())
            # 新文件比旧 offset 更大，且匹配行位于旧 offset 之前
            _write_gbk(newp, "新任务已完成\n" + "x" * 100)
            os.replace(newp, p)
            w.poll()
            result = w.finish()
            self.assertTrue(any("新任务已完成" in line for line in result["daily_done"]))

    def test_finish_caps_per_category_and_reports_truncation(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "cap.log")
            _write_gbk(p, "")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk",
                                    daily_done_patterns=["完成"], max_per_category=5)
            w.start()
            _append_gbk(p, "".join("第%d次完成\n" % i for i in range(12)))
            w.poll()
            result = w.finish()
            self.assertEqual(len(result["daily_done"]), 5)
            self.assertTrue(result["truncated"]["daily_done"])
            self.assertIn("第11次完成", result["daily_done"][-1])
            self.assertFalse(result["truncated"]["stamina"])

class TestResolveTaskStatus(unittest.TestCase):
    def test_no_patterns_unknown(self):
        self.assertEqual(
            lw.resolve_task_status([], [], done_configured=False, pending_configured=False),
            lw.TASK_UNKNOWN)

    def test_done_wins_when_both_hit(self):
        """崩铁完成后会补打「未检测到奖励」，应判已完成。"""
        self.assertEqual(
            lw.resolve_task_status(["每日实训已完成"], ["未检测到每日实训奖励"],
                                   done_configured=True, pending_configured=True),
            lw.TASK_COMPLETED)

    def test_done_configured_but_missing_is_incomplete(self):
        self.assertEqual(
            lw.resolve_task_status([], [], done_configured=True, pending_configured=True),
            lw.TASK_INCOMPLETE)

    def test_only_failure_configured_and_clean_is_completed(self):
        """MaaEnd / OneDragon 只配失败关键词：没有失败行就是已完成。"""
        self.assertEqual(
            lw.resolve_task_status([], [], done_configured=False, pending_configured=True),
            lw.TASK_COMPLETED)

    def test_only_failure_configured_and_hit_is_incomplete(self):
        self.assertEqual(
            lw.resolve_task_status([], ["执行失败"],
                                   done_configured=False, pending_configured=True),
            lw.TASK_INCOMPLETE)

    def test_done_only_missing_is_incomplete(self):
        self.assertEqual(
            lw.resolve_task_status([], [], done_configured=True, pending_configured=False),
            lw.TASK_INCOMPLETE)


class TestFollowGuardAndReadCap(unittest.TestCase):
    """轮转跟随守卫（防旧文件被触碰后整份误读）与单次读取上限。"""

    def test_should_follow_rejects_old_file_when_current_alive(self):
        """候选文件创建时间早于本次运行开始：不跟随（防外部触碰旧文件）。"""
        with tempfile.TemporaryDirectory() as d:
            cur = os.path.join(d, "cur.log")
            old = os.path.join(d, "old.log")
            _write_gbk(cur, "x")
            _write_gbk(old, "y")
            w = lw.ScriptLogWatcher(log_file=os.path.join(d, "*.log"))
            w.path = cur
            w._started_at = time.time()
            with unittest.mock.patch("os.path.getctime", return_value=w._started_at - 100):
                self.assertFalse(w._should_follow(old))
            # 候选是本次运行期间创建的（ctime 晚于 start）→ 跟随
            self.assertTrue(w._should_follow(old))
            # 当前文件已不存在 → 必须跟随，否则监控中断
            os.remove(cur)
            with unittest.mock.patch("os.path.getctime", return_value=w._started_at - 100):
                self.assertTrue(w._should_follow(old))

    def test_poll_keeps_following_current_when_only_old_file_touched(self):
        """运行中旧文件被触碰成为 mtime 最新：不切过去，继续读当前文件。"""
        with tempfile.TemporaryDirectory() as d:
            cur = os.path.join(d, "cur.log")
            old = os.path.join(d, "old.log")
            _write_gbk(cur, "")
            _write_gbk(old, "旧任务已完成\n")
            os.utime(old, (1, 1))
            w = lw.ScriptLogWatcher(log_file=os.path.join(d, "*.log"), encoding="gbk",
                                    daily_done_patterns=["任务已完成"])
            w.start()
            self.assertTrue(w.path.endswith("old.log") or w.path.endswith("cur.log"))
            w.path = cur          # 模拟已锁定当前文件
            w._offset = 0
            _append_gbk(cur, "新任务已完成\n")
            os.utime(old, (time.time() + 10,) * 2)  # 旧文件 mtime 被外部刷新到最新
            real_ctime = os.path.getctime
            with unittest.mock.patch(
                    "os.path.getctime",
                    side_effect=lambda p: w._started_at - 100 if p == old else real_ctime(p)):
                w.poll()
            result = w.finish()
            # 未切到 old.log：旧日志里的「旧任务已完成」没有混进来
            self.assertEqual(len(result["daily_done"]), 1)
            self.assertIn("新任务已完成", result["daily_done"][0])
            self.assertTrue(all("旧任务" not in line for line in result["daily_done"]))

    def test_poll_follows_genuinely_new_file(self):
        """脚本运行期间创建的新日志文件正常跟随（守卫不误伤）。"""
        with tempfile.TemporaryDirectory() as d:
            stale = os.path.join(d, "2026-09-10-1.log")
            fresh = os.path.join(d, "2026-09-11-1.log")
            _write_gbk(stale, "旧会话内容\n")
            os.utime(stale, (1, 1))
            w = lw.ScriptLogWatcher(log_file=os.path.join(d, "*.log"), encoding="gbk",
                                    daily_done_patterns=["收尾任务已提交"])
            w.start()
            self.assertTrue(w.path.endswith("2026-09-10-1.log"))
            _write_gbk(fresh, "收尾任务已提交\n")
            w.poll()
            result = w.finish()
            self.assertEqual(len(result["daily_done"]), 1)
            self.assertTrue(w.path.endswith("2026-09-11-1.log"))

    def test_poll_read_capped_and_catches_up(self):
        """单次 poll 读入量受上限约束，后续 poll 分批消化不丢行。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "big.log")
            _write_gbk(p, "")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk",
                                    daily_done_patterns=["任务已完成"])
            w.start()
            payload = "前缀内容" * 20 + "任务已完成\n"
            _append_gbk(p, payload)
            size = os.path.getsize(p)
            with unittest.mock.patch.object(lw, "MAX_POLL_READ", 8):
                w.poll()
                self.assertLess(w._offset, size)   # 首次只读入上限字节
                while w._offset < size:             # 分批追上剩余增量
                    w.poll()
            result = w.finish()
            self.assertEqual(len(result["daily_done"]), 1)
            self.assertEqual(w._offset, size)

    def test_decode_lossy_prefers_configured_encoding(self):
        """残留字节按配置编码容错解码，不再硬编码 utf-8。"""
        gbk_bytes = "完成".encode("gbk")
        self.assertEqual(lw._decode_lossy(gbk_bytes, ["gbk"]), "完成")
        self.assertIn("\ufffd", lw._decode_lossy(gbk_bytes[:1], ["gbk"]))
        utf8_bytes = "完成".encode("utf-8")
        self.assertEqual(lw._decode_lossy(utf8_bytes, ["utf-8", "gbk"]), "完成")


class TestRewardPatterns(unittest.TestCase):
    """reward_patterns：数量行提取 + 汇总行压缩聚合。"""

    def test_maa_stage_drops_aggregated(self):
        """MAA StageDrops JSON 行提取 itemName/quantity 并跨行累计。"""
        drops1 = ('[2026-09-30 05:42:23.660][INF] StageDropsTask {"drops":['
                  '{"itemName":"龙门币","quantity":40000},'
                  '{"itemName":"声望","quantity":1728}],"stage":{"stageCode":"CE-6"}}')
        drops2 = ('[2026-09-30 05:43:00.000][INF] StageDropsTask {"drops":['
                  '{"itemName":"龙门币","quantity":20000}],"stage":{"stageCode":"CE-6"}}')
        compact = lw.compact_reward_lines([drops1, drops2])
        self.assertEqual(compact, ["龙门币×60000", "声望×1728"])

    def test_plain_line_stripped_and_deduped(self):
        """普通数量行去时间戳/级别前缀、指令行只留结果、去重后保留。"""
        lines = ["[05:29:57,424] 开拓力剩余26/300",
                 "2026-09-30 05:38:06 | INFO | 指令[体力刷本] 执行成功 返回状态 剩余电量 48",
                 "05:38:06 | 剩余电量 48"]
        self.assertEqual(lw.compact_reward_lines(lines),
                         ["开拓力剩余26/300", "剩余电量 48"])

    def test_max_items_cap(self):
        out = lw.compact_reward_lines(
            ['{"itemName":"甲","quantity":1}', '{"itemName":"乙","quantity":2}',
             '{"itemName":"丙","quantity":3}', '{"itemName":"丁","quantity":4}',
             '{"itemName":"戊","quantity":5}'], max_items=4)
        self.assertEqual(len(out), 4)
        self.assertEqual(out[0], "甲×1")

    def test_watcher_collects_reward_and_keeps_stamina(self):
        """同一行可同时命中 reward 与 stamina（互不抢占）；task_status 不受影响。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "run.log")
            _write_gbk(p, "start\n")
            w = lw.ScriptLogWatcher(
                log_file=p, encoding="gbk",
                stamina_patterns=["开拓力剩余"],
                reward_patterns=[r"开拓力剩余\d+/\d+", "StageDropsTask"])
            self.assertTrue(w.start())
            w.poll()
            _append_gbk(p, "05:29 | 开拓力剩余26/300\n"
                            "05:42 | StageDropsTask {\"itemName\":\"龙门币\",\"quantity\":40000}\n")
            w.poll()
            result = w.finish()
            self.assertEqual(len(result["stamina"]), 1)
            self.assertIn("26/300", result["stamina"][0])
            self.assertEqual(result["reward_compact"],
                             ["龙门币×40000", "开拓力剩余26/300"])
            self.assertEqual(result["task_status"], lw.TASK_UNKNOWN)

    def test_no_reward_patterns_nothing_collected(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "run.log")
            _write_gbk(p, "start\n")
            w = lw.ScriptLogWatcher(log_file=p, encoding="utf-8",
                                    daily_done_patterns=["完成"])
            self.assertTrue(w.start())
            w.poll()
            _append_gbk(p, "StageDropsTask {\"itemName\":\"龙门币\",\"quantity\":1}\n")
            w.poll()
            result = w.finish()
            self.assertEqual(result["reward"], [])
            self.assertEqual(result["reward_compact"], [])



class TestDoneEvidence(unittest.TestCase):
    def test_has_done_evidence(self):
        from log_watcher import ScriptLogWatcher
        w = ScriptLogWatcher(daily_done_patterns=["tasks-completed"])
        self.assertFalse(w.has_done_evidence())
        w._classify_line("2026-10-01 08:03:35 DEBUG [App] kind: tasks-completed")
        self.assertTrue(w.has_done_evidence())
        self.assertFalse(w.has_pending_evidence())


class TestIdleTracking(unittest.TestCase):
    """idle_seconds：距最后一次读到新内容的秒数（供执行引擎判「跑完静默」）。"""

    def test_anchored_at_start(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.log")
            _write_gbk(p, "旧内容\n")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk")
            self.assertEqual(w.idle_seconds(), 0.0)  # 尚未 start
            w.start()
            self.assertLess(w.idle_seconds(), 5.0)

    def test_new_output_resets_idle(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.log")
            _write_gbk(p, "旧内容\n")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk",
                                    daily_done_patterns=["每日实训已完成"])
            w.start()
            # 模拟已静默 400 秒
            w._last_activity -= 400
            self.assertGreaterEqual(w.idle_seconds(), 400)
            _append_gbk(p, "2026-10-08 08:45:22 | INFO | 每日实训已完成\n")
            w.poll()
            self.assertLess(w.idle_seconds(), 5.0)
            self.assertTrue(w.has_done_evidence())

    def test_poll_without_new_data_keeps_idle(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.log")
            _write_gbk(p, "旧内容\n")
            w = lw.ScriptLogWatcher(log_file=p, encoding="gbk")
            w.start()
            w._last_activity -= 300
            w.poll()  # 无新内容：静默计时不应被刷新
            self.assertGreaterEqual(w.idle_seconds(), 300)


class TestMaaEndTwoAccounts(unittest.TestCase):
    def make_watcher(self, folder):
        app = os.path.join(folder, "app.log")
        task = os.path.join(folder, "maafw.log")
        service = os.path.join(folder, "go-service.log")
        for path in (app, task, service):
            open(path, "w", encoding="utf-8").close()
        watcher = lw.MaaEndLogWatcher(
            daily_plan=(False, False),
            log_file=app, task_log_file=task, service_log_file=service,
            daily_done_patterns=["收到停止自身请求", "kind: tasks-completed"],
            daily_pending_patterns=["任务启动失败"])
        watcher.start()
        return watcher, app, task, service

    @staticmethod
    def append(path, text):
        with open(path, "a", encoding="utf-8") as file:
            file.write(text + "\n")

    @staticmethod
    def success(entry, task_id):
        return ('[INF] [msg=Tasker.Task.Succeeded] '
                '[details={"entry":"%s","task_id":%d}]' % (entry, task_id))

    def test_active_controller_daily_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            os.mkdir(os.path.join(folder, "config"))
            path = os.path.join(folder, "config", "mxu-MaaEnd.json")
            launcher = os.path.join(folder, "MaaEnd.exe")
            self.assertTrue(lw.maaend_daily_plan(launcher)[1])
            daily = {"taskName": "DailyRewards", "enabled": True}
            switch = {"taskName": "AccountSwitch", "enabled": True}
            disabled = {"enabledByController": {"PC": False, "Cloud": True}}
            tasks = [switch, daily, dict(switch, **disabled), dict(daily, **disabled)]
            config = {"lastActiveInstanceId": "current", "instances": [
                {"id": "unused", "tasks": [daily, switch, daily]},
                {"id": "current", "controllerName": "PC", "tasks": tasks}]}

            def read_plan():
                with open(path, "w", encoding="utf-8-sig") as file:
                    json.dump(config, file)
                return lw.maaend_daily_plan(launcher)

            self.assertEqual(read_plan(), ((True,), ""))
            tasks[:] = [daily, switch, daily, switch, daily]
            self.assertEqual(read_plan(), ((False, True, True), ""))
            tasks.clear()
            self.assertTrue(read_plan()[1])
            config["lastActiveInstanceId"] = "stale"
            self.assertTrue(read_plan()[1])

    def test_dynamic_plan_and_queue_end(self):
        for plan, events, expected in [
                ((False,), "D", True), ((True,), "SD", True), ((True,), "D", False),
                ((True, True), "SDD", False), ((False, True), "DSD", True),
                ((False, True, True), "DSDSD", True), ((), "SD", False),
                ((True,), "FSD", False), ((True,), "", False)]:
            with self.subTest(plan=plan, events=events), tempfile.TemporaryDirectory() as folder:
                app = os.path.join(folder, "app.log")
                task = os.path.join(folder, "maafw.log")
                watcher = lw.MaaEndLogWatcher(log_file=app, task_log_file=task,
                                             daily_plan=plan, daily_done_patterns=["收尾"])
                watcher.start()
                for num, event in enumerate(events, 1):
                    line = self.success("DailyRewardStart" if event == "D" else "AccountSwitchStart", num)
                    if event == "F":
                        line = line.replace("Succeeded", "Failed")
                    self.append(task, line)
                    self.append(task, line)
                watcher.poll()
                self.assertFalse(watcher.has_done_evidence())
                self.append(app, "收尾")
                watcher.poll()
                self.assertEqual(watcher.has_done_evidence(), expected)
                result = watcher.finish()
                self.assertEqual(result["task_status"], lw.TASK_COMPLETED if expected else lw.TASK_INCOMPLETE)
                if expected:
                    self.assertIn("%d/%d" % (len(plan), len(plan)), result["daily_done"][-1])

    def test_self_stop_without_both_accounts_is_incomplete(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            self.append(task, self.success("AccountSwitchStart", 1))
            self.append(task, self.success("DailyRewardStart", 2))
            self.append(app, "收到停止自身请求")
            watcher.poll()
            self.assertFalse(watcher.has_done_evidence())
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_INCOMPLETE)
            self.assertIn("1/2", result["daily_pending"][0])

    def test_two_distinct_account_runs_and_queue_end_complete(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            for task_id, entry in enumerate(("AccountSwitchStart", "DailyRewardStart",
                                             "AccountSwitchStart", "DailyRewardStart"), 1):
                self.append(task, self.success(entry, task_id))
                self.append(task, self.success(entry, task_id))  # MAA 多进程重复事件
            watcher.poll()
            self.assertFalse(watcher.has_done_evidence())
            self.append(app, "收到停止自身请求")
            watcher.poll()
            self.assertTrue(watcher.has_done_evidence())
            self.assertEqual(watcher.finish()["task_status"], lw.TASK_COMPLETED)

    def test_real_failure_shape_beats_tasker_success_and_self_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, service = self.make_watcher(folder)
            self.append(task, self.success("AccountSwitchStart", 200000001))
            self.append(task, '[INF] [msg=Node.PipelineNode.Failed] '
                              '[details={"name":"AccountSwitchStart","task_id":200000001}]')
            self.append(service, '{"level":"error","entry":"AccountSwitchStart",'
                                 '"stop_task":true,"width":2560,"height":1380,'
                                 '"message":"resolution check failed"}')
            self.append(app, "收到停止自身请求")
            watcher.poll()
            self.assertTrue(watcher.has_pending_evidence())
            self.assertTrue(watcher.has_abort_evidence())
            self.assertFalse(watcher.has_done_evidence())
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_INCOMPLETE)
            self.assertIn("2560×1380", " ".join(result["daily_pending"]))

    def test_account_switch_failure_leaves_queue_running(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            self.append(task, '[INF] [msg=Tasker.Task.Failed] '
                              '[details={"task_id":200000001,"entry":"AccountSwitchStart"}]')
            watcher.poll()
            self.assertTrue(watcher.has_pending_evidence())
            self.assertFalse(watcher.has_abort_evidence())
            self.assertFalse(watcher.has_done_evidence())
            self.append(task, self.success("DailyRewardStart", 200000012))
            self.append(app, "收到停止自身请求")
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_INCOMPLETE)
            self.assertIn("1/2", " ".join(result["daily_pending"]))

    def test_first_account_daily_without_switch_counts_today_replay(self):
        """2026-10-25 真实形态回放：账号1开局即在线（无切号事件）日常成功，
        切到账号2后其日常成功 → 应判双账号完成；旧"切号→日常"配对会把
        首轮漏掉、误报 1/2。"""
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            # 06:17:59 账号1日常成功（队列里它前面只有启动等任务，没有切号）
            self.append(task, self.success("DailyRewardStart", 200000012))
            self.append(task, self.success("DailyRewardStart", 200000012))  # 双进程重复事件
            # 06:19:08 切到账号2
            self.append(task, self.success("AccountSwitchStart", 200000013))
            # 06:32:21 账号2日常成功
            self.append(task, self.success("DailyRewardStart", 200000019))
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            self.assertTrue(watcher.has_done_evidence())
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_COMPLETED)
            self.assertEqual(result["daily_pending"], [])

    def test_second_account_daily_missing_is_incomplete(self):
        """账号1日常成功、切号成功，但账号2日常未跑完队列即收尾 → 1/2。"""
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            self.append(task, self.success("DailyRewardStart", 200000012))
            self.append(task, self.success("AccountSwitchStart", 200000013))
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            self.assertFalse(watcher.has_done_evidence())
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_INCOMPLETE)
            self.assertIn("1/2", " ".join(result["daily_pending"]))

    def test_failed_daily_task_id_excluded_from_count(self):
        """根节点失败的日常任务编号即便伴随成功事件也不计数（防假成功）。"""
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            self.append(task, self.success("DailyRewardStart", 200000012))
            self.append(task, '[INF] [msg=Node.PipelineNode.Failed] '
                              '[details={"name":"DailyRewardStart","task_id":200000012}]')
            self.append(task, self.success("AccountSwitchStart", 200000013))
            self.append(task, self.success("DailyRewardStart", 200000019))
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_INCOMPLETE)
            self.assertIn("1/2", " ".join(result["daily_pending"]))

    def test_task_log_rotation_keeps_events_across_renames(self):
        """maafw.log 运行中轮转（改名+重建）：轮转前后的事件都计入。

        MaaEnd 高频日志约 5 分钟轮转一次（2026-10-25 一轮换装转了 8 次），
        轮转跟随若丢事件会漏判账号。
        """
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            self.append(task, self.success("DailyRewardStart", 200000012))
            watcher.poll()
            # 轮转：旧内容改名归档，新建同名文件继续写
            os.replace(task, os.path.join(folder,
                                          "maafw.bak.2026.10.25-06.21.58.720.log"))
            open(task, "w", encoding="utf-8").close()
            self.append(task, self.success("AccountSwitchStart", 200000013))
            self.append(task, self.success("DailyRewardStart", 200000019))
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            self.assertTrue(watcher.has_done_evidence())
            self.assertEqual(watcher.finish()["task_status"], lw.TASK_COMPLETED)

    def test_rotation_backlog_recovered_from_renamed_archive(self):
        """轮转瞬间未 poll 的积压行随旧文件一起改名归档——必须从归档找回。

        runner 轮询间隔 5 秒，maafw.log 高频轮转时这段窗口里的任务事件
        只存在于归档文件中；不找回就会漏判账号（2026-10-25 排查时确认
        一次运行轮转了 8 次，窗口风险真实存在）。
        """
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            # 模拟 5 秒积压：账号1日常成功已写盘，但尚未 poll
            self.append(task, self.success("DailyRewardStart", 200000012))
            # 轮转在 poll 之前发生：归档 + 新建
            os.replace(task, os.path.join(folder,
                                          "maafw.bak.2026.10.25-06.21.58.000.log"))
            open(task, "w", encoding="utf-8").close()
            self.append(task, self.success("AccountSwitchStart", 200000013))
            self.append(task, self.success("DailyRewardStart", 200000019))
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            self.assertTrue(watcher.has_done_evidence())
            self.assertEqual(watcher.finish()["task_status"], lw.TASK_COMPLETED)

    def test_delayed_gzip_rotation_recovers_only_current_run(self):
        from datetime import datetime, timedelta
        import gzip

        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            self.append(task, self.success("DailyRewardStart", 200000008))
            watcher.poll()
            archive = os.path.join(folder, "maafw.bak.2026.11.30-19.10.18.198.log.gz")
            os.remove(task)
            self.append(task, "[new live log]")
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            self.assertFalse(watcher.has_done_evidence())

            now = datetime.now()
            with gzip.open(archive, "wt", encoding="utf-8") as file:
                for when, task_id in ((now - timedelta(days=1), 100000002), (now, 200000014)):
                    ts = when.isoformat(sep=" ", timespec="milliseconds")
                    file.write(f"[{ts}] {self.success('DailyRewardStart', task_id)}\n")
            watcher.poll()
            watcher.poll()
            self.assertEqual(watcher._completed_accounts(), 2)
            self.assertEqual(watcher.finish()["task_status"], lw.TASK_COMPLETED)

    def test_stale_archive_from_previous_run_not_drained(self):
        """上次运行留下的旧归档（mtime 早于本次监控开始）不得注入本次判定。

        若某天轮转改为原地清空式（不再产生新归档），目录里更大的旧归档
        会被误当续读目标，把昨天的成功事件行注入今天——守卫按 mtime
        只认本次运行期间写过的归档。
        """
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            # 本次运行先积累较大 offset（截短后 size < offset 才会触发轮转）
            with open(task, "a", encoding="utf-8") as f:
                for _ in range(30):
                    f.write("本次运行噪声行 " + "x" * 200 + "\n")
            watcher.poll()
            # 上次运行的"大归档"：比 offset 长,尾部含昨天的两轮日常成功，
            # mtime 回拨 1 小时（早于本次监控开始）
            stale = os.path.join(folder, "maafw.bak.2026-10-24-22.00.00.000.log")
            with open(stale, "w", encoding="utf-8") as f:
                for _ in range(50):
                    f.write("旧噪声行 " + "x" * 200 + "\n")
                f.write(self.success("DailyRewardStart", 100000001) + "\n")
                f.write(self.success("DailyRewardStart", 100000002) + "\n")
            old = time.time() - 3600
            os.utime(stale, (old, old))
            # 本次轮转为原地清空式：文件被截短，未产生新归档
            open(task, "w", encoding="utf-8").close()
            self.append(task, self.success("DailyRewardStart", 200000012))
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            result = watcher.finish()
            # 只有本次的 1 轮：旧归档的两轮不得注入，否则会误判完成
            self.assertEqual(result["task_status"], lw.TASK_INCOMPLETE)
            self.assertIn("1/2", " ".join(result["daily_pending"]))


class TestMaaEndFailureSources(unittest.TestCase):
    make_watcher = TestMaaEndTwoAccounts.make_watcher
    append = staticmethod(TestMaaEndTwoAccounts.append)
    success = staticmethod(TestMaaEndTwoAccounts.success)

    def make_client_watcher(self, folder, old_client_text=""):
        app = os.path.join(folder, "app.log")
        task = os.path.join(folder, "maafw.log")
        service = os.path.join(folder, "go-service.log")
        client = os.path.join(folder, "mxu-tauri.log")
        for path in (app, task, service):
            open(path, "w", encoding="utf-8").close()
        with open(client, "w", encoding="utf-8") as file:
            file.write(old_client_text)
        watcher = lw.MaaEndLogWatcher(
            daily_plan=(False, False),
            log_file=app, task_log_file=task, service_log_file=service,
            client_log_file=client,
            daily_done_patterns=["收到停止自身请求", "kind: tasks-completed"])
        watcher.start()
        return watcher, app, task, service, client

    @staticmethod
    def client_failure(clock, task_id, name):
        return ('[2026-10-27][%s][INFO][mxu_lib::commands::telemetry] '
                '[telemetry] task failure event_id=redacted run_id=redacted '
                'task_id=%d task=%s' % (clock, task_id, name))

    def test_20261027_zero_daily_success_replay_keeps_failure_reason(self):
        """19 点实际失败形态：框架日志缺失，客户端仍保留逐任务失败。"""
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, _, _, client = self.make_client_watcher(folder)
            for clock, task_id, name in (
                    ("19:11:12", 200000003, "DijiangRewards"),
                    ("19:13:50", 200000012, "DailyRewards"),
                    ("19:14:07", 200000013, "AccountSwitch"),
                    ("19:15:49", 200000019, "DailyRewards")):
                self.append(client, self.client_failure(clock, task_id, name))
            self.append(app, "收到停止自身请求")
            watcher.poll()
            self.assertTrue(watcher.has_pending_evidence())
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_INCOMPLETE)
            self.assertIn("0/2", " ".join(result["daily_pending"]))
            diagnostics = " ".join(result["diagnostics"])
            self.assertIn("19:13:50", diagnostics)
            self.assertIn("DailyRewards", diagnostics)
            self.assertIn("200000012", diagnostics)
            self.assertIn("DijiangRewards", diagnostics)

    def test_20261027_optional_failure_preserves_two_account_success(self):
        """21 点形态：可选环境监测失败，两个账号日常成功仍完成。"""
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _, client = self.make_client_watcher(folder)
            self.append(client, self.client_failure(
                "21:25:53", 200000010, "EnvironmentMonitoring"))
            for task_id in (200000012, 200000019):
                self.append(task, self.success("DailyRewardStart", task_id))
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            self.assertFalse(watcher.has_pending_evidence())
            self.assertTrue(watcher.has_done_evidence())
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_COMPLETED)
            self.assertEqual(result["daily_pending"], [])
            self.assertIn("EnvironmentMonitoring", " ".join(result["diagnostics"]))

    def test_old_client_failures_do_not_contaminate_new_run(self):
        with tempfile.TemporaryDirectory() as folder:
            old = self.client_failure("19:13:50", 200000012, "DailyRewards") + "\n"
            watcher, app, task, _, client = self.make_client_watcher(folder, old)
            for task_id in (200000012, 200000019):
                self.append(task, self.success("DailyRewardStart", task_id))
            self.append(client, self.client_failure(
                "21:25:53", 200000010, "EnvironmentMonitoring"))
            self.append(app, "kind: tasks-completed")
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_COMPLETED)
            self.assertNotIn("19:13:50", " ".join(result["diagnostics"]))

    def test_client_critical_failure_excludes_successful_daily_id(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _, client = self.make_client_watcher(folder)
            for task_id in (200000012, 200000019):
                self.append(task, self.success("DailyRewardStart", task_id))
            self.append(client, self.client_failure(
                "19:13:50", 200000012, "DailyRewards"))
            self.append(app, "kind: tasks-completed")
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_INCOMPLETE)
            self.assertIn("1/2", " ".join(result["daily_pending"]))

    def test_framework_task_failed_excludes_id_without_node_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            for task_id in (200000012, 200000019):
                self.append(task, self.success("DailyRewardStart", task_id))
            self.append(task, '[INF] [msg=Tasker.Task.Failed] '
                              '[details={"task_id":200000012,"entry":"DailyRewardStart"}]')
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            self.assertTrue(watcher.has_pending_evidence())
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_INCOMPLETE)
            self.assertIn("1/2", " ".join(result["daily_pending"]))
            self.assertIn("DailyRewardStart", " ".join(result["diagnostics"]))

    def test_optional_framework_failure_is_diagnostic_not_pending(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, _ = self.make_watcher(folder)
            for task_id in (200000012, 200000019):
                self.append(task, self.success("DailyRewardStart", task_id))
            self.append(task, '[INF] [msg=Tasker.Task.Failed] '
                              '[details={"task_id":200000010,"entry":"EnvironmentMonitoringMain"}]')
            self.append(task, '[INF] [msg=Node.PipelineNode.Failed] '
                              '[details={"name":"TransientRecognitionRetry","task_id":200000019}]')
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            self.assertFalse(watcher.has_pending_evidence())
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_COMPLETED)
            self.assertEqual(result["daily_pending"], [])
            self.assertIn("EnvironmentMonitoringMain", " ".join(result["diagnostics"]))
            self.assertNotIn("TransientRecognitionRetry", " ".join(result["diagnostics"]))

    def test_false_or_text_go_stop_is_not_a_stop_request(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, task, service = self.make_watcher(folder)
            for task_id in (200000012, 200000019):
                self.append(task, self.success("DailyRewardStart", task_id))
            self.append(service, '{"message":"resolution check failed", "stop_task":false}')
            self.append(service, '{"message":"not a boolean", "stop_task":"true"}')
            self.append(app, "kind: tasks-completed")
            watcher.poll()
            self.assertFalse(watcher.has_pending_evidence())
            result = watcher.finish()
            self.assertEqual(result["task_status"], lw.TASK_COMPLETED)
            self.assertEqual(result["diagnostics"], [])

    def test_go_stop_task_json_field_order_and_message_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher, app, _, service = self.make_watcher(folder)
            self.append(service, '{"message":"resolution check failed", "height":1380, '
                                 '"account":"private-account-value", "stop_task":true, '
                                 '"width":2560, "entry":"AccountSwitchStart"}')
            self.append(app, "收到停止自身请求")
            watcher.poll()
            self.assertTrue(watcher.has_pending_evidence())
            result = watcher.finish()
            reason = " ".join(result["daily_pending"] + result["diagnostics"])
            self.assertIn("resolution check failed", reason)
            self.assertIn("2560×1380", reason)
            self.assertNotIn("private-account-value", reason)
            self.assertNotIn('"account"', reason)


if __name__ == "__main__":
    unittest.main()
