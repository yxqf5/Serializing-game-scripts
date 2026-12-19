"""导入全程使用临时目录，模拟 EXE 不会启动。"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

import preset_catalog as pc
import preset_resolver as pr
from ui_qt import core_glue as glue, theme
from ui_qt.add_page import AddPage
from ui_qt.help_page import _help_html
from ui_qt.import_flow import ImportPreview, commit_choices, with_launcher
from ui_qt.wizard_page import WizardPage


class Window:
    current_view = "first_run"

    def __init__(self):
        self.settings = {}
        self.plugins = []

    def _task_busy(self):
        return False

    def reload_and_render(self):
        self.plugins = glue.load_plugins()


class ImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for key, path in (("PLUGIN_DIR", "plugins"), ("SETTINGS_FILE", "settings.json")):
            ctx = patch.object(glue, key, str(self.root / path))
            ctx.start()
            self.addCleanup(ctx.stop)
        self.main = Window()
        self.games = pc.list_games()
        self.maa = next(g for g in self.games if g["id"] == "arknights")
        self.gi = self.games[0]
        self.page = WizardPage(self.main)
        self.addCleanup(self.page.deleteLater)

    def exe(self, game, where="v1"):
        path = self.root / where / game["scripts"][0]["launcher_filename"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return str(path)

    def scan(self):
        return pr.scan_installations([g["scripts"][0] for g in self.games], [str(self.root)])[0]

    def test_folder_limited_and_no_backup(self):
        self.exe(self.maa, "backup")
        a = self.exe(self.gi)
        found = self.scan()
        self.assertEqual(found["maa_gui"], [])
        self.assertEqual(found["bettergi_onedragon"], [a])
        self.assertFalse(Path(glue.PLUGIN_DIR).exists())
        self.assertTrue(pr.scan_installations([], [str(self.root)], timeout_sec=0)[1])

    def test_multiple_versions_require_choice(self):
        self.exe(self.maa)
        second = self.exe(self.maa, "v2")
        d = ImportPreview(self.page, self.games, [], self.scan())
        self.assertFalse(d.confirm.isEnabled())
        _, _, check, box = next(row for row in d.rows if row[0] == self.maa)
        box.setCurrentIndex(box.findData(second))
        self.assertEqual(d.choices(), [(self.maa, None, second)])
        check.setChecked(False)
        self.assertFalse(d.choices())
        d.reject()
        self.assertFalse(Path(glue.PLUGIN_DIR).exists())

    def test_preview_cancel_then_incremental_import(self):
        first = self.exe(self.gi)
        with patch.object(ImportPreview, "exec", return_value=QDialog.Rejected):
            self.page._preview(self.games, self.scan(), "")
        self.assertFalse(Path(glue.PLUGIN_DIR).exists())
        with patch.object(ImportPreview, "exec", return_value=QDialog.Accepted):
            self.page._preview(self.games, self.scan(), "")
            self.exe(self.maa)
            self.page._preview(self.games, self.scan(), "")
        plugins = self.main.plugins
        self.assertEqual(len(plugins), 2)
        self.assertEqual(plugins[0]["launcher"], first)
        self.assertEqual(plugins[1]["order"], 2)
        self.assertTrue(plugins[1]["log_file"].endswith("debug/asst.log"))
        self.assertIn("Award", plugins[1]["daily_done_patterns"][0])
        self.assertEqual(self.main.settings["path_cache"], glue.load_settings()["path_cache"])
        self.assertEqual(len(ImportPreview(self.page, self.games, plugins, self.scan()).choices()), 0)

    def test_wrong_exe_or_vanished_file_no_partial_import(self):
        a = self.exe(self.gi)
        b = self.exe(self.maa)
        for invalid in (a, b + ".lnk", str(self.root / "MAA.exe")):
            with self.assertRaises(ValueError):
                commit_choices({}, [(self.gi, None, a), (self.maa, None, invalid)])
        self.assertFalse(Path(glue.PLUGIN_DIR).exists())

    def test_failed_write_reverts_cache_and_files(self):
        a = self.exe(self.gi)
        b = self.exe(self.maa)
        original = glue._atomic_write_json
        def fail(path, data):
            if path == glue.SETTINGS_FILE:
                raise OSError("disk")
            original(path, data)
        with patch.object(glue, "_atomic_write_json", side_effect=fail), self.assertRaises(OSError):
            commit_choices(self.main.settings, [(self.gi, None, a), (self.maa, None, b)])
        self.assertFalse(glue.load_plugins())
        self.assertNotIn("path_cache", self.main.settings)

    def test_repair_missing_launcher_and_keep_custom_settings(self):
        a = self.exe(self.maa)
        commit_choices({}, [(self.maa, None, a)])
        before = glue.load_plugins()[0]
        before.update(enabled=False, max_run_min=33, parallel=False)
        glue.save_plugin(before)
        Path(a).unlink()
        self.main.reload_and_render()
        self.page.refresh()
        card = self.page._cards["arknights"]
        self.assertIn("修复路径", [b.text() for b in card.findChildren(QPushButton)])
        b = self.exe(self.maa, "moved")
        commit_choices({}, [(self.maa, before, b)])
        after, = glue.load_plugins()
        self.assertEqual(after["_file"], before["_file"])
        self.assertEqual(after["max_run_min"], 33)
        self.assertFalse(after["enabled"] or after["parallel"])
        self.assertEqual(Path(after["log_file"]), Path(b).parent / "debug/asst.log")
        after["log_file"] = "custom.log"
        self.assertEqual(with_launcher(after, self.maa["scripts"][0], a)["log_file"], "custom.log")

    def test_stale_preview_does_not_overwrite(self):
        a = self.exe(self.maa)
        commit_choices({}, [(self.maa, None, a)])
        with self.assertRaises(ValueError):
            commit_choices({}, [(self.maa, None, a)])
        self.assertEqual(len(glue.load_plugins()), 1)

    def test_ignore_cancelled_and_stale_scans(self):
        self.page._cancel_scan()
        with patch.object(self.page, "_preview") as preview:
            self.page._on_scan_done(0, self.games, {}, "", False, "")
            preview.assert_not_called()
        page = AddPage(self.main)
        token = page._scan_token
        page._game_combo.setCurrentIndex(1)
        page._on_scan_done(token, [self.exe(self.gi)], False)
        self.assertNotEqual(page._path_edit.text(), self.exe(self.gi))
        page._apply_scan_result(["first", "second"], "glob")
        self.assertFalse(page._path_edit.text())
        page.deleteLater()

    def test_help_matches_catalog(self):
        html = _help_html(theme.current({}))
        for g in self.games:
            script = g["scripts"][0]
            self.assertIn(script["launcher_filename"], html)
            self.assertIn(script["summary"], html)
        self.assertNotIn("填游戏本体 Endfield.exe", html)
        self.assertNotIn("一键导入四套", html)
