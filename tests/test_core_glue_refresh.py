# -*- coding: utf-8 -*-
"""core_glue.refresh_pattern_fields 回归:外部改插件 json 后免重启生效。

背景(2026-10-02 实测):助手常驻等定时任务,期间插件 json 的完成关键词被
外部更新,运行中的实例仍用启动时加载的旧值,导致终末地已完成被判「未完成」。
"""
import json
import os
import sys
import tempfile
import unittest
import unittest.mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from ui_qt import core_glue
from ui_qt.core_glue import refresh_pattern_fields


class TestAtomicJsonWrites(unittest.TestCase):
    """settings/插件 json 原子写:写一半崩溃不留半截文件(旧内容保得住)。"""

    def test_save_settings_roundtrip_and_no_tmp_left(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "settings.json")
            with unittest.mock.patch.object(core_glue, "SETTINGS_FILE", path):
                core_glue.save_settings({"theme": "paper", "n": 1})
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"theme": "paper", "n": 1})
            self.assertEqual([n for n in os.listdir(d) if n.endswith(".tmp")], [])

    def test_crashed_write_keeps_previous_content(self):
        """写临时文件中途失败:目标文件保持旧内容,不留 .tmp 残留。"""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"old": True}, f)
            real_dump = core_glue.json.dump

            def half_dump(obj, fh, **kw):
                fh.write('{"half": ')
                raise RuntimeError("disk full")

            with unittest.mock.patch.object(core_glue, "SETTINGS_FILE", path), \
                    unittest.mock.patch.object(core_glue.json, "dump", half_dump):
                core_glue.save_settings({"new": 1})
            self.assertIs(core_glue.json.dump, real_dump)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"old": True},
                                 "崩溃后旧设置必须完好")
            self.assertEqual([n for n in os.listdir(d) if n.endswith(".tmp")], [])

    def test_crashed_plugin_write_keeps_previous_content(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "1_game.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"name": "旧配置"}, f)

            def half_dump(obj, fh, **kw):
                fh.write('{"half')
                raise RuntimeError("crash")

            with unittest.mock.patch.object(core_glue.json, "dump", half_dump):
                core_glue.save_plugin({"_file": path, "name": "新配置"})
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"name": "旧配置"})
            self.assertEqual([n for n in os.listdir(d) if n.endswith(".tmp")], [])


class TestRefreshPatternFields(unittest.TestCase):
    def _plugin_file(self, d, data):
        path = os.path.join(d, "5_endfield.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        return path

    def test_disk_values_override_memory(self):
        """磁盘上有新关键词:覆盖内存旧值。"""
        with tempfile.TemporaryDirectory() as d:
            path = self._plugin_file(d, {
                "daily_done_patterns": ["kind: tasks-completed"],
                "reward_patterns": ["StageDropsTask"],
                "finish_on_done": True,
            })
            p = {"_file": path, "name": "终末地",
                 "daily_done_patterns": ["收尾任务已提交"]}
            refresh_pattern_fields([p])
            self.assertEqual(p["daily_done_patterns"],
                             ["kind: tasks-completed"])
            self.assertEqual(p["reward_patterns"], ["StageDropsTask"])
            self.assertTrue(p["finish_on_done"])

    def test_timeout_mode_refreshes_before_scheduled_run(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._plugin_file(d, {"max_run_mode": "off"})
            p = {"_file": path, "name": "绝区零", "max_run_mode": "auto"}
            refresh_pattern_fields([p])
            self.assertEqual(p["max_run_mode"], "off")

    def test_missing_and_broken_files_keep_memory(self):
        """无 _file/文件损坏:保留内存值不抛异常。"""
        keep = {"_file": os.path.join("no", "such.json"),
                "daily_done_patterns": ["旧关键词"], "finish_on_done": False}
        no_file = {"name": "无文件插件"}
        broken = {"_file": os.path.join("x"), "daily_done_patterns": ["旧"]}
        with tempfile.TemporaryDirectory() as d:
            broken["_file"] = os.path.join(d, "broken.json")
            with open(broken["_file"], "w", encoding="utf-8") as f:
                f.write("{oops")
            refresh_pattern_fields([keep, no_file, broken])
        self.assertEqual(keep["daily_done_patterns"], ["旧关键词"])
        self.assertFalse(keep["finish_on_done"])
        self.assertEqual(no_file, {"name": "无文件插件"})
        self.assertEqual(broken["daily_done_patterns"], ["旧"])

    def test_display_fields_not_touched(self):
        """同步范围仅限运行字段:名字等显示类字段不从磁盘覆盖。"""
        with tempfile.TemporaryDirectory() as d:
            path = self._plugin_file(d, {"name": "磁盘上的名字",
                                         "daily_done_patterns": ["新"]})
            p = {"_file": path, "name": "内存里的名字"}
            refresh_pattern_fields([p])
            self.assertEqual(p["name"], "内存里的名字")
            self.assertEqual(p["daily_done_patterns"], ["新"])


if __name__ == "__main__":
    unittest.main()
