# -*- coding: utf-8 -*-
"""ui_qt 离屏冒烟测试:不依赖显示器,验证主窗口构建/页面切换/日志上限/定时任务。"""
import datetime
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import schedule_core  # noqa: E402
from PySide6.QtCore import Qt, QTime  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QComboBox, QDialog, QSizePolicy, QSpinBox, QTimeEdit,
)
from ui_qt import core_glue as glue  # noqa: E402
from ui_qt import widgets  # noqa: E402


class TestUiQt(unittest.TestCase):
    app = None
    win = None

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from ui_qt.app import MainWindow
        cls.win = MainWindow()
        # 测试只改内存里的 settings,关窗前还原,避免写回真实 settings.json
        cls._orig_settings = dict(cls.win.settings)

    @classmethod
    def tearDownClass(cls):
        cls.win.settings.clear()
        cls.win.settings.update(cls._orig_settings)
        cls.win.close()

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
        self.win.close()
        self.assertFalse(self.win.isVisible())   # 隐藏到托盘,程序未退出
        self.win.show_main_window()
        self.assertTrue(self.win.isVisible())

    def test_force_quit_closes_window(self):
        from ui_qt.app import MainWindow
        win2 = MainWindow()
        win2._force_quit = True
        win2.close()
        self.assertFalse(win2.isVisible())
        win2.deleteLater()

    def test_controller_idle(self):
        self.assertFalse(self.win.controller.running)
        self.assertEqual(self.win.controller.run_state.get("state"), "idle")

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

    def test_fire_scheduled_confirm_calls_start_run(self):
        import ui_qt.app as app_mod
        restore = self._with_fake_plugins()
        started = {}

        class StubDialog:
            def __init__(self, parent, time_text, countdown, names):
                self.names = names

            def exec(self):
                return int(QDialog.DialogCode.Accepted)

        orig_dialog = app_mod.ScheduleCountdownDialog
        self.win.start_run = lambda scheduled=False: started.update(scheduled=scheduled)
        app_mod.ScheduleCountdownDialog = StubDialog
        try:
            self.win._fire_scheduled({"time_text": "04:00", "countdown_sec": 30})
        finally:
            app_mod.ScheduleCountdownDialog = orig_dialog
            del self.win.start_run
            restore()
        self.assertTrue(started.get("scheduled"))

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

    # ---- 定时任务:设置页时间/倒计时接线(改动必须写回并重算下次触发) ----
    def test_settings_schedule_controls_write_back(self):
        from PySide6.QtCore import QTime
        page = self.win.pages["settings"]
        orig = dict(self.win.settings)
        try:
            # 先把页面刷到已知状态:启用 + 开关勾上(不依赖本机 settings.json 初态)
            self.win.settings["schedule_enabled"] = True
            page.refresh()
            self.assertTrue(page._sched_switch.isChecked())

            t = page._sched_time.time().addSecs(60)   # 相对当前值 +1 分钟,必触发 timeChanged
            page._sched_time.setTime(t)
            self.assertEqual(self.win.settings.get("schedule_time"), t.toString("HH:mm"))
            self.assertIsNotNone(self.win._sched_next)
            self.assertEqual(self.win._sched_next.strftime("%H:%M"), t.toString("HH:mm"))

            v = (page._sched_count.value() + 1
                 if page._sched_count.value() < schedule_core.COUNTDOWN_MAX
                 else page._sched_count.value() - 1)
            page._sched_count.setValue(v)
            self.assertEqual(self.win.settings.get("schedule_countdown_sec"), v)
        finally:
            self.win.settings.clear()
            self.win.settings.update(orig)
            self.win.schedule_resync()
            page.refresh()   # 全程 _loading=True,不会写回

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
            page.refresh()   # 同步设置到控件
            self.assertIs(page._single_instance_switch.isChecked(), orig)
            # 程序化翻转开关 → 触发 toggled → 写回设置
            page._single_instance_switch.setChecked(not orig)
            self.assertIs(self.win.settings.get("single_instance"), not orig)
        finally:
            self.win.settings["single_instance"] = orig
            page.refresh()   # 还原(_loading 守卫,不会写回)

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
        # 改动写回设置键;重置按钮填入日志建议值(无统计则回退默认)
        writes = []
        orig_save = self.win.save_settings_soon
        self.win.save_settings_soon = lambda: writes.append(1)
        try:
            spin.setValue(0)
            self.assertEqual(self.win.settings[run_stats.QUEUE_TIMEOUT_KEY], 0)
            page._btn_cap_reset.click()
            val = self.win.settings[run_stats.QUEUE_TIMEOUT_KEY]
            self.assertEqual(
                val, run_stats.suggest_timeout_min(glue.LOG_DIR)
                or run_stats.FALLBACK_TIMEOUT_MIN)
            self.assertTrue(writes, "上限改动未触发设置保存")
        finally:
            self.win.save_settings_soon = orig_save
            self.win.settings.pop(run_stats.QUEUE_TIMEOUT_KEY, None)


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

    def test_unfocused_spinbox_ignores_wheel(self):
        spin = QSpinBox()
        spin.setRange(0, 99)
        spin.setValue(5)
        QApplication.sendEvent(spin, self._wheel())
        self.assertEqual(spin.value(), 5, "无焦点滚轮不应改值")

    def test_focused_spinbox_still_steps(self):
        spin = QSpinBox()
        spin.setRange(0, 99)
        spin.setValue(5)
        spin.show()   # 离屏模式下未显示的控件拿不到焦点
        spin.setFocus()
        self.app.processEvents()   # 让焦点事件真正送达
        QApplication.sendEvent(spin, self._wheel())
        self.assertEqual(spin.value(), 6, "有焦点时滚轮应正常步进")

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


if __name__ == "__main__":
    unittest.main()
