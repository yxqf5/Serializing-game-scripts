# -*- coding: utf-8 -*-
"""ui_qt 离屏冒烟测试:不依赖显示器,验证主窗口构建/页面切换/日志上限/定时任务。"""
import datetime
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import schedule_core  # noqa: E402
from PySide6.QtCore import QEvent, Qt, QTime  # noqa: E402
from PySide6.QtGui import QWindow  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QComboBox, QDialog, QMessageBox, QSizePolicy, QSpinBox,
    QSystemTrayIcon, QTimeEdit,
)
from ui_qt import core_glue as glue  # noqa: E402
from ui_qt import widgets  # noqa: E402


def setUpModule():
    """所有真实控制器收尾均保存到临时目录，不能污染用户的运行历史。"""
    from ui_qt import run_controller
    import display_ctrl
    import game_resolution
    import endfield_resolution

    log_tmp = tempfile.TemporaryDirectory(prefix="game-assistant-qt-logs-")
    unittest.addModuleCleanup(log_tmp.cleanup)
    # run_controller 直接导入了 LOG_DIR，必须同时隔离它和界面使用的来源。
    for module in (glue, run_controller):
        log_patch = patch.object(module, "LOG_DIR", log_tmp.name)
        log_patch.start()
        unittest.addModuleCleanup(log_patch.stop)
    # 构造窗口会恢复上次运行的显示状态；单元测试不能恢复/清除真实队列
    # 正在使用的记录。针对恢复行为的用例仍可在各自作用域注入返回值。
    for module, method in ((display_ctrl, "restore_if_needed"),
                           (game_resolution, "restore_pending"),
                           (endfield_resolution, "restore_pending")):
        native_patch = patch.object(module, method, return_value=(False, ""))
        native_patch.start()
        unittest.addModuleCleanup(native_patch.stop)


