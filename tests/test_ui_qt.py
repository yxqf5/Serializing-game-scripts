# -*- coding: utf-8 -*-
"""ui_qt 离屏冒烟测试:不依赖显示器,验证主窗口构建/页面切换/日志上限/定时任务。"""
import datetime
import json
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import schedule_core  # noqa: E402
from PySide6.QtCore import QEvent, Qt, QTime  # noqa: E402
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

    def test_shutdown_save_writes_partial_run_log(self):
        """运行中确认退出:置停止标记并把本轮已产生的日志落盘。

        正常保存随 __DONE__ 收尾执行;强退时进程即将结束,不在这里保存
        的话整轮运行记录(排障最需要的内容)全部丢失。
        """
        import tempfile as _tf
        from unittest.mock import patch
        from ui_qt import run_controller as rc_mod
        from ui_qt.run_controller import RunController
        ctrl = RunController({})
        ctrl._timer.stop()
        ctrl.run_state.update(state="running", total=2)
        ctrl._run_started_at = datetime.datetime.now() - datetime.timedelta(minutes=3)
        ctrl._run_tasks = [("原神", "completed")]
        ctrl._run_log_buffer = [("[05:00:01] 开始串行执行，共 2 个游戏。", None)]
        with _tf.TemporaryDirectory() as d, patch.object(rc_mod, "LOG_DIR", d):
            ctrl.shutdown_save()
            files = os.listdir(d)
            self.assertTrue(any(n.endswith(".md") for n in files),
                            "强退前应把本轮部分日志保存成 md:%s" % files)
            with open(os.path.join(d, [n for n in files if n.endswith(".md")][0]),
                      encoding="utf-8") as f:
                text = f.read()
        self.assertIn("用户停止", text)
        self.assertIn("开始串行执行", text)
        self.assertTrue(ctrl.stop_event.is_set(), "退出时应置停止标记")
        self.assertIsNone(ctrl._run_started_at, "保存后应清运行起点")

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
                return (True, {"mode": 1}, "已把终末地显示模式暂改为独占全屏")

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
            with _p.object(rc_mod.display_ctrl, "apply_for_run",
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
        self.assertEqual((w, h), (2560, 1440))
        self.assertEqual(len(calls["restore"]), 1, "收尾时应还原显示模式")
        self.assertEqual(calls["restore"][0], {"mode": 1})

    def test_queue_without_endfield_leaves_registry_alone(self):
        plugins = [{"name": "原神 · BetterGI", "enabled": True,
                    "preset_game_id": "genshin", "launcher": "x.exe"}]
        calls = self._run_queue(plugins)
        self.assertEqual(calls["sync"], [], "队列不含终末地不应动注册表")
        self.assertEqual(calls["restore"], [])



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

    def test_unfocused_slider_ignores_wheel(self):
        from PySide6.QtWidgets import QSlider
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(0, 99)
        s.setValue(5)
        QApplication.sendEvent(s, self._wheel())
        self.assertEqual(s.value(), 5, "无焦点滑杆不应被滚轮改值")

    def test_focused_slider_still_steps(self):
        from PySide6.QtWidgets import QSlider
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(0, 99)
        s.setValue(5)
        s.show()   # 离屏模式下未显示的控件拿不到焦点
        s.setFocus()
        self.app.processEvents()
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
        self.assertTrue(spin.hasFocus(), "测试前置:数字框应已点选")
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
            QTest.mouseClick(spin, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            fw = QApplication.focusWidget()
            self.assertIsNotNone(fw, "点击后应有控件获得焦点")
            self.assertIs(widgets._owning_value_widget(fw), spin,
                          "点击后的焦点应归属数字框")
            QApplication.sendEvent(spin, self._wheel())
            self.assertEqual(spin.value(), 6, "真实点击点选后滚轮应正常步进")
        finally:
            host.close()


class TestWheelGuardPages(unittest.TestCase):
    """滚轮防误改集成验证:真实设置页/玻璃调参面板控件 + 页面照常滚屏。"""

    @classmethod
    def setUpClass(cls):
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
        cls.win.save_settings_soon = cls._orig_save
        cls.win.close()
        cls.win.settings.clear()
        cls.win.settings.update(cls._orig_settings)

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
        cls.app = QApplication.instance() or QApplication([])
        from ui_qt.app import MainWindow
        cls.win = MainWindow()
        cls._orig_settings = dict(cls.win.settings)

    @classmethod
    def tearDownClass(cls):
        cls.win.settings.clear()
        cls.win.settings.update(cls._orig_settings)
        cls.win.close()

    def setUp(self):
        self.page = self.win.pages["settings"]

    def _row_of(self, plugin):
        return next(s for p, s in self.page._task_cap_rows if p is plugin)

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
        """填正数写插件 max_run_min,改回 0(自动)清除手动值。"""
        fake = {"name": "测试任务乙", "id": "fake_b"}
        self.win.plugins.append(fake)
        try:
            self.page._rebuild_task_cap_rows()
            row = self._row_of(fake)
            self.assertEqual(row.value(), 0)          # 默认「自动」
            row.setValue(45)
            self.assertEqual(fake.get("max_run_min"), 45)
            row.setValue(0)
            self.assertNotIn("max_run_min", fake)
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


if __name__ == "__main__":
    unittest.main()
