# -*- coding: utf-8 -*-
"""终末地在实际启动前复核显示设置；桌面、进程及恢复记录均隔离。"""
import os
import sys
import tempfile
import types
import unittest
from contextlib import ExitStack
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication
from ui_qt import run_controller as controller


class TestTaskLaunchPreparation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.desktop = (2560, 1600)
        self.switched = []
        self.launched = []
        self.launch_states = []
        self.sync_count = 0
        self.window_sizes = []
        self.sync_hook = None
        self.first_task_resolution = (2560, 1600)
        self.ctrl = controller.RunController({"run_resolution": "2560x1440"})
        self.ctrl._timer.stop()
        self.addCleanup(self.ctrl.deleteLater)
        dc = controller.display_ctrl

        def set_resolution(w, h):
            self.desktop = (w, h)
            self.switched.append(self.desktop)
            return True, "fake desktop changed"

        def sync_endfield(w, h, game_running=False):
            self.sync_count += 1
            self.window_sizes.append((w, h))
            if self.sync_hook:
                self.sync_hook(self.sync_count)
            return True, {"sync_no": self.sync_count}, "fake endfield synchronized"

        def popen(cmd, **_kwargs):
            name = os.path.basename(cmd[0])
            self.launched.append((name, self.desktop))
            self.launch_states.append(dc._read_state())
            if name == "first.exe":
                # 前序游戏退出时把桌面改回用户的游玩分辨率。
                self.desktop = self.first_task_resolution
            return types.SimpleNamespace(pid=123456, poll=lambda: 0)

        mock_os = types.SimpleNamespace(name="nt", path=os.path, remove=os.remove)
        patches = (
            patch.object(controller, "LOG_DIR", os.path.join(self.tmp, "logs")),
            patch.object(controller, "DAILY_STATE_FILE", os.path.join(self.tmp, "daily.json")),
            patch.object(controller, "refresh_pattern_fields"),
            patch.object(controller.run_stats, "resolve_queue_timeout_min", return_value=0),
            patch.object(controller.run_stats, "resolve_task_budgets", return_value={}),
            patch.object(controller.power_ctrl, "hold_awake"),
            patch.object(controller.power_ctrl, "hold_display"),
            patch.object(dc, "STATE_FILE", os.path.join(self.tmp, "display-state.json")),
            patch.object(dc, "os", mock_os),
            patch.object(dc, "current_resolution", side_effect=lambda: self.desktop),
            patch.object(dc, "set_resolution", side_effect=set_resolution),
            patch.object(controller.game_resolution, "sync", return_value=(False, None, "")),
            patch.object(controller.game_resolution, "restore_original"),
            patch.object(controller.endfield_resolution, "sync", side_effect=sync_endfield),
            patch.object(controller.endfield_resolution, "restore_original", return_value=(True, "restored")),
            patch.object(controller.runner_core, "snapshot_running_processes", return_value=set()),
            patch.object(controller.runner_core, "_tasklist_running", return_value=False),
            patch.object(controller.runner_core, "_ProcessOwnership"),
            patch.object(controller.runner_core.Runner, "_wait_until_all_gone", return_value="gone"),
            patch.object(controller.runner_core.Runner, "_start_log_watcher", return_value=None),
            patch.object(controller.runner_core.Runner, "_report_task_result", return_value="completed"),
            patch.object(controller.runner_core.subprocess, "Popen", side_effect=popen),
        )
        for item in patches:
            self.stack.enter_context(item)
        self.endfield_restore = controller.endfield_resolution.restore_original

    def plugin(self, name, game_id=None):
        path = os.path.join(self.tmp, name + ".exe")
        with open(path, "wb"):
            pass
        return {"name": name, "launcher": path, "preset_game_id": game_id,
                "wait_mode": "helper", "helper_processes": [], "game_processes": []}

    def run_queue(self, plugins):
        runner_class = controller.runner_core.Runner
        with patch.object(controller.runner_core, "Runner", wraps=runner_class) as constructor:
            self.ctrl.begin_run(plugins)
            self.ctrl._run_thread.join(5)
            self.assertFalse(self.ctrl._run_thread.is_alive())
            self.assertEqual(constructor.call_args.kwargs["diagnostics_dir"],
                             os.path.join(self.tmp, "logs", "diagnostics"))
        return "\n".join(item[1] for item in list(self.ctrl.log_queue.queue)
                         if item[0] == "line")

    def test_drift_is_repaired_before_endfield_popen_and_original_is_restored(self):
        self.first_task_resolution = (1920, 1080)
        text = self.run_queue([self.plugin("first"), self.plugin("endfield", "endfield")])
        self.assertEqual(self.launched,
                         [("first.exe", (2560, 1440)), ("endfield.exe", (2560, 1440))])
        self.assertEqual(self.launch_states, [(2560, 1600), (2560, 1600)])
        self.assertEqual(self.desktop, (2560, 1600), "不得把排队期间的漂移值当成还原值")
        self.assertEqual(self.sync_count, 2, "启动终末地前必须再次同步其游戏显示设置")
        self.endfield_restore.assert_called_once_with({"sync_no": 2})
        self.assertEqual(self.window_sizes, [(1920, 1080), (1920, 1080)])
        self.assertIn("1920x1080", text)
        self.assertIn("2560x1440", text)

    def test_target_unchanged_does_not_switch_desktop_again(self):
        self.run_queue([self.plugin("endfield", "endfield")])
        self.assertEqual(self.switched, [(2560, 1440), (2560, 1600)])
        self.assertEqual(self.sync_count, 2)

    def test_first_game_restores_1600_then_endfield_reapplies_1440(self):
        self.run_queue([self.plugin("first"), self.plugin("endfield", "endfield")])
        self.assertEqual(self.launched,
                         [("first.exe", (2560, 1440)), ("endfield.exe", (2560, 1440))])
        self.assertEqual(self.sync_count, 2)

    def test_already_stopped_callback_does_not_touch_display(self):
        self.ctrl.stop_event.set()
        self.ctrl._prepare_task_for_launch(self.plugin("endfield", "endfield"),
                                           (2560, 1440))
        self.assertEqual(self.switched, [])
        self.assertEqual(self.sync_count, 0)
        controller.display_ctrl.current_resolution.assert_not_called()

    def test_queue_without_endfield_has_no_launch_resolution_recheck(self):
        self.run_queue([self.plugin("first"), self.plugin("other")])
        self.assertEqual(self.launched[-1], ("other.exe", (2560, 1600)))
        self.assertEqual(self.sync_count, 0)
        self.assertEqual(self.switched, [(2560, 1440)])

    def test_resolution_off_never_changes_desktop(self):
        self.ctrl.settings["run_resolution"] = "off"
        self.run_queue([self.plugin("endfield", "endfield")])
        self.assertEqual(self.launched, [("endfield.exe", (2560, 1600))])
        self.assertEqual(self.switched, [])
        self.assertEqual(self.sync_count, 2)

    def test_stop_during_task_preparation_prevents_launch(self):
        def stop_on_second_sync(count):
            if count == 2:
                self.ctrl.stop_event.set()

        self.sync_hook = stop_on_second_sync
        self.run_queue([self.plugin("first"), self.plugin("endfield", "endfield")])
        self.assertEqual(self.launched, [("first.exe", (2560, 1440))])
        self.assertTrue(self.ctrl.stop_event.is_set())


if __name__ == "__main__":
    unittest.main()