class TestUiQt(unittest.TestCase):
    app = None
    win = None

    @classmethod
    def setUpClass(cls):
        cls._settings_tmp = tempfile.TemporaryDirectory()
        path = os.path.join(cls._settings_tmp.name, "settings.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(glue.load_settings(), fh)
        cls._settings_patch = patch.object(glue, "SETTINGS_FILE", path)
        cls._settings_patch.start()
        cls.app = QApplication.instance() or QApplication([])
        from ui_qt.app import MainWindow
        cls.win = MainWindow()
        # 测试只改内存里的 settings,关窗前还原,避免写回真实 settings.json
        cls._orig_settings = dict(cls.win.settings)

    @classmethod
    def tearDownClass(cls):
        cls.win.pages["settings"].discard_changes()
        cls.win.settings.clear()
        cls.win.settings.update(cls._orig_settings)
        cls.win.close()
        cls._settings_patch.stop()
        cls._settings_tmp.cleanup()

    def tearDown(self):
        self.win.pages["settings"].discard_changes()

    # ---- 原有冒烟 ----
    def test_main_window_boots(self):
        self.assertIsNotNone(self.win.home_page)
        self.assertIsNotNone(self.win.controller)

    def test_switch_pages(self):
        for name in ("home", "add", "edit", "first_run", "help", "settings"):
            self.win.go(name)
        self.win.go("home")

    def test_log_append_and_cap(self):
        panel = self.win.home_page.log_panel
        lines = [("[信息] 行 %d" % i, None) for i in range(glue.LOG_VIEW_LINES + 100)]
        panel.append_lines(lines)
        doc = panel.text_edit.document()
        self.assertLessEqual(doc.blockCount(), glue.LOG_VIEW_LINES)
        self.assertGreater(doc.blockCount(), 1000)   # 上限提到 2000 后不再是 600

    # ---- 日志工具栏:专注按钮样式与防溢出 ----
    def test_log_focus_button_ghost_styled(self):
        """专注按钮必须与其他工具按钮一致套幽灵样式(此前是系统默认浅色)。"""
        panel = self.win.home_page.log_panel
        self.assertIn("transparent", panel.log_focus_btn.styleSheet())
        for btn in (panel._copy_btn, panel._clear_btn,
                    panel._export_btn, panel._history_btn):
            self.assertEqual(btn.styleSheet(), panel.log_focus_btn.styleSheet())

    def test_log_toolbar_labels_shrinkable(self):
        """窗口变窄时标签先被裁剪,右侧按钮不被挤出可视区。"""
        panel = self.win.home_page.log_panel
        for lbl in (panel.log_save_lbl, panel.log_count_lbl):
            self.assertEqual(lbl.sizePolicy().horizontalPolicy(),
                             QSizePolicy.Policy.Ignored)
            self.assertEqual(lbl.minimumWidth(), 0)

    def test_refresh_toolbar_updates_focus_button(self):
        """refresh_toolbar 已接线:调用后专注按钮保持幽灵样式与字体。"""
        panel = self.win.home_page.log_panel
        panel.refresh_toolbar()
        self.assertIn("transparent", panel.log_focus_btn.styleSheet())
        self.assertEqual(panel.log_focus_btn.font().pointSize(),
                         panel._copy_btn.font().pointSize())

    # ---- 托盘与关闭行为 ----
    def test_tray_created(self):
        self.assertIsNotNone(getattr(self.win, "_tray", None))
        self.assertIsNotNone(self.win._tray_act_show)
        self.assertIsNotNone(self.win._tray_act_quit)

    def test_close_to_tray_hides_instead_of_exit(self):
        self.win.settings["close_to_tray"] = True
        self.win.show_main_window()
        self.win._tray.show()
        with patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True):
            self.assertFalse(self.win.close())
        self.assertFalse(self.win.isVisible())   # 隐藏到托盘,程序未退出
        self.win.show_main_window()
        self.assertTrue(self.win.isVisible())

    def test_close_to_tray_keeps_main_window_when_system_tray_unavailable(self):
        """无系统托盘时，不能隐藏唯一可操作窗口或结束定时任务。"""
        self.win.settings["close_to_tray"] = True
        self.win.show_main_window()
        self.win._tray.show()
        with (patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=False),
              patch.object(self.win, "append_log") as append_log):
            self.assertFalse(self.win.close())
        self.assertTrue(self.win.isVisible())
        self.assertTrue(self.win._sched_timer.isActive())
        append_log.assert_called_once()
        self.assertIn("托盘", append_log.call_args.args[0])
        self.assertEqual(append_log.call_args.kwargs["level"], "warn")

    def test_close_to_tray_restores_main_window_when_icon_hidden(self):
        """托盘设施可用但图标未展示时，同样保留可找回的主窗口。"""
        self.win.settings["close_to_tray"] = True
        self.win.hide()
        self.win._tray.hide()
        try:
            with (patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True),
                  patch.object(self.win, "append_log") as append_log):
                self.assertFalse(self.win.close())
            self.assertTrue(self.win.isVisible())
            self.assertTrue(self.win._sched_timer.isActive())
            append_log.assert_called_once()
        finally:
            self.win._tray.show()

    def test_force_quit_closes_window(self):
        from ui_qt.app import MainWindow
        win2 = MainWindow()
        win2.settings["close_to_tray"] = True
        win2.show()
        win2._force_quit = True
        with (patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=False),
              patch.object(QApplication, "quit")):
            self.assertTrue(win2.close())
        self.assertFalse(win2.isVisible())
        win2.deleteLater()

    def test_tray_quit_exits_event_loop_when_main_window_already_hidden(self):
        """隐藏窗不会触发 lastWindowClosed，托盘退出仍须结束真实事件循环。"""
        import subprocess
        import textwrap

        code = textwrap.dedent("""
            from contextlib import ExitStack
            from unittest.mock import patch
            from PySide6.QtCore import QTimer
            from PySide6.QtWidgets import QApplication
            from ui_qt.app import MainWindow

            settings = dict(first_run_done=True, schedule_enabled=False,
                            close_to_tray=True, theme="极简")
            app = QApplication([])
            with ExitStack() as stack:
                for target, result in (
                    ("ui_qt.core_glue.load_settings", settings),
                    ("ui_qt.core_glue.save_settings", None),
                    ("display_ctrl.restore_if_needed", (False, "")),
                    ("game_resolution.restore_pending", (False, "")),
                    ("endfield_resolution.restore_pending", (False, "")),
                    ("power_ctrl.cancel_wake_timer", None),
                    ("power_ctrl.release_awake", None),
                    ("power_ctrl.release_display", None),
                ):
                    stack.enter_context(patch(target, return_value=result))
                win = MainWindow()
                win.show()
                win.hide()
                expired = []
                def timeout():
                    expired.append(True)
                    app.quit()
                QTimer.singleShot(40, win._quit_from_tray)
                QTimer.singleShot(400, timeout)
                app.exec()
                assert not expired, "hidden-window tray quit left the event loop running"
                print("EXPLICIT_TRAY_EXIT_OK")
        """)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
        result = subprocess.run(
            [sys.executable, "-c", code], env=env,
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("EXPLICIT_TRAY_EXIT_OK", result.stdout)

    def test_controller_idle(self):
        self.assertFalse(self.win.controller.running)
        self.assertEqual(self.win.controller.run_state.get("state"), "idle")

    def test_finish_run_emits_signals_once(self):
        # _finish_run 曾把 state_changed/finished 各发射两次(复制粘贴残留),
        # 订阅者全部双跑;这里直接调用并计数,保证每轮结束只发一次。
        from ui_qt.run_controller import RunController
        ctrl = RunController({})
        counts = {"state": 0, "finished": 0}
        ctrl.state_changed.connect(lambda _s: counts.__setitem__("state", counts["state"] + 1))
        ctrl.finished.connect(lambda: counts.__setitem__("finished", counts["finished"] + 1))
        ctrl._finish_run()   # _run_started_at 为 None → 跳过保存,只走收尾与信号
        ctrl._timer.stop()
        self.assertEqual(counts["state"], 1, "state_changed 应只发射一次")
        self.assertEqual(counts["finished"], 1, "finished 应只发射一次")

    def test_shutdown_waits_for_done_before_saving_complete_log(self):
        """确认退出后日志应等清理完成再保存，不能把尚在运行的轮次提前结算。"""
        import tempfile as _tf
        from unittest.mock import patch
        from ui_qt import run_controller as rc_mod
        from ui_qt.run_controller import RunController
        ctrl = RunController({})
        ctrl._timer.stop()
        ctrl._run_pending = True
        ctrl.run_state.update(state="running", total=2)
        ctrl._run_started_at = datetime.datetime.now() - datetime.timedelta(minutes=3)
        ctrl._run_tasks = [("原神", "completed")]
        ctrl._run_log_buffer = [("[05:00:01] 开始串行执行，共 2 个游戏。", None)]
        with (_tf.TemporaryDirectory() as d, patch.object(rc_mod, "LOG_DIR", d),
              patch.object(rc_mod.power_ctrl, "release_awake"),
              patch.object(rc_mod.power_ctrl, "release_display"),
              patch.object(rc_mod.power_ctrl, "input_idle_seconds", return_value=0),
              patch.object(rc_mod.power_ctrl, "video_idle_timeout_sec", return_value=300),
              patch.object(rc_mod.notify_core, "notify_run_finished")):
            ctrl.request_shutdown()
            self.assertEqual(os.listdir(d), [], "清理尚未完成时不应提前保存日志")
            self.assertTrue(ctrl.run_in_progress)
            self.assertIsNotNone(ctrl._run_started_at)
            ctrl._enqueue_log("外部脚本和显示模式已清理", level="ok")
            ctrl.log_queue.put(("__DONE__", None, None))
            ctrl._drain()
            files = os.listdir(d)
            self.assertTrue(any(n.endswith(".md") for n in files),
                            "正常收尾后应保存本轮完整日志:%s" % files)
            with open(os.path.join(d, [n for n in files if n.endswith(".md")][0]),
                      encoding="utf-8") as f:
                text = f.read()
        self.assertIn("用户停止", text)
        self.assertIn("开始串行执行", text)
        self.assertIn("外部脚本和显示模式已清理", text)
        self.assertTrue(ctrl.stop_event.is_set(), "退出时应置停止标记")
        self.assertIsNone(ctrl._run_started_at, "保存后应清运行起点")
        self.assertFalse(ctrl.run_in_progress)

    def test_close_waits_even_after_queue_finished_event(self):
        """队列完成事件先到、外部清理仍在进行时，窗口必须继续等待。"""
        import threading
        import time
        from ui_qt import run_controller as rc_mod
        from ui_qt.app import MainWindow

        queued = threading.Event()
        allow_cleanup = threading.Event()
        cleaned = threading.Event()
        win2 = MainWindow()
        win2.settings.update(close_to_tray=False, run_resolution="off",
                             schedule_enabled=False)
        win2._sched_next = None
        win2.show()
        finished = []
        win2.controller.finished.connect(lambda: finished.append(True))

        def fake_run_all(_plugins):
            win2.controller._enqueue_run_event(
                {"type": "queue_finished", "result": "completed"})
            queued.set()
            allow_cleanup.wait(5)
            cleaned.set()

        def pump_until(predicate, timeout=4):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                self.app.processEvents()
                if predicate():
                    return True
                time.sleep(0.01)
            return False

        try:
            with (patch.object(rc_mod.runner_core, "Runner") as runner_type,
                  patch.object(rc_mod, "refresh_pattern_fields"),
                  patch.object(rc_mod.run_stats, "resolve_queue_timeout_min",
                               return_value=0),
                  patch.object(rc_mod.run_stats, "resolve_task_budgets",
                               return_value={}),
                  patch.object(rc_mod.power_ctrl, "hold_awake"),
                  patch.object(rc_mod.power_ctrl, "hold_display"),
                  patch.object(rc_mod.power_ctrl, "release_awake"),
                  patch.object(rc_mod.power_ctrl, "release_display"),
                  patch.object(rc_mod.power_ctrl, "input_idle_seconds", return_value=0),
                  patch.object(rc_mod.power_ctrl, "video_idle_timeout_sec", return_value=300),
                  patch.object(rc_mod.notify_core, "notify_run_finished"),
                  patch.object(rc_mod, "LOG_DIR", self._settings_tmp.name),
                  patch("ui_qt.app.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.Yes) as question):
                runner_type.return_value.run_all.side_effect = fake_run_all
                win2.controller.begin_run([{"name": "测试任务", "enabled": True}])
                self.assertTrue(queued.wait(3))
                self.assertTrue(pump_until(
                    lambda: win2.controller.run_state["state"] == "finished"))
                self.assertTrue(win2.controller.run_in_progress)
                win2.close()
                question.assert_called_once()
                self.assertTrue(win2.isVisible(), "外部清理未完成，不得关窗")
                self.assertTrue(win2.controller.stop_event.is_set())
                self.assertFalse(finished)
                allow_cleanup.set()
                self.assertTrue(pump_until(lambda: bool(finished) and not win2.isVisible()),
                                "清理完成后应自动退出")
                self.assertTrue(cleaned.is_set())
                self.assertFalse(win2.controller.run_in_progress)
        finally:
            allow_cleanup.set()
            thread = win2.controller._run_thread
            if thread is not None:
                thread.join(5)
            win2.controller._timer.stop()
            if win2.isVisible():
                win2._force_quit = True
                win2.close()
            win2.deleteLater()

    def test_done_waits_for_queued_task_results(self):
        """完成标记到达时若任务事件仍积压，最终摘要要先处理完这些结果。"""
        from ui_qt import run_controller as rc_mod
        from ui_qt.run_controller import RunController

        ctrl = RunController({})
        ctrl._timer.stop()
        ctrl._run_pending = True
        ctrl.run_state.update(state="running", total=150)
        finished = []
        ctrl.finished.connect(lambda: finished.append(len(ctrl._run_tasks)))
        for index in range(1, 151):
            ctrl._enqueue_run_event({"type": "task_finished", "name": "任务 %d" % index,
                                     "index": index, "total": 150,
                                     "result": "completed"})
        ctrl._enqueue_run_event({"type": "queue_finished", "result": "completed"})
        ctrl.log_queue.put(("__DONE__", None, None))
        with (patch.object(rc_mod.power_ctrl, "release_awake"),
              patch.object(rc_mod.power_ctrl, "release_display"),
              patch.object(rc_mod.power_ctrl, "input_idle_seconds", return_value=0),
              patch.object(rc_mod.power_ctrl, "video_idle_timeout_sec", return_value=300),
              patch.object(rc_mod.notify_core, "notify_run_finished")):
            ctrl._drain()
            self.assertFalse(finished)
            self.assertTrue(ctrl.run_in_progress)
            for _ in range(10):
                ctrl._drain()
                if finished:
                    break
        self.assertEqual(finished, [150])
        self.assertFalse(ctrl.run_in_progress)

    def test_task_and_queue_labels_follow_daily_completion_status(self):
        """脚本正常退出但每日未完成时，任务行及整轮都不得显示完成。"""
        from ui_qt.run_controller import RunController

        ctrl = RunController({})
        ctrl._timer.stop()
        ctrl.run_state.update(state="running", total=1)
        received = []
        ctrl.run_event.connect(received.append)
        ctrl._apply_run_event({"type": "task_finished", "name": "终末地",
                               "index": 1, "total": 1,
                               "result": "completed", "task_status": "incomplete"})
        self.assertEqual(ctrl.run_state["message"], "未完成")
        self.assertEqual(ctrl._run_tasks[0][1], "incomplete")
        # 即使旧 Runner 错发 completed，控制器也要按已收到的任务结果纠偏。
        ctrl._apply_run_event({"type": "queue_finished", "result": "completed",
                               "completed_count": 1, "incomplete_count": 0,
                               "unknown_count": 0})
        self.assertEqual(ctrl.run_state["result"], "partial")
        self.assertIn("1 项未完成", ctrl.run_state["message"])
        self.assertEqual(received[-1]["result"], "partial")

    def test_parallel_unknown_and_partial_run_are_not_shown_as_success(self):
        """并行任务无完成证据时，主页与全局状态栏均提示未确认。"""
        from ui_qt.run_controller import RunController

        ctrl = RunController({})
        ctrl._timer.stop()
        ctrl.run_state.update(state="running", total=0)
        ctrl._apply_run_event({"type": "task_finished", "name": "并行任务",
                               "parallel": True, "result": "completed",
                               "task_status": "unknown"})
        self.assertIn("完成情况未确认", ctrl.run_state["message"])
        ctrl._apply_run_event({"type": "queue_finished", "result": "partial",
                               "completed_count": 0, "incomplete_count": 0,
                               "unknown_count": 1})
        self.assertIn("1 项未能确认", ctrl.run_state["message"])

        previous = dict(self.win.controller.run_state)
        try:
            self.win.home_page.hero.update_run(ctrl._snapshot())
            self.assertEqual(self.win.home_page.hero.headline_lbl.text(),
                             "本轮有任务未确认")
            self.win.controller.run_state = ctrl._snapshot()
            self.win._update_global_run_bar()
            self.assertIn(self.win._theme()["warn"],
                          self.win.global_state_dot.styleSheet())
        finally:
            self.win.controller.run_state = previous
            self.win.home_page.hero.update_run(previous)
            self.win._update_global_run_bar()

    def test_scheduled_preflight_error_logs_instead_of_modal(self):
        """定时触发的阻断性错误不弹无人值守的模态框,写日志跳过本轮。

        凌晨到点自动开跑时,弹 critical 模态框没人点会一直挂着,挡住后续
        交互且次日定时继续叠加弹窗;定时模式应与警告同策略(写日志自动过)。
        """
        from PySide6.QtWidgets import QMessageBox
        import unittest.mock
        issues = [{"level": "error", "plugin_name": "",
                   "message": "没有勾选任何游戏，请至少开启一个。"}]
        called = []
        token = self.win.controller._preflight_token
        with unittest.mock.patch.object(
                QMessageBox, "critical",
                staticmethod(lambda *a, **k: called.append(a))):
            # 手动触发:照常弹框
            self.win._scheduled_preflight = False
            self.win._on_preflight_done(token, [], issues)
            self.assertEqual(len(called), 1, "手动触发应弹错误框")
            # 定时触发:写日志跳过,不弹框
            self.win._scheduled_preflight = True
            self.win._on_preflight_done(token, [], issues)
        self.assertEqual(len(called), 1, "定时触发不应再弹模态框")
        self.assertFalse(self.win._scheduled_preflight)
        self.assertEqual(self.win.controller.run_state.get("state"), "idle")
        tail = [t for t, _ in self.win.log_store.lines[-3:]]
        self.assertTrue(any("无法开始" in t and "已跳过" in t for t in tail),
                        "应写日志说明本次定时执行已跳过:%s" % tail)

    def test_notification_uses_origin_of_each_run(self):
        from ui_qt import run_controller as rc_mod

        ctrl = self.win.controller
        active = [dict(name="原神")]
        with (patch.object(ctrl, "save_run_log"),
              patch.object(ctrl, "run_state", dict(ctrl.run_state)),
              patch.object(ctrl, "_run_started_at", None),
              patch.object(ctrl, "_run_thread", None),
              patch.object(rc_mod.threading, "Thread"),
              patch.object(rc_mod.power_ctrl, "hold_awake"),
              patch.object(rc_mod.power_ctrl, "hold_display"),
              patch.object(rc_mod.power_ctrl, "release_awake"),
              patch.object(rc_mod.power_ctrl, "release_display"),
              patch.object(rc_mod.power_ctrl, "input_idle_seconds", return_value=0),
              patch.object(rc_mod.power_ctrl, "video_idle_timeout_sec", return_value=300),
              patch.object(rc_mod.notify_core, "notify_run_finished") as notify):
            for scheduled in (True, False):
                self.win._scheduled_preflight = scheduled
                self.win._on_preflight_done(ctrl._preflight_token, active, [])
                self.assertFalse(self.win._scheduled_preflight)
                ctrl._finish_run()
                self.assertIs(notify.call_args.kwargs["scheduled"], scheduled)

    # ---- 定时任务:主窗口调度状态 ----
    def test_schedule_resync_disabled(self):
        self.win.settings["schedule_enabled"] = False
        self.win.schedule_resync()
        self.assertIsNone(self.win._sched_next)

    def test_schedule_resync_enabled(self):
        self.win.settings["schedule_enabled"] = True
        self.win.settings["schedule_time"] = "23:59"
        self.win.schedule_resync()
        self.assertIsNotNone(self.win._sched_next)
        self.assertEqual(self.win._sched_next.strftime("%H:%M"), "23:59")
        self.win.settings["schedule_enabled"] = False
        self.win.schedule_resync()
        self.assertIsNone(self.win._sched_next)

    def test_sched_tick_advances_after_firing(self):
        # _sched_next 已过 → 触发一次并把下次推到未来(确认框期间不重复触发)
        self.win.settings["schedule_enabled"] = True
        self.win.settings["schedule_time"] = "00:00"
        self.win._sched_next = datetime.datetime.now() - datetime.timedelta(seconds=5)
        fired = []
        self.win._fire_scheduled = lambda cfg: fired.append(cfg)
        try:
            self.win._sched_tick()
        finally:
            del self.win._fire_scheduled
        self.assertEqual(len(fired), 1)
        self.assertIsNotNone(self.win._sched_next)
        self.assertGreater(self.win._sched_next, datetime.datetime.now())
        self.win.settings["schedule_enabled"] = False
        self.win.schedule_resync()

    # ---- 定时任务:到点流程(跳过/确认/忙碌) ----
    def _capture_logs(self):
        logs = []
        self.win.append_log = lambda text, level=None: logs.append((text, level))
        return logs

    def test_fire_scheduled_skips_when_running(self):
        logs = self._capture_logs()
        state = self.win.controller.run_state["state"]
        self.win.controller.run_state["state"] = "running"
        try:
            self.win._fire_scheduled({"time_text": "04:00", "countdown_sec": 30})
        finally:
            self.win.controller.run_state["state"] = state
            del self.win.append_log
        self.assertTrue(any("[定时]" in t and "跳过" in t for t, _ in logs))

    def _with_fake_plugins(self):
        """注入一个启用的假插件,避免依赖本机 plugins 的实际勾选状态。"""
        orig = self.win.plugins
        self.win.plugins = [{"name": "测试游戏", "enabled": True}]

        def restore():
            self.win.plugins = orig
        return restore

    def test_set_all_plugins_enabled(self):
        """主页「全选/全部取消」:批量翻转启用状态,运行中被拦截。"""
        orig = self.win.plugins
        # 假插件无 _file,save_plugin 打印失败但不抛错,不会写真实文件
        self.win.plugins = [
            {"name": "A", "enabled": True},
            {"name": "B", "enabled": False},
        ]
        try:
            self.win.set_all_plugins_enabled(False)
            self.assertFalse(any(p.get("enabled", True) for p in self.win.plugins))
            self.win.set_all_plugins_enabled(True)
            self.assertTrue(all(p.get("enabled", True) for p in self.win.plugins))
            # 空列表也不抛错
            self.win.plugins = []
            self.win.set_all_plugins_enabled(True)
        finally:
            self.win.plugins = orig

    def test_toggle_all_button_label(self):
        """按钮文案随勾选状态翻转:全有勾→「全部取消」,否则→「全选」。"""
        orig = self.win.plugins
        btn = self.win.home_page._toggle_all_btn
        self.win.plugins = [
            {"name": "A", "enabled": True},
            {"name": "B", "enabled": False},
        ]
        try:
            self.win.home_page.refresh_cards()
            self.assertEqual(btn.text(), "全选")
            self.win.set_all_plugins_enabled(True)
            self.win.home_page.refresh_cards()
            self.assertEqual(btn.text(), "全部取消")
        finally:
            self.win.plugins = orig
            self.win.home_page.refresh_cards()

    def test_fire_scheduled_uses_saved_games_and_preserves_manual_selection(self):
        import ui_qt.app as app_mod
        games = [dict(name="甲", _file="a.json", enabled=False),
                 dict(name="乙", _file="b.json", enabled=True),
                 dict(name="丙", _file="c.json", enabled=False)]
        key = schedule_core.PLUGIN_FILES_KEY
        cfg = {"time_text": "04:00", "countdown_sec": 30}
        with (patch.object(self.win, "plugins", games),
              patch.dict(self.win.settings, {"run_resolution": "1920x1080"}),
              patch.object(app_mod.power_ctrl, "is_session_locked", return_value=False),
              patch.object(app_mod, "ScheduleCountdownDialog") as dialog,
              patch.object(self.win.controller, "start") as start,
              patch.object(self.win, "append_log") as log):
            self.win.settings.pop(key, None)  # 旧配置默认全跑，即使主页只留了补跑项
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            self.win._fire_scheduled(cfg)
            self.assertEqual(dialog.call_args.args[-1], ["甲", "乙", "丙"])
            self.assertTrue(self.win._scheduled_preflight)
            self.assertEqual(start.call_args.args[0], [dict(p, enabled=True) for p in games])

            self.win.settings[key] = ["missing.json", "c.json", "a.json"]
            self.win._fire_scheduled(cfg)
            self.assertEqual(dialog.call_args.args[-1], ["甲", "丙"])
            self.assertEqual(start.call_args.args[0], [dict(games[i], enabled=True) for i in (0, 2)])

            self.win.start_run()
            self.assertFalse(self.win._scheduled_preflight)
            start.assert_called_with([games[1]])
            self.assertEqual([p["enabled"] for p in games], [False, True, False])

            self.win.settings[key] = ["missing.json"]
            start.reset_mock()
            dialog.reset_mock()
            self.win._fire_scheduled(cfg)
            start.assert_not_called()
            dialog.assert_not_called()
            self.assertIn("本次已跳过", log.call_args.args[0])

    def test_fire_scheduled_reject_skips(self):
        import ui_qt.app as app_mod
        restore = self._with_fake_plugins()
        started = {}

        class StubDialog:
            def __init__(self, parent, time_text, countdown, names):
                pass

            def exec(self):
                return int(QDialog.DialogCode.Rejected)

        orig_dialog = app_mod.ScheduleCountdownDialog
        self.win.start_run = lambda scheduled=False: started.update(scheduled=scheduled)
        app_mod.ScheduleCountdownDialog = StubDialog
        try:
            self.win._fire_scheduled({"time_text": "04:00", "countdown_sec": 30})
        finally:
            app_mod.ScheduleCountdownDialog = orig_dialog
            del self.win.start_run
            restore()
        self.assertFalse(started)

    # ---- 定时任务:倒计时确认框 ----
    def test_schedule_dialog_accepts_on_timeout(self):
        from ui_qt.dialogs import ScheduleCountdownDialog
        dlg = ScheduleCountdownDialog(self.win, "04:00", 2, ["游戏A", "游戏B"])
        dlg._tick()   # 还剩 1 秒,只刷新文本
        self.assertNotEqual(dlg.result(), int(QDialog.DialogCode.Accepted))
        dlg._tick()   # 归零 → 自动接受
        self.assertEqual(dlg.result(), int(QDialog.DialogCode.Accepted))
        dlg.deleteLater()

    def test_schedule_dialog_reject_skips(self):
        from ui_qt.dialogs import ScheduleCountdownDialog
        dlg = ScheduleCountdownDialog(self.win, "04:00", 30, ["游戏A"])
        dlg.reject()
        self.assertEqual(dlg.result(), int(QDialog.DialogCode.Rejected))
        dlg.deleteLater()

    # ---- 定时任务:设置页先暂存，应用后才生效 ----
    def test_settings_schedule_controls_write_back(self):
        from PySide6.QtCore import QTime
        page = self.win.pages["settings"]
        orig = dict(self.win.settings)
        try:
            # 先把页面刷到已知状态:启用 + 开关勾上(不依赖本机 settings.json 初态)
            self.win.settings["schedule_enabled"] = True
            page.begin_session()
            self.assertTrue(page._sched_switch.isChecked())

            t = page._sched_time.time().addSecs(60)   # 相对当前值 +1 分钟,必触发 timeChanged
            page._sched_time.setTime(t)
            self.assertEqual(page._draft.get("schedule_time"), t.toString("HH:mm"))
            self.assertNotEqual(self.win.settings.get("schedule_time"), t.toString("HH:mm"))

            v = (page._sched_count.value() + 1
                 if page._sched_count.value() < schedule_core.COUNTDOWN_MAX
                 else page._sched_count.value() - 1)
            page._sched_count.setValue(v)
            self.assertEqual(page._draft.get("schedule_countdown_sec"), v)
        finally:
            self.win.settings.clear()
            self.win.settings.update(orig)
            self.win.schedule_resync()
            page.discard_changes()

    # ---- 单实例锁 ----
    def test_single_instance_guard(self):
        """第一个实例拿到锁,第二个实例拿到 None(调用方应退出);
        用独立 key 测试,不依赖本机是否有正式实例在运行。"""
        from ui_qt.app import _single_instance_server
        key = "Games.Py.SerialRunner.GameAssistant.test-lock"
        srv = _single_instance_server(key)
        try:
            self.assertIsNotNone(srv)
            again = _single_instance_server(key)
            self.assertIsNone(again)
        finally:
            if srv is not None:
                srv.close()

    # ---- 熄屏收尾文案(纯函数) ----
    def test_display_release_message(self):
        from ui_qt.run_controller import build_display_release_message as m
        line, level = m(idle=600, blanked=True)
        self.assertIn("已主动熄屏", line)
        self.assertIsNone(level)
        line, level = m(idle=42, blanked=False, timeout=300)
        self.assertIn("闲置 42 秒", line)
        self.assertIn("无操作约 5 分钟后自动熄屏", line)
        self.assertIsNone(level)
        line, level = m(idle=None, blanked=False, timeout=0)
        self.assertIn("熄屏条件未满足", line)
        self.assertIn("从不关闭显示器", line)
        self.assertEqual(level, "warn")
        line, level = m(idle=None, blanked=False, timeout=None)
        self.assertIn("按电源计划自动熄屏", line)

    # ---- 设置页:单实例开关 ----
    def test_settings_single_instance_toggle(self):
        page = self.win.pages["settings"]
        orig = bool(self.win.settings.get("single_instance", True))
        try:
            page.begin_session()   # 同步设置到控件
            self.assertIs(page._single_instance_switch.isChecked(), orig)
            # 程序化翻转开关 → 触发 toggled → 暂存草稿
            page._single_instance_switch.setChecked(not orig)
            self.assertIs(page._draft.get("single_instance"), not orig)
            self.assertIs(bool(self.win.settings.get("single_instance", True)), orig)
        finally:
            self.win.settings["single_instance"] = orig
            page.discard_changes()

    # ---- 「下次定时」三处显示同步 ----
    def test_home_badge_refreshed_on_go_home(self):
        """进主页时重刷徽标:_sched_next 变化后主页不会停留在旧时刻。"""
        orig_refresh = self.win.home_page.refresh_status
        calls = []
        try:
            self.win.home_page.refresh_status = lambda: calls.append(1)
            self.win.go("home")
            self.assertTrue(calls, "go('home') 未触发主页徽标重刷")
        finally:
            self.win.home_page.refresh_status = orig_refresh

    def test_schedule_resync_refreshes_home_badge(self):
        """设置变化重算 _sched_next 时同步主页徽标(不在主页也能刷)。"""
        orig = self.win._sched_next
        orig_enabled = self.win.settings.get("schedule_enabled")
        orig_refresh = self.win.home_page.refresh_status
        calls = []
        try:
            self.win.home_page.refresh_status = lambda: calls.append(1)
            self.win.settings["schedule_enabled"] = False
            self.win.schedule_resync()
            self.assertIsNone(self.win._sched_next)
            self.assertTrue(calls, "schedule_resync 未同步主页徽标")
        finally:
            self.win.home_page.refresh_status = orig_refresh
            self.win._sched_next = orig
            self.win.settings["schedule_enabled"] = orig_enabled
            self.win.schedule_resync()

    # ---- 单轮运行时长上限(设置页「运行时长」) ----
    def test_settings_runtime_cap_section(self):
        """上限控件存在、默认取日志估算值;重置按钮按平均值填入并写回。"""
        import run_stats
        self.win.go("settings")
        page = self.win.pages["settings"]
        spin = page._cap_spin
        self.assertEqual(spin.minimum(), 0)                     # 0 = 不限制
        self.assertEqual(spin.maximum(), run_stats.MAX_TIMEOUT_MIN)
        expected = run_stats.resolve_queue_timeout_min(
            self.win.settings, glue.LOG_DIR)
        self.assertEqual(spin.value(), expected)
        self.assertTrue(page._cap_hint.text().startswith(("按现有日志", "暂无")))
        # 改动只写草稿;重置按钮也只填草稿
        baseline = page._draft[run_stats.QUEUE_TIMEOUT_KEY]
        active_settings = dict(self.win.settings)
        try:
            changed = 0 if baseline else 1
            spin.setValue(changed)
            self.assertEqual(page._draft[run_stats.QUEUE_TIMEOUT_KEY], changed)
            self.assertTrue(page.has_pending_changes())
            page._btn_cap_reset.click()
            val = page._draft[run_stats.QUEUE_TIMEOUT_KEY]
            self.assertEqual(
                val, run_stats.suggest_timeout_min(glue.LOG_DIR)
                or run_stats.FALLBACK_TIMEOUT_MIN)
            self.assertEqual(page.has_pending_changes(), val != baseline)
            self.assertEqual(self.win.settings, active_settings)
        finally:
            page.discard_changes()


class TestEndfieldResolutionIntegration(unittest.TestCase):
    """开跑/收尾对终末地显示模式同步的编排(修复 2026-10-23 分辨率问题)。

    MaaEnd 宽高比检查要求游戏窗口 16:9;无边框/窗口被任务栏夹成
    2560x1380 导致自动运行整轮失败。队列含终末地时开跑前 sync 独占
    全屏、收尾 restore;队列不含终末地时注册表不动。
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _run_queue(self, plugins):
        """在打桩的电源/分辨率/进程环境下跑一轮最小队列,收集 sync/restore 调用。"""
        import threading
        from unittest.mock import patch as _p
        from ui_qt import run_controller as rc_mod
        from ui_qt.run_controller import RunController
        ctrl = RunController({"run_resolution": "2560x1440"})
        ctrl._timer.stop()
        calls = {"sync": [], "restore": [], "gsync": 0, "grestore": 0}

        class _FakeEF:
            @staticmethod
            def sync(w, h, game_running=False):
                calls["sync"].append((w, h, game_running))
                return (True, {"mode": 1}, "已把终末地暂改为 1920x1080 窗口模式")

            @staticmethod
            def restore_original(original):
                calls["restore"].append(original)
                return (True, "已还原终末地显示模式")

        class _FakeGR:
            @staticmethod
            def sync(w, h, game_running=False):
                calls["gsync"] += 1
                return (False, None, "")

            @staticmethod
            def restore_original(original, synced_wh=None):
                calls["grestore"] += 1
                return (False, "")

        plugin_stub = os.path.join(os.path.dirname(__file__), "_ef_stub.json")
        with open(plugin_stub, "w", encoding="utf-8") as f:
            json.dump({"launcher": plugin_stub, "name": "x"}, f)
        try:
            with _p.object(rc_mod.display_ctrl, "current_resolution",
                           return_value=(2560, 1440)), \
                 _p.object(rc_mod.display_ctrl, "apply_for_run",
                           return_value=(True, "已切换")), \
                 _p.object(rc_mod.display_ctrl, "restore_if_needed",
                           return_value=(True, "已恢复")), \
                 _p.object(rc_mod.game_resolution, "sync", _FakeGR.sync), \
                 _p.object(rc_mod.game_resolution, "restore_original", _FakeGR.restore_original), \
                 _p.object(rc_mod.endfield_resolution, "sync", _FakeEF.sync), \
                 _p.object(rc_mod.endfield_resolution, "restore_original", _FakeEF.restore_original), \
                 _p.object(rc_mod.runner_core, "snapshot_running_processes",
                           return_value=set()), \
                 _p.object(rc_mod, "refresh_pattern_fields", lambda _a: None), \
                 _p.object(rc_mod.run_stats, "resolve_queue_timeout_min",
                           return_value=0), \
                 _p.object(rc_mod.run_stats, "resolve_task_budgets",
                           return_value={}), \
                 _p.object(rc_mod.runner_core.Runner, "run_all",
                           lambda self, plugins: None):
                ctrl.begin_run(plugins)
                ctrl._run_thread.join(30)
        finally:
            os.remove(plugin_stub)
        return calls

    def test_endfield_in_queue_syncs_and_restores(self):
        plugins = [{"name": "明日方舟：终末地 · MaaEnd", "enabled": True,
                    "preset_game_id": "endfield", "launcher": "x.exe"}]
        calls = self._run_queue(plugins)
        self.assertEqual(len(calls["sync"]), 1, "队列含终末地时应 sync 显示模式")
        w, h, _running = calls["sync"][0]
        self.assertEqual((w, h), (1920, 1080))
        self.assertEqual(len(calls["restore"]), 1, "收尾时应还原显示模式")
        self.assertEqual(calls["restore"][0], {"mode": 1})

    def test_queue_without_endfield_leaves_registry_alone(self):
        plugins = [{"name": "原神 · BetterGI", "enabled": True,
                    "preset_game_id": "genshin", "launcher": "x.exe"}]
        calls = self._run_queue(plugins)
        self.assertEqual(calls["sync"], [], "队列不含终末地不应动注册表")
        self.assertEqual(calls["restore"], [])

    def test_restore_failure_still_restores_others_and_finishes(self):
        """一项恢复抛异常也不能跳过其他恢复或让退出永远等待。"""
        from ui_qt import run_controller as rc_mod
        from ui_qt.run_controller import RunController

        ctrl = RunController({"run_resolution": "2560x1440"})
        ctrl._timer.stop()
        calls = []
        finished = []
        ctrl.finished.connect(lambda: finished.append(True))

        def bad_desktop_restore():
            calls.append("desktop")
            raise OSError("display busy")

        def bad_game_restore(*_args, **_kwargs):
            calls.append("game")
            raise OSError("registry busy")

        def endfield_restore(_orig):
            calls.append("endfield")
            return True, "已恢复终末地"

        with (patch.object(rc_mod.display_ctrl, "apply_for_run",
                           return_value=(True, "已切换")),
              patch.object(rc_mod.display_ctrl, "restore_if_needed",
                           side_effect=bad_desktop_restore),
              patch.object(rc_mod.game_resolution, "sync",
                           return_value=(True, (1920, 1080), "已同步")),
              patch.object(rc_mod.game_resolution, "restore_original",
                           side_effect=bad_game_restore),
              patch.object(rc_mod.endfield_resolution, "sync",
                           return_value=(True, {"mode": 1}, "已同步")),
              patch.object(rc_mod.endfield_resolution, "restore_original",
                           side_effect=endfield_restore),
              patch.object(rc_mod.runner_core, "snapshot_running_processes",
                           return_value=set()),
              patch.object(rc_mod.runner_core, "Runner") as runner_type,
              patch.object(rc_mod, "refresh_pattern_fields"),
              patch.object(rc_mod.run_stats, "resolve_queue_timeout_min", return_value=0),
              patch.object(rc_mod.run_stats, "resolve_task_budgets", return_value={}),
              patch.object(rc_mod.power_ctrl, "hold_awake"),
              patch.object(rc_mod.power_ctrl, "hold_display"),
              patch.object(rc_mod.power_ctrl, "release_awake"),
              patch.object(rc_mod.power_ctrl, "release_display"),
              patch.object(rc_mod.power_ctrl, "input_idle_seconds", return_value=0),
              patch.object(rc_mod.power_ctrl, "video_idle_timeout_sec", return_value=300),
              patch.object(rc_mod.notify_core, "notify_run_finished")):
            ctrl.begin_run([{"name": "终末地", "preset_game_id": "endfield"}])
            ctrl._run_thread.join(5)
            self.assertFalse(ctrl._run_thread.is_alive())
            self.assertEqual(calls, ["desktop", "game", "endfield"])
            self.assertTrue(any(item[0] == "__DONE__" for item in list(ctrl.log_queue.queue)))
            self.assertNotEqual(
                os.path.normcase(os.path.abspath(rc_mod.LOG_DIR)),
                os.path.normcase(os.path.join(glue.BASE_DIR, "logs")),
                "控制器收尾测试不得把伪运行写入用户的真实日志目录")
            ctrl._drain()
            self.assertTrue(finished)
            self.assertFalse(ctrl.run_in_progress)
            runner_type.return_value.run_all.assert_called_once()
            saved_logs = [name for name in os.listdir(rc_mod.LOG_DIR)
                          if name.endswith(".md")]
            self.assertTrue(saved_logs, "测试仍应覆盖真实日志保存流程")
            with open(os.path.join(rc_mod.LOG_DIR, saved_logs[0]),
                      encoding="utf-8") as fh:
                saved_text = fh.read()
            self.assertIn("display busy", saved_text)
            self.assertIn("registry busy", saved_text)


class TestWheelGuard(unittest.TestCase):
    """滚轮防误改:未获焦点的数字/下拉/时间控件不响应滚轮。"""

    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        self.app = QApplication.instance() or QApplication([])
        widgets.install_wheel_guard(self.app)

    @staticmethod
    def _wheel(delta=120):
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        return QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(),
                           QPoint(0, delta), Qt.MouseButton.NoButton,
                           Qt.KeyboardModifier.NoModifier,
                           Qt.ScrollPhase.ScrollUpdate, False)

    def test_native_qwindow_events_do_not_raise(self):
        # QApplication 全局过滤器也会收到 QWindow，后者没有 parentWidget。
        guard = widgets.install_wheel_guard(self.app)
        window = QWindow()
        self.assertFalse(guard.eventFilter(window, self._wheel()))
        self.assertFalse(guard.eventFilter(
            window, QEvent(QEvent.Type.MouseButtonPress)))

    def test_unfocused_spinbox_ignores_wheel(self):
        spin = QSpinBox()
        spin.setRange(0, 99)
        spin.setValue(5)
        QApplication.sendEvent(spin, self._wheel())
        self.assertEqual(spin.value(), 5, "无焦点滚轮不应改值")

    def test_spinbox_inner_edit_ignores_hover_wheel(self):
        spin = QSpinBox()
        spin.setRange(0, 99)
        spin.setValue(5)
        QApplication.sendEvent(spin.lineEdit(), self._wheel())
        self.assertEqual(spin.value(), 5, "滚轮落在数字输入框内部也不能误改")

    def test_focus_alone_does_not_arm_spinbox(self):
        spin = QSpinBox()
        spin.setRange(0, 99)
        spin.setValue(5)
        spin.show()   # 离屏模式下未显示的控件拿不到焦点
        spin.setFocus()
        self.app.processEvents()   # 让焦点事件真正送达
        QApplication.sendEvent(spin, self._wheel())
        self.assertEqual(spin.value(), 5, "只有焦点而没点击时滚轮不应改值")
        QApplication.sendEvent(spin, self._press())
        QApplication.sendEvent(spin, self._wheel())
        self.assertEqual(spin.value(), 6, "点击后滚轮应正常步进")

    def test_unfocused_timeedit_ignores_wheel(self):
        t = QTime(5, 0)
        edit = QTimeEdit(t)
        QApplication.sendEvent(edit, self._wheel())
        self.assertEqual(edit.time(), t)

    def test_unfocused_combobox_ignores_wheel(self):
        combo = QComboBox()
        combo.addItems(["a", "b", "c"])
        QApplication.sendEvent(combo, self._wheel())
        self.assertEqual(combo.currentIndex(), 0)

    def test_unfocused_slider_ignores_wheel(self):
        from PySide6.QtWidgets import QSlider
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(0, 99)
        s.setValue(5)
        QApplication.sendEvent(s, self._wheel())
        self.assertEqual(s.value(), 5, "无焦点滑杆不应被滚轮改值")

    def test_focus_alone_does_not_arm_slider(self):
        from PySide6.QtWidgets import QSlider
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(0, 99)
        s.setValue(5)
        s.show()   # 离屏模式下未显示的控件拿不到焦点
        s.setFocus()
        self.app.processEvents()
        QApplication.sendEvent(s, self._wheel())
        self.assertEqual(s.value(), 5)
        QApplication.sendEvent(s, self._press())
        QApplication.sendEvent(s, self._wheel())
        # QAbstractSlider 滚轮一次走 3×singleStep(跟随系统 wheelScrollLines)
        self.assertEqual(s.value(), 8, "点选后的滑杆滚轮应正常调值")

    @staticmethod
    def _press():
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QMouseEvent
        return QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(1, 1),
                           QPointF(1, 1), Qt.MouseButton.LeftButton,
                           Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)

    def _armed_spin(self):
        """返回(宿主窗口, 已点选的数字框, 同窗口的空白点击区)。"""
        from PySide6.QtWidgets import QWidget
        host = QWidget()
        spin = QSpinBox()
        spin.setRange(0, 99)
        spin.setValue(5)
        blank = QWidget()
        from PySide6.QtWidgets import QVBoxLayout
        lay = QVBoxLayout(host)
        lay.addWidget(spin)
        lay.addWidget(blank)
        host.show()
        spin.setFocus()
        self.app.processEvents()
        from PySide6.QtTest import QTest
        QTest.mouseMove(spin, spin.rect().center())
        self.app.processEvents()
        QApplication.sendEvent(spin, self._press())
        self.assertIs(self.app._wheel_focus_guard._armed, spin,
                      "测试前置:数字框应已点选")
        return host, spin, blank

    def test_click_elsewhere_disarms_focused_spinbox(self):
        """点选数字框后再点页面空白:滚轮不再改值(点选态随点击解除)。"""
        host, spin, blank = self._armed_spin()
        try:
            QApplication.sendEvent(blank, self._press())
            self.assertFalse(spin.hasFocus(), "点击别处后应解除点选")
            QApplication.sendEvent(spin, self._wheel())
            self.assertEqual(spin.value(), 5, "解除点选后滚轮不应改值")
        finally:
            host.close()

    def test_wheel_elsewhere_disarms_focused_spinbox(self):
        """点选数字框后把滚轮滚到别处:滚轮不再改值(点选态随滚动解除)。"""
        host, spin, blank = self._armed_spin()
        try:
            QApplication.sendEvent(blank, self._wheel())
            self.assertFalse(spin.hasFocus(), "滚轮滚到别处后应解除点选")
            QApplication.sendEvent(spin, self._wheel())
            self.assertEqual(spin.value(), 5, "解除点选后滚轮不应改值")
        finally:
            host.close()

    def test_click_inside_keeps_spinbox_armed(self):
        """点击/滚轮落在点选控件自己身上:维持点选,滚轮照常步进。"""
        host, spin, _ = self._armed_spin()
        try:
            QApplication.sendEvent(spin, self._press())
            QApplication.sendEvent(spin, self._wheel())
            self.assertEqual(spin.value(), 6, "点选状态下滚轮应正常步进")
        finally:
            host.close()

    def test_mouse_leave_disarms_clicked_spinbox(self):
        spin = QSpinBox()
        spin.setRange(0, 99)
        spin.setValue(5)
        spin.show()
        self.app._wheel_focus_guard._armed = spin
        try:
            QApplication.sendEvent(spin, QEvent(QEvent.Type.Leave))
            QApplication.sendEvent(spin, self._wheel())
            self.assertEqual(spin.value(), 5, "鼠标离开后再次悬停不应改值")
        finally:
            spin.close()

    def test_popup_wheel_not_blocked(self):
        """下拉弹层展开时在弹层列表里滚动:过滤器不拦截(弹层滚动是选择操作)。

        弹层展开后焦点落在弹层列表(独立弹窗)上,列表不是值控件,滚轮应原样
        送达且焦点不被过滤器动过。
        """
        combo = QComboBox()
        combo.addItems(["a", "b", "c"])
        combo.resize(120, 24)
        combo.show()
        combo.setFocus()
        self.app.processEvents()
        combo.showPopup()
        self.app.processEvents()
        view = combo.view()
        try:
            self.assertTrue(view.hasFocus(), "弹层展开后焦点应在弹层列表上")
            QApplication.sendEvent(view, self._wheel())
            self.assertTrue(view.hasFocus(), "弹层内滚动后焦点应保持不变")
        finally:
            combo.hidePopup()
            combo.close()

    def test_real_click_arms_spinbox(self):
        """真实点击路径(经窗口系统派发,焦点策略生效)点选后滚轮步进。"""
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QWidget, QVBoxLayout
        host = QWidget()
        spin = QSpinBox()
        spin.setRange(0, 99)
        spin.setValue(5)
        lay = QVBoxLayout(host)
        lay.addWidget(spin)
        host.show()
        self.app.processEvents()
        try:
            QTest.mouseMove(spin, spin.rect().center())
            self.app.processEvents()
            QTest.mouseClick(spin, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            self.assertIs(self.app._wheel_focus_guard._armed, spin,
                          "点击后应允许该数字框用滚轮调整")
            QApplication.sendEvent(spin, self._wheel())
            self.assertEqual(spin.value(), 6, "真实点击点选后滚轮应正常步进")
        finally:
            host.close()


class TestWheelGuardPages(unittest.TestCase):
    """滚轮防误改集成验证:真实设置页/玻璃调参面板控件 + 页面照常滚屏。"""

    @classmethod
    def setUpClass(cls):
        cls._settings_tmp = tempfile.TemporaryDirectory()
        path = os.path.join(cls._settings_tmp.name, "settings.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(glue.load_settings(), fh)
        cls._settings_patch = patch.object(glue, "SETTINGS_FILE", path)
        cls._settings_patch.start()
        cls.app = QApplication.instance() or QApplication([])
        widgets.install_wheel_guard(cls.app)
        from ui_qt.app import MainWindow
        cls.win = MainWindow()
        # 深拷贝快照:集成测试会触发真实控件信号,写盘全部拦下,收尾整体还原
        cls._orig_settings = json.loads(json.dumps(cls.win.settings))
        cls._orig_save = cls.win.save_settings_soon
        cls.win.save_settings_soon = lambda: None
        cls.win.show()
        cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win.pages["settings"].discard_changes()
        cls.win.save_settings_soon = cls._orig_save
        cls.win.close()
        cls.win.settings.clear()
        cls.win.settings.update(cls._orig_settings)
        cls._settings_patch.stop()
        cls._settings_tmp.cleanup()

    @staticmethod
    def _wheel(delta=120):
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        return QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(),
                           QPoint(0, delta), Qt.MouseButton.NoButton,
                           Qt.KeyboardModifier.NoModifier,
                           Qt.ScrollPhase.ScrollUpdate, False)

    def _settings_page(self):
        self.win.go("settings")
        self.app.processEvents()
        return self.win.pages["settings"]

    def test_settings_values_untouched_and_page_scrolls(self):
        """扫过设置页全部值控件滚轮不改值,且滚轮转发后页面真的滚起来。"""
        page = self._settings_page()
        self.win.resize(940, 660)   # 压到最小尺寸,让设置页有滚动余量
        self.app.processEvents()
        bar = page._scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0, "前置:该窗口尺寸下设置页应有滚动余量")
        bar.setValue(0)
        checks = (
            (page._close_combo, "currentIndex"),
            (page._font_combo, "currentIndex"),
            (page._res_combo, "currentIndex"),
            (page._sched_count, "value"),
            (page._notify_port, "value"),
        )
        before = [getattr(w, attr)() for w, attr in checks]
        before_time = page._sched_time.time()
        for w, _ in checks:
            QApplication.sendEvent(w, self._wheel(120))
            QApplication.sendEvent(w, self._wheel(-120))
        for (w, attr), v0 in zip(checks, before):
            self.assertEqual(getattr(w, attr)(), v0,
                             "%s 未点选时滚轮不应改值" % w.__class__.__name__)
        self.assertEqual(page._sched_time.time(), before_time,
                         "QTimeEdit 未点选时滚轮不应改时间")
        # 无焦点滚轮被转发给父级:滚动条应向下移动
        QApplication.sendEvent(page._notify_port, self._wheel(-120))
        self.assertGreater(bar.value(), 0, "无焦点滚轮应转发成页面滚动")

    def test_armed_spinbox_steps_then_click_elsewhere_disarms(self):
        """设置页数字框:点选后滚轮步进,点了页面空白后滚轮不再改值。"""
        page = self._settings_page()
        spin = page._sched_count
        spin.setFocus()
        self.app.processEvents()
        QApplication.sendEvent(spin, TestWheelGuard._press())
        v0 = spin.value()
        QApplication.sendEvent(spin, self._wheel(120))
        self.assertEqual(spin.value(), v0 + 1, "点选后滚轮应正常步进")
        # 点击页面空白(页头说明文字)→ 解除点选
        QApplication.sendEvent(page._desc, TestWheelGuard._press())
        self.app.processEvents()
        self.assertFalse(spin.hasFocus(), "点击别处后应解除点选")
        QApplication.sendEvent(spin, self._wheel(120))
        self.assertEqual(spin.value(), v0 + 1, "点了别处后滚轮不应再改值")

    def test_glass_panel_sliders_untouched_by_unfocused_wheel(self):
        """玻璃调参面板滑杆:未点选时滚轮不改值,玻璃参数不被写入。"""
        from ui_qt.glass_tune import GlassTunePanel
        panel = GlassTunePanel(self.win)
        panel.show()
        self.app.processEvents()
        try:
            glass0 = dict(self.win.settings.get("glass", {}))
            for key, (slider, _lbl, _fmt) in panel._sliders.items():
                v0 = slider.value()
                QApplication.sendEvent(slider, self._wheel(120))
                QApplication.sendEvent(slider, self._wheel(-120))
                self.assertEqual(slider.value(), v0,
                                 "玻璃面板滑杆「%s」未点选时滚轮不应改值" % key)
            self.assertEqual(dict(self.win.settings.get("glass", {})), glass0,
                             "未点选时玻璃参数不应被写入 settings")
        finally:
            panel.hide()
            panel.deleteLater()


class TestSettingsTaskCaps(unittest.TestCase):
    """设置页「单轮运行时长上限」的展开区:按任务数动态生成各行时长设置。"""

    @classmethod
    def setUpClass(cls):
        cls._settings_tmp = tempfile.TemporaryDirectory()
        path = os.path.join(cls._settings_tmp.name, "settings.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(glue.load_settings(), fh)
        cls._settings_patch = patch.object(glue, "SETTINGS_FILE", path)
        cls._settings_patch.start()
        cls.app = QApplication.instance() or QApplication([])
        from ui_qt.app import MainWindow
        cls.win = MainWindow()
        cls._orig_settings = dict(cls.win.settings)

    @classmethod
    def tearDownClass(cls):
        cls.win.pages["settings"].discard_changes()
        cls.win.settings.clear()
        cls.win.settings.update(cls._orig_settings)
        cls.win.close()
        cls._settings_patch.stop()
        cls._settings_tmp.cleanup()

    def setUp(self):
        self.page = self.win.pages["settings"]
        self.page.begin_session()

    def tearDown(self):
        self.page.discard_changes()

    def _row_of(self, plugin):
        return next(s for p, s in self.page._task_cap_rows if p is plugin)

    def _mode_of(self, plugin):
        return self.page._task_cap_modes[id(plugin)]

    def test_auto_budget_shows_estimate_and_draft_manual_value(self):
        """自动档显示实际统计预算；手动草稿应标为应用后且不改插件。"""
        fake = {"name": "测试自动预算", "id": "fake_auto"}
        self.win.plugins.append(fake)
        try:
            with patch("ui_qt.settings_page.run_stats.resolve_task_budgets",
                       return_value={fake["name"]: {"min": 33, "avg": 22.0,
                                                    "n": 6}}) as resolve:
                self.page._rebuild_task_cap_rows()
                row = self._row_of(fake)
                mode = self._mode_of(fake)
                label = self.page._task_cap_effective_labels[id(fake)]
                self.assertEqual(label.text(), "当前自动预算：33 分钟")
                self.assertIn("历史 6 天首次运行成功，平均约 22.0 分钟",
                              label.toolTip())
                self.assertIn("按原始平均耗时 × 1.5 向上取整", label.toolTip())
                self.assertEqual(resolve.call_count, 1)
                self.assertIn(fake["name"], resolve.call_args.kwargs["names"])
                self.assertEqual(mode.currentData(), "auto")
                self.assertFalse(row.isEnabled())
                mode.setCurrentIndex(mode.findData("manual"))
                row.setValue(25)
                self.assertEqual(label.text(), "应用后手动上限：25 分钟")
                self.assertNotIn("自动", label.toolTip())
                self.assertNotIn("max_run_min", fake)
                self.assertTrue(self.page.has_pending_changes())
                mode.setCurrentIndex(mode.findData("auto"))
                self.assertEqual(label.text(), "当前自动预算：33 分钟")
                self.assertFalse(self.page.has_pending_changes())
        finally:
            self.win.plugins.remove(fake)
            self.page._rebuild_task_cap_rows()

    def test_manual_budget_and_missing_stats_use_correct_labels(self):
        """手动配置不被自动预算覆盖；无历史记录明确显示 120 分钟兜底。"""
        manual = {"name": "测试手动预算", "id": "fake_manual",
                  "max_run_min": 45}
        fallback = {"name": "测试无统计预算", "id": "fake_fallback"}
        self.win.plugins.extend((manual, fallback))
        try:
            with patch("ui_qt.settings_page.run_stats.resolve_task_budgets",
                       return_value={manual["name"]: {"min": 33, "avg": 9.0,
                                                       "n": 6}}):
                self.page._rebuild_task_cap_rows()
                manual_label = self.page._task_cap_effective_labels[id(manual)]
                fallback_label = self.page._task_cap_effective_labels[id(fallback)]
                self.assertEqual(manual_label.text(), "当前手动上限：45 分钟")
                self.assertEqual(self._mode_of(manual).currentData(), "manual")
                self.assertNotIn("自动", manual_label.toolTip())
                self.assertEqual(fallback_label.text(),
                                 "当前自动预算：默认兜底 120 分钟")
                self.assertEqual(self._mode_of(fallback).currentData(), "auto")
                self.assertEqual(manual["max_run_min"], 45)
                self.assertNotIn("max_run_min", fallback)
        finally:
            self.win.plugins.remove(manual)
            self.win.plugins.remove(fallback)
            self.page._rebuild_task_cap_rows()

    def test_rows_follow_plugin_count(self):
        """配几个任务就显示几行:任务增删后重建,行数跟着变。"""
        fake = {"name": "测试任务甲", "id": "fake_a", "enabled": False}
        before = len(self.page._task_cap_rows)
        self.assertEqual(before, len(self.win.plugins))
        self.win.plugins.append(fake)
        try:
            self.page._rebuild_task_cap_rows()
            self.assertEqual(len(self.page._task_cap_rows), before + 1)
        finally:
            self.win.plugins.remove(fake)
            self.page._rebuild_task_cap_rows()
        self.assertEqual(len(self.page._task_cap_rows), before)

    def test_value_writes_and_clears(self):
        """默认自动；自定义只更新草稿，切回自动后草稿恢复干净。"""
        fake = {"name": "测试任务乙", "id": "fake_b"}
        self.win.plugins.append(fake)
        try:
            self.page._rebuild_task_cap_rows()
            row = self._row_of(fake)
            mode = self._mode_of(fake)
            self.assertEqual(mode.currentData(), "auto")
            mode.setCurrentIndex(mode.findData("manual"))
            row.setValue(45)
            self.assertNotIn("max_run_min", fake)
            self.assertEqual(self.page._task_cap_draft[id(fake)], ("manual", 45))
            mode.setCurrentIndex(mode.findData("auto"))
            self.assertNotIn("max_run_min", fake)
            self.assertFalse(self.page.has_pending_changes())
        finally:
            self.win.plugins.remove(fake)
            self.page._rebuild_task_cap_rows()

    def test_limit_follows_total_cap(self):
        """单任务上限不能超过单轮总时长:总时长改小,行上限与当前值被夹住。"""
        fake = {"name": "测试任务丙", "id": "fake_c", "max_run_min": 100}
        self.win.plugins.append(fake)
        spin = self.page._cap_spin
        spin.blockSignals(True)
        old_cap = spin.value()
        try:
            spin.setValue(60)
            self.page._rebuild_task_cap_rows()
            row = self._row_of(fake)
            self.assertEqual(self._mode_of(fake).currentData(), "manual")
            self.assertEqual(row.maximum(), 60)
            self.assertEqual(row.value(), 60)          # 100 被夹到 60
            spin.setValue(300)
            self.page._apply_task_cap_limits()
            self.assertEqual(row.maximum(), 300)
        finally:
            spin.setValue(old_cap)
            spin.blockSignals(False)
            self.win.plugins.remove(fake)
            self.page._rebuild_task_cap_rows()

    def test_toggle_and_refresh_rebuild(self):
        """展开/收起切换可见性;refresh() 也会按最新任务列表重建。"""
        self.assertFalse(self.page._task_cap_frame.isVisibleTo(self.page._task_cap_frame.parent()))
        self.page._task_cap_check.setChecked(True)
        self.assertTrue(self.page._task_cap_frame.isVisibleTo(self.page._task_cap_frame.parent()))
        self.page._task_cap_check.setChecked(False)
        self.page.refresh()
        self.assertEqual(len(self.page._task_cap_rows), len(self.win.plugins))

    def test_toggle_and_refresh_rebuild(self):
        """展开/收起切换可见性;refresh() 也会按最新任务列表重建。"""
        self.assertFalse(self.page._task_cap_frame.isVisibleTo(self.page._task_cap_frame.parent()))
        self.page._task_cap_check.setChecked(True)
        self.assertTrue(self.page._task_cap_frame.isVisibleTo(self.page._task_cap_frame.parent()))
        self.page._task_cap_check.setChecked(False)
        self.page.refresh()
        self.assertEqual(len(self.page._task_cap_rows), len(self.win.plugins))

    def test_spin_width_fits_widest_content(self):
        """大字体(如用户 12pt)下调节框宽度按「888 分钟」自适应,
        不再出现「25」丢失「分钟」后缀的截断(2026-10-18 截图实测)。"""
        fake = {"name": "测试任务丁", "id": "fake_d", "max_run_min": 25}
        self.win.plugins.append(fake)
        try:
            self.page._rebuild_task_cap_rows()
            row = self._row_of(fake)
            fm = row.fontMetrics()
            self.assertGreaterEqual(
                row.minimumWidth(),
                fm.horizontalAdvance("888 分钟") + 30)
            # 收尾:移除假插件并恢复行列表
        finally:
            self.win.plugins.remove(fake)
            self.page._rebuild_task_cap_rows()

    def test_repeated_rebuild_leaves_no_ghost_rows(self):
        """反复重建(进出设置页/反复展开)不得残留旧行控件叠影:
        旧行若不销毁,会在原位置继续绘制,与新行重合(2026-10-18 实测)。"""
        for _ in range(4):
            self.page._rebuild_task_cap_rows()
        # 处理挂起的 deleteLater
        from PySide6.QtCore import QEvent
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        spins = self.page._task_cap_frame.findChildren(QSpinBox)
        self.assertEqual(len(spins), len(self.win.plugins))


class TestSettingsApplyFlow(unittest.TestCase):
    """用临时配置文件验证草稿、应用、离开确认和插件写盘。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings_path = os.path.join(self.tmp.name, "settings.json")
        initial = dict(glue.load_settings())
        initial.update(first_run_done=True, close_to_tray=False,
                       single_instance=True,
                        schedule_enabled=False,
                        notify_enabled=False, notify_username="",
                        notify_auth_code="")
        # 每项测试都从空收件人草稿开始，不依赖用户真实 settings.json。
        initial.pop("notify_receivers", None)
        initial.pop("notify_receiver", None)
        initial.pop("notify_scheduled", None)
        initial.pop("notify_manual", None)
        initial.pop(schedule_core.PLUGIN_FILES_KEY, None)
        with open(self.settings_path, "w", encoding="utf-8") as fh:
            json.dump(initial, fh)
        self.settings_patch = patch.object(glue, "SETTINGS_FILE", self.settings_path)
        self.plugins_patch = patch.object(glue, "PLUGIN_DIR", self.tmp.name)
        self.logs_patch = patch.object(glue, "LOG_DIR", self.tmp.name)
        for p in (self.settings_patch, self.plugins_patch, self.logs_patch):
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

    def _disk_settings(self):
        with open(self.settings_path, encoding="utf-8") as fh:
            return json.load(fh)

    def test_login_startup_apply_and_discard(self):
        with patch("login_startup.enabled", return_value=False) as read, patch("login_startup.apply") as save:
            self.page.begin_session()
            switch = self.page._login_switch
            switch.setChecked(True)
            self.assertTrue(self.page.has_pending_changes())
            self.page.discard_changes()
            self.assertFalse(switch.isChecked())
            save.assert_not_called()
            switch.setChecked(True)
            read.return_value = True
            self.assertTrue(self.page.apply_changes())
            save.assert_called_once_with(True)
            self.assertFalse(self.page.has_pending_changes())
            switch.setChecked(False)
            read.return_value = False
            self.assertTrue(self.page.apply_changes())
            save.assert_called_with(False)

    def test_login_startup_write_failure_rolls_back(self):
        with patch("login_startup.enabled", return_value=False), patch("login_startup.apply") as save, \
                patch.object(glue, "_atomic_write_json_batch", side_effect=OSError("disk")), \
                patch("ui_qt.settings_page.QMessageBox.critical"):
            self.page.begin_session()
            self.page._login_switch.setChecked(True)
            self.assertFalse(self.page.apply_changes())
            self.assertEqual([c.args for c in save.call_args_list], [(True,), (False,)])
            self.assertTrue(self.page.has_pending_changes())

    def test_edit_is_inert_until_apply_then_discard_reverts(self):
        original = self.win.settings.get("single_instance", True)
        self.page._single_instance_switch.setChecked(not original)
        self.assertTrue(self.page.has_pending_changes())
        self.assertEqual(self.win.settings.get("single_instance", True), original)
        self.assertEqual(self._disk_settings().get("single_instance", True), original)
        self.assertTrue(self.page.apply_changes())
        self.assertEqual(self.win.settings["single_instance"], not original)
        self.assertEqual(self._disk_settings()["single_instance"], not original)
        self.assertFalse(self.page.has_pending_changes())
        self.page._single_instance_switch.setChecked(original)
        self.page.discard_changes()
        self.assertEqual(self.page._single_instance_switch.isChecked(), not original)
        self.assertFalse(self.page.has_pending_changes())

    def test_schedule_does_not_resync_before_apply(self):
        with patch.object(self.win, "schedule_resync") as resync:
            self.page._sched_switch.setChecked(True)
            self.assertFalse(self.win.settings["schedule_enabled"])
            resync.assert_not_called()
            self.assertTrue(self.page.apply_changes())
            self.assertTrue(self.win.settings["schedule_enabled"])
            resync.assert_called_once()

    def test_schedule_games_persist_only_after_apply_and_can_reset(self):
        key = schedule_core.PLUGIN_FILES_KEY
        games = [dict(name="甲", _file="one.json", enabled=False),
                 dict(name="乙", _file="two.json", enabled=True)]
        with patch.object(self.win, "plugins", games):
            self.page.begin_session()
            self.assertTrue(self.page._sched_all.isChecked())
            self.page._sched_all.setChecked(False)
            self.assertTrue(self.page._sched_game_checks["one.json"].isChecked())
            self.page._sched_game_checks["two.json"].setChecked(False)
            self.assertNotIn(key, self._disk_settings())
            self.assertNotIn(key, self.win.settings)
            self.page.discard_changes()
            self.assertTrue(self.page._sched_all.isChecked())
            self.page._sched_all.setChecked(False)
            self.page._sched_game_checks["two.json"].setChecked(False)
            self.assertTrue(self.page.apply_changes())
            self.assertEqual(self._disk_settings()[key], ["one.json"])

            games[0]["name"] = "甲（已改名）"
            self.win.plugins.reverse()
            self.page.begin_session()
            self.assertFalse(self.page._sched_all.isChecked())
            self.assertTrue(self.page._sched_game_checks["one.json"].isChecked())
            self.assertFalse(self.page._sched_game_checks["two.json"].isChecked())

            self.page._sched_all.setChecked(True)
            self.assertTrue(self.page.apply_changes())
            self.assertNotIn(key, self._disk_settings())

    def test_enabled_schedule_rejects_empty_custom_selection(self):
        with (patch.object(self.win, "plugins", [dict(name="甲", _file="one.json")]),
              patch.object(QMessageBox, "warning") as warn):
            self.page.begin_session()
            self.page._sched_switch.setChecked(True)
            self.page._sched_all.setChecked(False)
            self.page._sched_game_checks["one.json"].setChecked(False)
            self.assertFalse(self.page.apply_changes())
            self.assertFalse(self._disk_settings()["schedule_enabled"])
            warn.assert_called_once()

    def test_theme_stays_inactive_until_apply(self):
        from ui_qt import theme
        original = self.win.settings.get("theme")
        chosen = next(name for name in theme.THEMES if name != original)
        with patch.object(self.win, "apply_theme_and_rebuild") as rebuild:
            self.page._apply_theme(chosen)
            self.assertEqual(self.win.settings.get("theme"), original)
            rebuild.assert_not_called()
            self.assertTrue(self.page.apply_changes())
            self.assertEqual(self.win.settings["theme"], chosen)
            rebuild.assert_called_once()

    def test_failed_write_keeps_draft_and_active_config(self):
        self.page._single_instance_switch.setChecked(False)
        with (patch.object(glue, "_atomic_write_json",
                           side_effect=OSError("disk full")),
              patch("ui_qt.settings_page.QMessageBox.critical") as error):
            self.assertFalse(self.page.apply_changes())
        error.assert_called_once()
        self.assertTrue(self.page.has_pending_changes())
        self.assertTrue(self.win.settings["single_instance"])
        self.assertTrue(self._disk_settings()["single_instance"])

    def test_navigation_cancel_discard_and_save(self):
        self.page._single_instance_switch.setChecked(False)
        with patch("ui_qt.settings_page.QMessageBox.question",
                   return_value=QMessageBox.StandardButton.Cancel):
            self.win.go("home")
        self.assertEqual(self.win.current_view, "settings")
        self.assertTrue(self.page.has_pending_changes())
        with patch("ui_qt.settings_page.QMessageBox.question",
                   return_value=QMessageBox.StandardButton.Discard):
            self.win.go("home")
        self.assertEqual(self.win.current_view, "home")
        self.assertFalse(self.page.has_pending_changes())
        self.win.go("settings")
        self.page._single_instance_switch.setChecked(False)
        with patch("ui_qt.settings_page.QMessageBox.question",
                   return_value=QMessageBox.StandardButton.Save):
            self.win.go("home")
        self.assertEqual(self.win.current_view, "home")
        self.assertFalse(self._disk_settings()["single_instance"])

    def test_close_cancel_then_save(self):
        self.win.show()
        self.page._single_instance_switch.setChecked(False)
        with patch("ui_qt.settings_page.QMessageBox.question",
                   return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.win.close())
        self.assertTrue(self.page.has_pending_changes())
        with patch("ui_qt.settings_page.QMessageBox.question",
                   return_value=QMessageBox.StandardButton.Save):
            self.assertTrue(self.win.close())
        self.assertFalse(self._disk_settings()["single_instance"])

    def test_task_limit_and_email_text_wait_for_apply(self):
        plugin_path = os.path.join(self.tmp.name, "task.json")
        with open(plugin_path, "w", encoding="utf-8") as fh:
            json.dump({"name": "测试任务"}, fh)
        plugin = {"_file": plugin_path, "name": "测试任务"}
        self.win.plugins.append(plugin)
        self.page.begin_session()
        row = next(s for p, s in self.page._task_cap_rows if p is plugin)
        mode = self.page._task_cap_modes[id(plugin)]
        mode.setCurrentIndex(mode.findData("manual"))
        row.setValue(25)
        self.page._notify_user.setText("test@example.com")
        self.assertNotIn("max_run_min", plugin)
        with open(plugin_path, encoding="utf-8") as fh:
            self.assertNotIn("max_run_min", json.load(fh))
        self.assertNotEqual(self.win.settings.get("notify_username"), "test@example.com")
        self.assertTrue(self.page.apply_changes())
        self.assertEqual(plugin["max_run_mode"], "manual")
        self.assertEqual(plugin["max_run_min"], 25)
        with open(plugin_path, encoding="utf-8") as fh:
            saved = json.load(fh)
            self.assertEqual(saved["max_run_mode"], "manual")
            self.assertEqual(saved["max_run_min"], 25)
        self.assertEqual(self.win.settings["notify_username"], "test@example.com")

    def test_task_limit_off_auto_and_discard_apply(self):
        """关闭、自动和自定义模式都经过应用；退出设置放弃不改变插件。"""
        plugin_path = os.path.join(self.tmp.name, "task-mode.json")
        with open(plugin_path, "w", encoding="utf-8") as fh:
            json.dump({"name": "测试任务", "max_run_min": 35}, fh)
        plugin = {"_file": plugin_path, "name": "测试任务", "max_run_min": 35}
        self.win.plugins.append(plugin)
        self.page.begin_session()
        mode = self.page._task_cap_modes[id(plugin)]
        self.assertEqual(mode.currentData(), "manual")  # 兼容旧配置
        mode.setCurrentIndex(mode.findData("off"))
        self.assertTrue(self.page.has_pending_changes())
        self.assertNotIn("max_run_mode", plugin)
        self.assertEqual(plugin["max_run_min"], 35)
        self.page.discard_changes()
        self.assertFalse(self.page.has_pending_changes())
        self.assertEqual(plugin["max_run_min"], 35)

        mode = self.page._task_cap_modes[id(plugin)]
        mode.setCurrentIndex(mode.findData("off"))
        self.assertTrue(self.page.apply_changes())
        self.assertEqual(plugin["max_run_mode"], "off")
        self.assertNotIn("max_run_min", plugin)
        with open(plugin_path, encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(saved["max_run_mode"], "off")
        self.assertNotIn("max_run_min", saved)
        self.assertEqual(self.page._task_cap_effective_labels[id(plugin)].text(),
                         "当前不限制单任务时长")

        mode = self.page._task_cap_modes[id(plugin)]
        mode.setCurrentIndex(mode.findData("auto"))
        self.assertTrue(self.page.apply_changes())
        self.assertEqual(plugin["max_run_mode"], "auto")
        self.assertNotIn("max_run_min", plugin)
        with open(plugin_path, encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(saved["max_run_mode"], "auto")
        self.assertNotIn("max_run_min", saved)

    def test_task_limit_apply_failure_retains_draft(self):
        plugin_path = os.path.join(self.tmp.name, "task-mode-error.json")
        with open(plugin_path, "w", encoding="utf-8") as fh:
            json.dump({"name": "测试任务"}, fh)
        plugin = {"_file": plugin_path, "name": "测试任务"}
        self.win.plugins.append(plugin)
        self.page.begin_session()
        mode = self.page._task_cap_modes[id(plugin)]
        mode.setCurrentIndex(mode.findData("off"))
        with (patch.object(glue, "_atomic_write_json_batch",
                           side_effect=OSError("disk full")),
              patch("ui_qt.settings_page.QMessageBox.critical") as error):
            self.assertFalse(self.page.apply_changes())
        error.assert_called_once()
        self.assertTrue(self.page.has_pending_changes())
        self.assertEqual(mode.currentData(), "off")
        self.assertNotIn("max_run_mode", plugin)
        with open(plugin_path, encoding="utf-8") as fh:
            self.assertNotIn("max_run_mode", json.load(fh))

    # ---- 邮件通知：收件邮箱列表增删 ----
    def _receiver_items(self):
        page = self.page
        return [page._notify_receiver_list.item(i).text()
                for i in range(page._notify_receiver_list.count())]

    def test_notify_receivers_add_dedupe_invalid_and_remove(self):
        self.page.begin_session()
        page = self.page
        page._notify_receiver_input.setText("a@qq.com")
        page._add_notify_receiver()
        # 一次粘贴多个 + 重复项去重
        page._notify_receiver_input.setText("b@163.com, a@qq.com；c@qq.com")
        page._add_notify_receiver()
        self.assertEqual(self._receiver_items(),
                         ["a@qq.com", "b@163.com", "c@qq.com"])
        # 格式不合法的邮箱不入列
        page._notify_receiver_input.setText("bad-addr")
        page._add_notify_receiver()
        self.assertEqual(self._receiver_items(),
                         ["a@qq.com", "b@163.com", "c@qq.com"])
        # 输入框用后清空
        self.assertEqual(page._notify_receiver_input.text(), "")
        # 选中删除
        page._notify_receiver_list.item(1).setSelected(True)
        page._remove_notify_receiver()
        self.assertEqual(self._receiver_items(), ["a@qq.com", "c@qq.com"])
        # 未选中时点删除：无变化、不标脏
        page._remove_notify_receiver()
        self.assertEqual(self._receiver_items(), ["a@qq.com", "c@qq.com"])

    def test_notify_sources_wait_for_apply_and_persist(self):
        page = self.page
        scheduled = page._notify_scheduled
        manual = page._notify_manual
        self.assertFalse(scheduled.isEnabled())
        self.assertFalse(manual.isEnabled())
        scheduled.click()
        manual.click()
        self.assertTrue(scheduled.isChecked())
        self.assertFalse(manual.isChecked())
        self.assertFalse(page.has_pending_changes())

        page._notify_switch.click()
        self.assertTrue(scheduled.isEnabled())
        self.assertTrue(manual.isEnabled())
        scheduled.click()
        manual.click()
        self.assertTrue(page.has_pending_changes())
        self.assertNotIn("notify_scheduled", self.win.settings)
        self.assertNotIn("notify_manual", self._disk_settings())
        page.discard_changes()
        self.assertFalse(scheduled.isEnabled())
        self.assertTrue(scheduled.isChecked())
        self.assertFalse(manual.isChecked())

        page._notify_switch.click()
        scheduled.click()
        manual.click()
        page._notify_switch.click()
        self.assertFalse(manual.isEnabled())
        self.assertTrue(page.apply_changes())
        self.assertTrue(self._disk_settings()["notify_manual"])
        self.assertFalse(self._disk_settings()["notify_scheduled"])
        self.assertFalse(self._disk_settings()["notify_enabled"])
        self.assertFalse(manual.isEnabled())
        page._notify_switch.click()
        self.assertTrue(manual.isEnabled())
        self.assertTrue(manual.isChecked())
        self.assertFalse(scheduled.isChecked())

    def test_notify_receivers_wait_for_apply_and_persist(self):
        self.page.begin_session()
        page = self.page
        page._notify_receiver_input.setText("a@qq.com")
        page._add_notify_receiver()
        self.assertNotIn("notify_receivers", self.win.settings)
        self.assertTrue(page.apply_changes())
        self.assertEqual(self.win.settings["notify_receivers"], ["a@qq.com"])
        self.assertEqual(self._disk_settings()["notify_receivers"], ["a@qq.com"])
        # 旧单收件人键随应用从盘上移除（迁移完成）
        self.assertNotIn("notify_receiver", self._disk_settings())

    def test_notify_legacy_receiver_key_shown_and_migrates(self):
        # 老配置只有单收件人键：进设置页显示为列表条目
        self.win.settings["notify_receiver"] = "old@qq.com"
        self.win.settings.pop("notify_receivers", None)
        self.page.begin_session()
        self.assertEqual(self._receiver_items(), ["old@qq.com"])
        # 删光条目并应用 = 回到「发给自己」；特意清空不被旧键复活
        self.page._notify_receiver_list.item(0).setSelected(True)
        self.page._remove_notify_receiver()
        self.assertTrue(self.page.apply_changes())
        self.assertEqual(self.win.settings.get("notify_receivers"), [])
        self.assertNotIn("notify_receiver", self.win.settings)

    def test_notify_receivers_visible_and_sized(self):
        """列表控件可见、高度随条目数伸缩，不出现裁切/大块空白等显示异常。"""
        page = self.page
        self.assertTrue(page._notify_receiver_list.isVisibleTo(page))
        self.assertTrue(page._notify_receiver_input.isVisibleTo(page))
        self.assertTrue(page._btn_receiver_add.isVisibleTo(page))
        self.assertTrue(page._btn_receiver_del.isVisibleTo(page))
        # 3 个条目时高度足够完整显示最后一行（2026-10-26 固定高度实测裁切）
        page.begin_session()
        for addr in ("a@qq.com", "b@163.com", "c@qq.com"):
            page._notify_receiver_input.setText(addr)
            page._add_notify_receiver()
        lst = page._notify_receiver_list
        row_h = lst.sizeHintForRow(0)
        self.assertGreater(row_h, 0)
        self.assertGreaterEqual(lst.height(), row_h * 3)
        # 全部删光后收缩回单行高度，不残留大块空白
        lst.selectAll()
        page._remove_notify_receiver()
        self.assertEqual(self._receiver_items(), [])
        fm_row = lst.fontMetrics().height() + 14   # 空列表时实现里的兜底行高
        self.assertLessEqual(lst.height(), max(row_h, fm_row) + 12)


if __name__ == "__main__":
    unittest.main()
