# -*- coding: utf-8 -*-
"""Failure bundles use only temporary logs; never touch a real game directory."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import maaend_diagnostics as diag


class TestFailureBundle(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.debug = self.root / "debug"
        self.output = self.root / "diagnostics"
        self.debug.mkdir()
        self.started = dt.datetime(2026, 10, 28, 11, 0, 0).timestamp()

    def source(self, name, data, fresh=True, age=1):
        path = self.debug / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        modified = self.started + age if fresh else self.started - 10
        os.utime(path, (modified, modified))
        return path

    def bundle(self):
        path = diag.save_failure_bundle(self.debug, self.output, self.started,
                                        "Two accounts completed: 0/2")
        self.assertIsNotNone(path)
        self.assertTrue(os.path.isabs(path))
        return zipfile.ZipFile(path)

    def test_fresh_files_current_run_lines_and_latest_app_only(self):
        self.source("2026-10-28-1.log", "2026-10-28 11:00:01 earlier-app\n", age=1)
        self.source("2026-10-28-2.log", "2026-10-28 10:59:59 old-app-line\n"
                    "old traceback\n2026-10-28 11:00:02 new-app-line\ntraceback\n", age=2)
        self.source("go-service.log", '{"time":"2026-10-28T10:59:59","message":"old-go"}\n'
                    '{"time":"2026-10-28T11:00:01","message":"new-go"}\n')
        self.source("mxu-tauri.log", "[2026-10-28][10:59:59][INFO] old-mxu\n"
                    "[2026-10-28][11:00:01][INFO] new-mxu\n")
        self.source("unrelated.log", "private-config")
        self.source("config/account.json", "private-config")
        self.source("on_error/old.png", b"old image", fresh=False)
        with self.bundle() as archive:
            contents = b"\n".join(archive.read(name) for name in archive.namelist())
            for wanted in (b"new-app-line", b"new-go", b"new-mxu", b"traceback", b"0/2"):
                self.assertIn(wanted, contents)
            for unwanted in (b"old-app-line", b"earlier-app", b"old-go", b"old-mxu",
                             b"private-config", b"old image", b"old traceback"):
                self.assertNotIn(unwanted, contents)
            manifest = json.loads(archive.read("manifest.json"))
            self.assertNotIn(str(self.root), json.dumps(manifest))

    def test_maafw_keeps_fresh_task_failure_and_size_evidence(self):
        self.source("maafw.bak.2026.10.28-10.00.00.log",
                    "[2026-10-28 10:00:00.000] Tasker.Task.Failed OLD\n", fresh=False)
        self.source("maafw.bak.2026.10.28-11.01.00.log",
                    "[2026-10-28 10:59:59.999] Tasker.Task.Failed BEFORE-RUN\n"
                    "[2026-10-28 11:00:01.000] Tasker.Task.Starting task_id=1\n"
                    "[2026-10-28 11:00:01.200] huge unrelated debug output\n"
                    "[2026-10-28 11:00:02.000] Node.PipelineNode.Failed name=Login\n")
        self.source("maafw.log", "[2026-10-28 11:00:03.000] Resolution changed raw.cols=2560 raw.rows=1440\n"
                    "[2026-10-28 11:00:04.000] Node.Action.Failed name=Login\n")
        with self.bundle() as archive:
            evidence = archive.read("maafw-key-events.log")
            self.assertIn(b"Tasker.Task.Starting", evidence)
            self.assertIn(b"Node.PipelineNode.Failed", evidence)
            self.assertIn(b"Node.Action.Failed", evidence)
            self.assertIn(b"raw.rows=1440", evidence)
            self.assertNotIn(b"BEFORE-RUN", evidence)
            self.assertNotIn(b" OLD", evidence)
            self.assertNotIn(b"unrelated debug", evidence)

    def test_output_and_each_text_are_bounded_and_latest_evidence_survives(self):
        lines = "".join("2026-10-28 11:00:01 " + "x" * 30 + "\n" for _ in range(80))
        self.source("2026-10-28-1.log", lines + "2026-10-28 11:00:02 final-failure\n")
        self.source("go-service.log", '{"time":"2026-10-28T11:00:01","message":"' + "y" * 8000 + '"}\n')
        with patch.object(diag, "TEXT_LIMIT", 512), patch.object(diag, "TOTAL_LIMIT", 4096):
            with self.bundle() as archive:
                info = archive.infolist()
                self.assertLessEqual(sum(entry.file_size for entry in info), 4096)
                for entry in info:
                    if entry.filename.endswith(".log"):
                        self.assertLessEqual(entry.file_size, 512)
                self.assertIn(b"final-failure", archive.read("app/2026-10-28-1.log"))

    def test_only_three_fresh_screenshots_under_individual_and_total_limits(self):
        for i in range(5):
            self.source("on_error/%d.png" % i, b"p" * 300, age=i + 1)
        self.source("on_error/too-big.png", b"p" * 700, age=8)
        self.source("on_error/old.png", b"p", fresh=False)
        self.source("record/unrelated.png", b"other")
        with patch.object(diag, "SCREENSHOT_LIMIT", 512), patch.object(diag, "TOTAL_LIMIT", 2048):
            with self.bundle() as archive:
                images = [name for name in archive.namelist() if name.startswith("on_error/")]
                self.assertEqual(len(images), 3)
                self.assertEqual(set(images), {"on_error/0.png", "on_error/3.png", "on_error/4.png"})
                self.assertNotIn("on_error/too-big.png", images)
                self.assertNotIn("on_error/old.png", images)
                self.assertNotIn("record/unrelated.png", archive.namelist())
                self.assertLessEqual(sum(i.file_size for i in archive.infolist()), 2048)
        for index in range(1, 5):
            (self.debug / "on_error" / ("%d.png" % index)).unlink()
        (self.debug / "on_error" / "too-big.png").unlink()
        with self.bundle() as archive:
            self.assertEqual([name for name in archive.namelist() if name.startswith("on_error/")],
                             ["on_error/0.png"], "首张和末张重合时只能保存一次")

    def test_giant_log_line_does_not_hide_later_failure(self):
        self.source("maafw.log", "[2026-10-28 11:00:01.000] " + "x" * 4000 + "\n"
                    "[2026-10-28 11:00:02.000] Node.Recognition.Failed after-giant-line\n")
        with patch.object(diag, "LINE_LIMIT", 128):
            with self.bundle() as archive:
                evidence = archive.read("maafw-key-events.log")
                self.assertIn(b"after-giant-line", evidence)
                self.assertNotIn(b"x" * 100, evidence)

    def test_recognition_retry_noise_cannot_evict_either_account_lifecycle(self):
        first = ("[2026-10-28 11:00:01.000] Tasker.Task.Succeeded "
                 "task_id=200000012 entry=DailyRewardStart\n")
        retries = "".join("[2026-10-28 11:00:02.000] Node.Recognition.Failed retry=%d\n" % i
                          for i in range(100))
        second = ("[2026-10-28 11:00:03.000] Tasker.Task.Succeeded "
                  "task_id=200000019 entry=DailyRewardStart\n")
        self.source("maafw.log", first + retries + second)
        with patch.object(diag, "TEXT_LIMIT", 1024), patch.object(diag, "TOTAL_LIMIT", 4096):
            with self.bundle() as archive:
                evidence = archive.read("maafw-key-events.log")
                self.assertIn(b"task_id=200000012", evidence)
                self.assertIn(b"task_id=200000019", evidence)
                self.assertIn(b"retry=99", evidence)
                self.assertLess(evidence.index(b"task_id=200000012"), evidence.index(b"task_id=200000019"))
                self.assertLessEqual(len(evidence), 1024)
                self.assertLessEqual(sum(i.file_size for i in archive.infolist()), 4096)

    def test_source_links_cannot_pull_in_unrelated_files(self):
        outside = self.root / "outside.log"
        outside.write_text("2026-10-28 11:00:01 unrelated-secret\n", encoding="utf-8")
        os.utime(outside, (self.started + 1, self.started + 1))
        try:
            (self.debug / "go-service.log").symlink_to(outside)
        except OSError as error:
            self.skipTest("File symlink unavailable: %s" % error)
        with self.bundle() as archive:
            self.assertNotIn("go-service.log", archive.namelist())
            self.assertNotIn(b"unrelated-secret", b"\n".join(
                archive.read(name) for name in archive.namelist()))

    def test_archive_errors_return_none_and_remove_temporary_files(self):
        self.source("go-service.log", '{"time":"2026-10-28T11:00:01"}\n')
        with patch.object(diag.zipfile.ZipFile, "writestr", side_effect=OSError("disk busy")):
            self.assertIsNone(diag.save_failure_bundle(self.debug, self.output, self.started, "failed"))
        self.assertEqual(list(self.output.iterdir()), [])

    def test_retention_only_removes_module_owned_archives(self):
        self.output.mkdir()
        unrelated = self.output / "someone-elses.zip"
        unrelated.write_bytes(b"leave me")
        suspicious = self.output / "maaend-failure-user-backup.zip"
        suspicious.write_bytes(b"leave me too")
        for _ in range(7):
            self.assertIsNotNone(diag.save_failure_bundle(
                self.debug, self.output, self.started, "failed"))
        owned = [path for path in self.output.iterdir() if diag.OWN_ARCHIVE_RE.fullmatch(path.name)]
        self.assertEqual(len(owned), 5)
        self.assertTrue(unrelated.exists())
        self.assertTrue(suspicious.exists())


if __name__ == "__main__":
    unittest.main()
