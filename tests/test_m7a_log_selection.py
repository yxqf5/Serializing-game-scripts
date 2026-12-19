# -*- coding: utf-8 -*-
"""March7th preset-to-watcher regression for the 2026-10-28 live run."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import log_watcher as lw
import preset_catalog as pc


class TestMarch7thLogSelection(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.logs = self.root / "logs"
        self.logs.mkdir()
        catalog = pc.load_catalog()
        game = pc.get_game(catalog, "hsr")
        script = pc.get_script(game, "m7a_main")
        self.plugin = pc.build_plugin(
            game, script, str(self.root / "March7th Launcher.exe"), order=3)

    def make_watcher(self):
        return lw.ScriptLogWatcher(
            log_file=self.plugin.get("log_file", ""),
            encoding=self.plugin.get("log_encoding", "auto"),
            daily_done_patterns=self.plugin.get("daily_done_patterns"),
            daily_pending_patterns=self.plugin.get("daily_pending_patterns"),
            stamina_patterns=self.plugin.get("stamina_patterns"),
        )

    @staticmethod
    def append(path, text):
        with path.open("ab") as stream:
            stream.write(text.encode("utf-8"))

    def test_newer_config_diag_cannot_steal_existing_daily_log(self):
        daily = self.logs / "2026-10-28.log"
        diag = self.logs / "config_diag.log"
        daily.write_text("2026-10-28 05:00:00 | INFO | 每日实训已完成\n",
                         encoding="utf-8")
        diag.write_text("old diagnostic session\n", encoding="utf-8")
        now = time.time()
        os.utime(daily, (now - 20, now - 20))
        os.utime(diag, (now - 10, now - 10))
        watcher = self.make_watcher()
        watcher.start()
        self.assertEqual(watcher.path, str(daily))
        watcher.poll()
        self.assertFalse(watcher.has_done_evidence())

        # Both files predate this run, as in the real evening run. The
        # diagnostic writer keeps winning mtime but must never be selected.
        self.append(diag, "20:31:52 [DEBUG] daily_tasks={'开拓力': False}\n")
        os.utime(diag, (now + 10, now + 10))
        with mock.patch.object(lw.os.path, "getctime", return_value=now - 3600):
            self.append(daily, "2026-10-28 20:31:00 | INFO | 每日实训未完成\n")
            watcher.poll()
            self.assertTrue(watcher.has_pending_evidence())
            self.assertFalse(watcher.has_done_evidence())

            # Real UTF-8 success shape, with a multibyte character split
            # between polls; only this run's line may become evidence.
            success = "2026-10-28 20:32:02,451 | INFO | 每日实训已完成\n".encode("utf-8")
            split = success.index("每日".encode("utf-8")) + 1
            with daily.open("ab") as stream:
                stream.write(success[:split])
            watcher.poll()
            self.assertFalse(watcher.has_done_evidence())
            with daily.open("ab") as stream:
                stream.write(success[split:])
            watcher.poll()
        result = watcher.finish()
        self.assertEqual(watcher.path, str(daily))
        self.assertEqual(result["task_status"], lw.TASK_COMPLETED)
        self.assertEqual(len(result["daily_done"]), 1)
        self.assertIn("20:32:02,451", result["daily_done"][0])
        self.assertEqual(result["stamina"], [])

    def test_new_calendar_day_follows_daily_file_while_diag_is_newest(self):
        previous = self.logs / "2026-10-28.log"
        previous.write_text("previous day run\n", encoding="utf-8")
        watcher = self.make_watcher()
        watcher.start()
        self.assertEqual(watcher.path, str(previous))

        current = self.logs / "2026-10-29.log"
        current.write_text("2026-10-29 05:06:00 | INFO | 每日实训已完成\n",
                           encoding="utf-8")
        diag = self.logs / "config_diag.log"
        diag.write_text("2026-10-29 05:06:00 [DEBUG] daily_tasks={'开拓力': False}\n",
                        encoding="utf-8")
        extra = self.logs / "2026-10-29-extra.log"
        extra.write_text("每日实训未完成\n", encoding="utf-8")
        now = time.time()
        os.utime(current, (now, now))
        os.utime(diag, (now + 10, now + 10))
        os.utime(extra, (now + 20, now + 20))
        watcher.poll()
        result = watcher.finish()
        self.assertEqual(watcher.path, str(current))
        self.assertEqual(result["task_status"], lw.TASK_COMPLETED)
        self.assertFalse(result["daily_pending"])
        self.assertFalse(result["stamina"])


if __name__ == "__main__":
    unittest.main()
