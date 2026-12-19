# -*- coding: utf-8 -*-
"""任务准备必须发生在具体脚本启动前，并服从停止与失败收尾。"""
import os
import threading
import tempfile
import unittest
from unittest.mock import Mock, patch

import runner_core as rc


def plugin(name):
    return {"name": name, "launcher": __file__, "args": [],
            "wait_mode": "helper", "helper_processes": [],
            "game_processes": []}


class TestTaskPreparation(unittest.TestCase):
    def run_queue(self, prepare, plugins, stop=None):
        events, logs, launched = [], [], []
        runner = rc.Runner(logs.append, stop, events.append, settle_sec=0,
                           prepare_task=prepare)

        def launch(cmd, **_kwargs):
            launched.append(cmd)
            return Mock(pid=12345)

        with (patch.object(rc, "_ProcessOwnership"),
              patch.object(rc, "_tasklist_running", return_value=False),
              patch.object(rc.subprocess, "Popen", side_effect=launch)):
            runner.run_all(plugins)
        return events, logs, launched

    def test_preparation_runs_before_each_real_launch(self):
        order = []

        def prepare(p):
            order.append((p["name"], "prepare"))

        runner = rc.Runner(lambda _msg: None, settle_sec=0, prepare_task=prepare)
        first, second = plugin("first"), plugin("endfield")
        first["args"], second["args"] = ["first"], ["endfield"]

        def launch(cmd, **_kwargs):
            order.append((cmd[1], "launch"))
            return Mock(pid=12345)

        with (patch.object(rc, "_ProcessOwnership"),
              patch.object(rc, "_tasklist_running", return_value=False),
              patch.object(rc.subprocess, "Popen", side_effect=launch)):
            runner.run_all([first, second])
        self.assertEqual(order, [("first", "prepare"), ("first", "launch"),
                                 ("endfield", "prepare"), ("endfield", "launch")])

    def test_only_owned_maaend_gui_is_minimized(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "MaaEnd.exe")
            open(path, "wb").close()
            endfield = dict(plugin("endfield"), launcher=path, preset_game_id="endfield")
            ordinary = dict(plugin("ordinary"), launcher=path)
            current = Mock(pid=54321)
            with (patch.object(rc, "_ProcessOwnership"),
                  patch.object(rc, "_minimize_maaend_window") as minimize,
                  patch.object(rc.subprocess, "Popen", return_value=current)):
                runner = rc.Runner(lambda _msg: None, settle_sec=0)
                runner.run_all([ordinary, endfield])
            minimize.assert_called_once_with(current)

    def test_stop_during_preparation_prevents_launch(self):
        stop = threading.Event()
        events, _logs, launched = self.run_queue(
            lambda _p: stop.set(), [plugin("endfield")], stop)
        self.assertEqual(launched, [])
        self.assertEqual(events[-1]["result"], "stopped")

    def test_timeout_during_preparation_prevents_launch(self):
        prepare = Mock()
        with patch.object(rc.Runner, "_task_timeout_expired", return_value=True):
            events, _logs, launched = self.run_queue(prepare, [plugin("endfield")])
        prepare.assert_called_once()
        self.assertEqual(launched, [])
        finished = [e for e in events if e.get("type") == "task_finished"]
        self.assertEqual(finished[0]["task_status"], rc.TASK_INCOMPLETE)

    def test_preparation_failure_does_not_start_failed_task_and_queue_continues(self):
        def prepare(p):
            if p["name"] == "bad":
                raise OSError("display unavailable")

        events, logs, launched = self.run_queue(prepare, [plugin("bad"), plugin("ok")])
        self.assertEqual(len(launched), 1)
        self.assertIn("display unavailable", "\n".join(logs))
        failed = [e for e in events if e.get("type") == "task_finished"
                  and e.get("name") == "bad"]
        self.assertEqual(failed[0]["result"], "failed")

    def test_invalid_task_is_skipped_without_preparation(self):
        prepare = Mock()
        bad = plugin("missing")
        bad["launcher"] = os.path.join(os.path.dirname(__file__), "absent-launcher.exe")
        _events, _logs, launched = self.run_queue(prepare, [bad])
        prepare.assert_not_called()
        self.assertEqual(launched, [])


class TestMaaEndReporting(unittest.TestCase):
    def plugin(self):
        return {"name": "MaaEnd", "launcher": __file__,
                "log_file": "20*.log", "completion_mode": "maaend_two_accounts",
                "daily_done_patterns": ["收到停止自身请求"],
                "daily_pending_patterns": ["任务启动失败"]}

    def watcher(self, path="app.log"):
        watcher = Mock(path=path, _started_at=1000)
        watcher.finish.return_value = {
            "task_status": "incomplete", "daily_done": [],
            "daily_pending": ["双账号日常仅确认 0/2 轮完成。"],
            "diagnostics": ["MaaEnd 19:13:50 DailyRewards 任务失败。"],
            "truncated": {},
        }
        return watcher

    def test_auxiliary_failure_is_reported_without_app_log(self):
        logs = []
        runner = rc.Runner(logs.append, settle_sec=0)
        status = runner._report_task_result(self.plugin(), self.watcher(path=None))
        self.assertEqual(status, rc.TASK_INCOMPLETE)
        self.assertIn("0/2", "\n".join(logs))

    def test_failure_diagnostics_are_in_persistent_run_log(self):
        logs = []
        runner = rc.Runner(logs.append, settle_sec=0)
        runner._report_task_result(self.plugin(), self.watcher())
        self.assertIn("[诊断]", "\n".join(logs))
        self.assertIn("19:13:50 DailyRewards", "\n".join(logs))

    def test_failed_run_saves_evidence_before_next_launch_cleans_debug(self):
        logs = []
        archive = Mock()
        archive.save_failure_bundle.return_value = "diagnostics/failure.zip"
        runner = rc.Runner(logs.append, settle_sec=0, diagnostics_dir="test-output")
        with patch.object(rc, "_maaend_diagnostics", archive):
            status = runner._report_task_result(self.plugin(), self.watcher())
        self.assertEqual(status, rc.TASK_INCOMPLETE)
        call = archive.save_failure_bundle.call_args
        self.assertEqual(call.args[:3],
                         (os.path.join(os.path.dirname(__file__), "debug"),
                          "test-output", 1000))
        self.assertIn("DailyRewards", call.args[3])
        self.assertIn("failure.zip", "\n".join(logs))

    def test_evidence_write_failure_preserves_daily_result(self):
        logs = []
        archive = Mock()
        archive.save_failure_bundle.side_effect = OSError("disk full")
        runner = rc.Runner(logs.append, settle_sec=0, diagnostics_dir="test-output")
        with patch.object(rc, "_maaend_diagnostics", archive):
            status = runner._report_task_result(self.plugin(), self.watcher())
        self.assertEqual(status, rc.TASK_INCOMPLETE)
        self.assertIn("disk full", "\n".join(logs))

    def test_maaend_client_log_is_wired_to_the_launcher_debug_folder(self):
        runner = rc.Runner(lambda _msg: None, settle_sec=0)
        watcher = runner._start_log_watcher(self.plugin())
        self.assertEqual(watcher.client_log.pattern,
                         os.path.join(os.path.dirname(__file__), "debug", "mxu-tauri.log"))


if __name__ == "__main__":
    unittest.main()
