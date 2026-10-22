# -*- coding: utf-8 -*-
"""日志回顾：按天列出 + 拆分运行记录（log_saver 纯函数）+ 历史对话框加固。"""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from log_saver import list_log_days, split_run_records

_SAMPLE = """# 运行日志 · 2026-09-12

## 运行记录 · 第 1 次 · 08:07:48 → 08:09:18 · 部分未完成

### 摘要

- 共 1 个游戏，完成 0 个，1 个未完成
- ❌ 明日方舟 · MAA · 一键长草（MuMu/ADB）

### 日志

```text
[08:07:48] 开始串行执行。
```

---

## 运行记录 · 第 2 次 · 08:11:14 → 08:15:54 · 用户停止

### 摘要

- 共 2 个游戏

### 日志

```text
[08:11:14] 已被用户中止。
```
"""


class TestListLogDays(unittest.TestCase):
    def test_only_date_md_files_sorted_desc(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("2026-09-10.md", "2026-09-12.md", "notes.txt",
                         "2026-09-11.md", "backup-2026-09-13.md"):
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    f.write("x")
            self.assertEqual(list_log_days(d),
                             ["2026-09-12.md", "2026-09-11.md", "2026-09-10.md"])

    def test_missing_dir_returns_empty(self):
        self.assertEqual(list_log_days(os.path.join(tempfile.gettempdir(), "no_such_dir_x")),
                         [])


class TestSplitRunRecords(unittest.TestCase):
    def test_splits_records_with_titles_and_bodies(self):
        records = split_run_records(_SAMPLE)
        self.assertEqual(len(records), 2)
        title1, text1 = records[0]
        self.assertEqual(title1, "运行记录 · 第 1 次 · 08:07:48 → 08:09:18 · 部分未完成")
        self.assertIn("## 运行记录 · 第 1 次", text1)
        self.assertIn("[08:07:48] 开始串行执行。", text1)
        # 「---」分隔线与下一条记录互不混入
        self.assertNotIn("---", text1)
        self.assertNotIn("第 2 次", text1)
        title2, text2 = records[1]
        self.assertIn("第 2 次", title2)
        self.assertIn("已被用户中止", text2)

    def test_file_header_not_in_any_record(self):
        records = split_run_records(_SAMPLE)
        joined = "\n".join(text for _t, text in records)
        self.assertNotIn("# 运行日志 · 2026-09-12", joined)

    def test_last_record_without_trailing_separator(self):
        text = "# 头\n\n## 运行记录 · 第 1 次 · a\n内容甲\n## 运行记录 · 第 2 次 · b\n内容乙\n"
        records = split_run_records(text)
        self.assertEqual([t for t, _ in records], ["运行记录 · 第 1 次 · a",
                                                   "运行记录 · 第 2 次 · b"])
        self.assertIn("内容甲", records[0][1])
        self.assertNotIn("内容乙", records[0][1])
        self.assertIn("内容乙", records[1][1])

    def test_no_records_returns_empty(self):
        self.assertEqual(split_run_records("# 运行日志 · 2026-09-12\n\n没有内容\n"), [])


class TestReadLogText(unittest.TestCase):
    """历史对话框的读取入口必须永不抛异常（打包版里槽内异常会被吞掉）。"""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _panel(self):
        from ui_qt.log_panel import LogPanel

        class FakeStore:
            lines = []
            dropped_total = 0

            def clear(self):
                pass

            def export_text(self):
                return ""

        class FakeMain:
            settings = {}

        return LogPanel(FakeMain(), FakeStore())

    def test_garbage_bytes_never_raises(self):
        panel = self._panel()
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "2026-01-01.md")
            with open(path, "wb") as f:
                f.write(b"\xff\xfe\x00\x81\xfa\xff broken")
            text = panel._read_log_text(path)
            self.assertIsInstance(text, str)

    def test_unreadable_path_returns_empty_string(self):
        panel = self._panel()
        # 目录不是文件:两次 open 都抛 OSError,必须返回空串而不是向上抛
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(panel._read_log_text(d), "")

    def _drive_history(self, panel, day_files):
        """打开历史对话框(拦截 exec),返回对话框内的 (day_list, rec_list)。"""
        from PySide6.QtWidgets import QDialog, QListWidget

        with tempfile.TemporaryDirectory() as d:
            for name, content in day_files.items():
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    f.write(content)
            lists = {}

            def fake_exec(self):
                qlists = self.findChildren(QListWidget)
                lists["day"], lists["rec"] = qlists[0], qlists[1]
                self.close()
                return 0

            orig_exec = QDialog.exec
            import ui_qt.log_panel as lp
            orig_dir = lp.glue.LOG_DIR
            lp.glue.LOG_DIR = d
            QDialog.exec = fake_exec
            try:
                panel._open_log_history()
            finally:
                QDialog.exec = orig_exec
                lp.glue.LOG_DIR = orig_dir
        return lists["day"], lists["rec"]

    def test_load_day_failure_shows_visible_item(self):
        """读取环节抛任何异常,右栏也必须有可见占位,不能再是悄无声息的空列表。"""
        panel = self._panel()
        import ui_qt.log_panel as lp

        class StubBox:
            calls = []

            @staticmethod
            def critical(*args):
                StubBox.calls.append(args)

            @staticmethod
            def information(*args):
                StubBox.calls.append(args)

        orig_box = lp.QMessageBox
        lp.QMessageBox = StubBox
        orig_split = lp.log_saver.split_run_records
        lp.log_saver.split_run_records = lambda text: (_ for _ in ()).throw(
            RuntimeError("模拟读取后处理崩溃"))
        try:
            _day, rec = self._drive_history(
                panel, {"2026-01-01.md": "## 运行记录 · 第 1 次 · a\n"})
        finally:
            lp.log_saver.split_run_records = orig_split
            lp.QMessageBox = orig_box
        self.assertEqual(rec.count(), 1)
        self.assertIn("读取失败", rec.item(0).text())
        self.assertIn("RuntimeError", rec.item(0).text())
        self.assertTrue(StubBox.calls)   # 弹窗告知真实异常(打包版里不再静默)

    def test_normal_day_still_lists_records(self):
        panel = self._panel()
        _day, rec = self._drive_history(
            panel, {"2026-01-01.md":
                    "# 运行日志 · 2026-01-01\n\n## 运行记录 · 第 1 次 · a\n内容\n"})
        self.assertEqual(rec.count(), 1)
        self.assertIn("第 1 次", rec.item(0).text())

    def test_day_without_records_shows_placeholder(self):
        panel = self._panel()
        _day, rec = self._drive_history(panel, {"2026-01-01.md": "# 只有文件头\n"})
        self.assertEqual(rec.count(), 1)
        self.assertIn("没有运行记录", rec.item(0).text())


class TestErrorCapture(unittest.TestCase):
    def test_captures_stderr_and_excepthook_to_file(self):
        import ui_qt.app as app_mod

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            orig_stderr, orig_hook = sys.stderr, sys.excepthook
            orig_thread_hook = getattr(sys, "threading_excepthook", None)
            app_mod._install_error_capture(log_dir=d)
            tee = sys.stderr
            try:
                self.assertTrue(hasattr(tee, "write"))
                self.assertEqual(tee.write("标记一条\n"), len("标记一条\n"))
                tee.flush()
                sys.excepthook(ValueError, ValueError("boom"), None)
            finally:
                sys.stderr = orig_stderr
                sys.excepthook = orig_hook
                if orig_thread_hook is not None:
                    sys.threading_excepthook = orig_thread_hook
            path = os.path.join(d, "界面错误.log")
            content = open(path, encoding="utf-8").read()
            self.assertIn("会话开始", content)
            self.assertIn("标记一条", content)
            self.assertIn("ValueError", content)
            self.assertIn("boom", content)


if __name__ == "__main__":
    unittest.main()
