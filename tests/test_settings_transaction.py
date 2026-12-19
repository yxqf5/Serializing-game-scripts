# -*- coding: utf-8 -*-
"""设置页跨文件提交与中断恢复的回归测试。"""
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication  # noqa: E402
from ui_qt import core_glue as glue  # noqa: E402


class TestSettingsTransaction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings_path = os.path.join(self.tmp.name, "settings.json")
        self.plugin_dir = os.path.join(self.tmp.name, "plugins")
        os.mkdir(self.plugin_dir)
        initial = dict(glue.load_settings())
        initial.update(first_run_done=True, close_to_tray=False,
                       single_instance=True, schedule_enabled=False)
        with open(self.settings_path, "w", encoding="utf-8") as fh:
            json.dump(initial, fh)
        for attr, value in (("SETTINGS_FILE", self.settings_path),
                            ("PLUGIN_DIR", self.plugin_dir)):
            p = patch.object(glue, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.app = QApplication.instance() or QApplication([])
        from ui_qt.app import MainWindow
        self.win = MainWindow()
        self.page = self.win.pages["settings"]
        self.win.go("settings")

    def tearDown(self):
        self.page.discard_changes()
        self.win._force_quit = True
        self.win.close()

    def _add_plugin(self, filename, value):
        path = os.path.join(self.plugin_dir, filename)
        content = ('{"name": "%s", "max_run_min": %d}\n' %
                   (filename, value)).encode("utf-8")
        with open(path, "wb") as fh:
            fh.write(content)
        plugin = {"_file": path, "name": filename, "max_run_min": value}
        self.win.plugins.append(plugin)
        return plugin, path, content

    @staticmethod
    def _read_bytes(path):
        with open(path, "rb") as fh:
            return fh.read()

    def test_later_settings_write_failure_restores_plugin_bytes(self):
        plugin, path, original = self._add_plugin("task.json", 5)
        self.page.begin_session()
        row = next(spin for p, spin in self.page._task_cap_rows if p is plugin)
        row.setValue(25)
        self.page._single_instance_switch.setChecked(False)
        original_settings = self._read_bytes(self.settings_path)
        real_write = glue._atomic_write_json

        def fail_settings(target, data):
            if os.path.abspath(target) == os.path.abspath(self.settings_path):
                raise OSError("模拟总设置写入失败")
            return real_write(target, data)

        with patch.object(glue, "_atomic_write_json", side_effect=fail_settings), \
                patch("ui_qt.settings_page.QMessageBox.critical") as alert:
            self.assertFalse(self.page.apply_changes())
        alert.assert_called_once()
        self.assertEqual(self._read_bytes(path), original)
        self.assertEqual(self._read_bytes(self.settings_path), original_settings)
        self.assertEqual(plugin["max_run_min"], 5)
        self.assertTrue(self.win.settings["single_instance"])
        self.assertTrue(self.page.has_pending_changes())

    def test_next_start_recovers_interrupted_batch(self):
        _plugin, path, original = self._add_plugin("task.json", 5)
        original_settings = self._read_bytes(self.settings_path)
        real_write = glue._atomic_write_json

        def interrupt_before_settings(target, data):
            if os.path.abspath(target) == os.path.abspath(self.settings_path):
                raise SystemExit("模拟进程中断")
            return real_write(target, data)

        updates = [(path, {"name": "task.json", "max_run_min": 25}),
                   (self.settings_path, {"single_instance": False})]
        with patch.object(glue, "_atomic_write_json",
                          side_effect=interrupt_before_settings):
            with self.assertRaises(SystemExit):
                glue._atomic_write_json_batch(updates)
        self.assertNotEqual(self._read_bytes(path), original)
        glue.load_settings()  # 下一次启动先恢复未完成的提交
        self.assertEqual(self._read_bytes(path), original)
        self.assertEqual(self._read_bytes(self.settings_path), original_settings)
        self.assertFalse(os.path.exists(glue._json_batch_journal_path()))

    def test_invalid_later_payload_rejected_before_any_write(self):
        _plugin, path, original = self._add_plugin("task.json", 5)
        updates = [(path, {"name": "task.json", "max_run_min": 25}),
                   (self.settings_path, {"invalid": object()})]
        with patch.object(glue, "_atomic_write_json") as writer:
            with self.assertRaises(TypeError):
                glue._atomic_write_json_batch(updates)
        writer.assert_not_called()
        self.assertEqual(self._read_bytes(path), original)
        self.assertFalse(os.path.exists(glue._json_batch_journal_path()))

    def test_failed_rollback_is_retried_at_next_load(self):
        _plugin, path, original = self._add_plugin("task.json", 5)
        real_json_write = glue._atomic_write_json
        real_bytes_write = glue._atomic_write_bytes

        def fail_settings(target, data):
            if os.path.abspath(target) == os.path.abspath(self.settings_path):
                raise OSError("模拟总设置写入失败")
            return real_json_write(target, data)

        def fail_restore(target, content):
            if os.path.abspath(target) == os.path.abspath(path):
                raise OSError("模拟回滚文件占用")
            return real_bytes_write(target, content)

        updates = [(path, {"name": "task.json", "max_run_min": 25}),
                   (self.settings_path, {"single_instance": False})]
        with patch.object(glue, "_atomic_write_json", side_effect=fail_settings), \
                patch.object(glue, "_atomic_write_bytes", side_effect=fail_restore):
            with self.assertRaisesRegex(RuntimeError, "恢复记录保留"):
                glue._atomic_write_json_batch(updates)
        self.assertTrue(os.path.exists(glue._json_batch_journal_path()))
        glue.load_settings()
        self.assertEqual(self._read_bytes(path), original)
        self.assertFalse(os.path.exists(glue._json_batch_journal_path()))

    def test_readers_wait_for_locked_multi_file_update(self):
        """即使日志尚未创建，读取端也不能越过正在提交的写入锁。"""
        _p1, first, _old1 = self._add_plugin("1_task.json", 5)
        _p2, second, _old2 = self._add_plugin("2_task.json", 7)

        def check(reader, first_write, last_write, verify):
            first_done = threading.Event()
            release_writer = threading.Event()
            reader_started = threading.Event()
            reader_done = threading.Event()
            errors = []
            result = []

            def writer():
                try:
                    with glue._config_write_lock():
                        first_write()
                        first_done.set()
                        if not release_writer.wait(5):
                            raise TimeoutError("测试写入线程等待超时")
                        last_write()
                except BaseException as exc:
                    errors.append(exc)
                    first_done.set()

            def read():
                try:
                    reader_started.set()
                    result.append(reader())
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    reader_done.set()

            writer_thread = threading.Thread(target=writer, daemon=True)
            reader_thread = threading.Thread(target=read, daemon=True)
            writer_thread.start()
            try:
                self.assertTrue(first_done.wait(5))
                reader_thread.start()
                self.assertTrue(reader_started.wait(5))
                self.assertFalse(reader_done.wait(0.3),
                                 "读取在写入锁释放前完成，可能读到部分新配置")
            finally:
                release_writer.set()
                writer_thread.join(5)
                if reader_thread.ident is not None:
                    reader_thread.join(5)
            self.assertFalse(writer_thread.is_alive())
            self.assertFalse(reader_thread.is_alive())
            self.assertFalse(errors, errors)
            verify(result[0])

        check(
            glue.load_settings,
            lambda: glue._atomic_write_json(first,
                                            {"name": "1_task.json", "max_run_min": 25}),
            lambda: glue._atomic_write_json(self.settings_path,
                                            {"single_instance": False}),
            lambda result: self.assertFalse(result["single_instance"]))
        check(
            glue.load_plugins,
            lambda: glue._atomic_write_json(first,
                                            {"name": "1_task.json", "max_run_min": 35}),
            lambda: glue._atomic_write_json(second,
                                            {"name": "2_task.json", "max_run_min": 37}),
            lambda result: self.assertEqual(
                {p["name"]: p["max_run_min"] for p in result},
                {"1_task.json": 35, "2_task.json": 37}))


if __name__ == "__main__":
    unittest.main()
