# -*- coding: utf-8 -*-
"""主窗口与应用入口。

移植自 tkinter 版:_build_shell(432)/_build_global_run_bar(499)/go(573)/
toggle(1825)/toggle_parallel(1844)/move_plugin(1866)/move(1876)/
delete_plugin(1891)/add_plugin(1905)/_refresh_run_buttons(2696)/
_refresh_card_controls(2717)/_update_global_run_bar(2728)/start_run(2755)/
_finish_preflight(2780)/stop_run(2828)/窗口持久化(_on_window_configure 等)。
"""
import datetime
import os
import sys

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel,
    QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
    QSizePolicy, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget,
)

import preflight
import power_ctrl
import runner_core
import display_ctrl
import schedule_core
from app_lifecycle import initialize_lifecycle, record_lifecycle
from windows_job import current_job_info, maybe_relaunch_outside_kill_job
from app_paths import resource_path
from ui_helpers import LogStore, clamp_window_bounds

import ui_qt.core_glue as glue
from ui_qt import theme
from ui_qt import widgets
from ui_qt.add_page import AddPage
from ui_qt.dialogs import ScheduleCountdownDialog
from ui_qt.edit_page import EditPage
from ui_qt.help_page import HelpPage
from ui_qt.home_page import HomePage
from ui_qt.run_controller import RunController
from ui_qt.settings_page import SettingsPage
from ui_qt.wizard_page import WizardPage

MIN_W, MIN_H = 940, 660
APP_USER_MODEL_ID = "Games.Py.SerialRunner.GameAssistant.1"
APP_ICON_PNG = resource_path("assets", "icons", "app.png")
# 单实例锁:打包版与源码版共用一个 key——任何时刻只允许一个助手在运行,
# 防止两个实例各自记着定时时刻、到点抢鼠标(2026-09-14 双开事故)
SINGLE_INSTANCE_KEY = "Games.Py.SerialRunner.GameAssistant.Qt"


def _single_instance_server(key=SINGLE_INSTANCE_KEY):
    """尝试成为唯一实例。

    成功 → 返回已监听的 QLocalServer;已有实例在运行 → 通过本地套接字通知
    它把主窗口带到前台,返回 None(调用方应直接退出)。QLocalServer 随进程
    退出自动销毁,不会阻塞下次启动;removeServer 兜底清理异常残留。
    """
    from PySide6 import QtNetwork
    sock = QtNetwork.QLocalSocket()
    sock.connectToServer(key)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        return None
    QtNetwork.QLocalServer.removeServer(key)
    server = QtNetwork.QLocalServer()
    if not server.listen(key):
        return None   # 监听失败按"无法确认唯一"处理,宁可不启动
    return server


def _set_app_user_model_id():
    """Windows 任务栏独立分组（须在创建窗口前，否则仍显示 python 图标）。"""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def _install_error_capture(log_dir=None):
    """把槽内异常/stderr 落到 <log_dir>\\界面错误.log，让“点了没反应”有据可查。

    打包版（无控制台）里 sys.stderr 是 None，PySide6 对槽内异常只往
    stderr 打一份 traceback 就吞掉——历史对话框空列表那次排查正是拿不到
    它才无从定位。源码版控制台输出照旧（tee 到文件），打包版则全落文件。
    """
    log_dir = log_dir or glue.LOG_DIR
    try:
        os.makedirs(log_dir, exist_ok=True)
        path = os.path.join(log_dir, "界面错误.log")
        fh = open(path, "a", encoding="utf-8", buffering=1)
    except OSError:
        return
    import threading
    import traceback

    fh.write("\n===== 会话开始 %s ｜ PySide6 %s / Python %s =====\n" % (
        datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        __import__("PySide6").__version__, sys.version.split()[0]))

    class _Tee:
        """同时写留档文件与原流；任一侧失败不影响另一侧。"""

        def __init__(self, first, second):
            self._first, self._second = first, second

        def write(self, text):
            try:
                self._first.write(text)
            except Exception:
                pass
            return self._second.write(text) if self._second is not None else len(text)

        def flush(self):
            for s in (self._first, self._second):
                try:
                    if s is not None:
                        s.flush()
                except Exception:
                    pass

    def _hook(typ, value, tb):
        fh.write("--- 未捕获异常 %s ---\n" % datetime.datetime.now()
                 .strftime("%Y-%m-%d %H:%M:%S"))
        traceback.print_exception(typ, value, tb, file=fh)

    sys.excepthook = _hook
    threading.excepthook = lambda args: _hook(args.exc_type, args.exc_value,
                                              args.exc_traceback)
    if sys.stderr is None or not hasattr(sys.stderr, "write"):
        # 打包版（无控制台）stderr 为 None，直接换成留档文件
        sys.stderr = fh
    else:
        sys.stderr = _Tee(fh, sys.stderr)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = glue.load_settings()
        from ui_qt.glass import migrate_glass_settings
        glass_migrated = migrate_glass_settings(self.settings)
        self.plugins = []
        self.controller = RunController(self.settings)
        # 界面日志存储(完整内容可导出/复制),HomePage→LogPanel 共用
        self.log_store = LogStore(max_lines=10000)
        self.current_view = None
        self._temp_pages = {}          # add/edit 临时页,返回 home 后销毁
        self._restoring_window = True  # 恢复几何期间不触发保存
        self._cards_disabled = None    # 卡片控制态(运行中禁用)
        self._sched_next = None        # 定时任务下次触发时刻(None=未启用)
        self._scheduled_preflight = False  # 本轮前检查来自定时触发(警告不弹窗)
        self._sched_awake_held = False     # 定时等待期间的防睡眠是否由本窗口持有
        self._force_quit = False           # 托盘「退出」置位:closeEvent 走真正退出
        self._quit_after_run = False       # 已确认退出，等待工作线程完成清理
        self._tray_hint_shown = False      # 首次最小化到托盘的气泡只提示一次

        self.setWindowTitle("一键长草 · 游戏串行助手")
        self.setMinimumSize(MIN_W, MIN_H)
        try:
            self.setWindowIcon(QIcon(APP_ICON_PNG))
        except Exception:
            pass
        theme.load_bundled_fonts()   # 内置 Space Grotesk(失败静默回退系统字体)
        self._restore_window_geometry()

        # 防抖定时器:窗口几何 500ms / 设置 350ms
        self._window_save_timer = QTimer(self)
        self._window_save_timer.setSingleShot(True)
        self._window_save_timer.setInterval(500)
        self._window_save_timer.timeout.connect(self._save_window_state)
        self._settings_save_timer = QTimer(self)
        self._settings_save_timer.setSingleShot(True)
        self._settings_save_timer.setInterval(350)
        self._settings_save_timer.timeout.connect(self._flush_settings)
        if glass_migrated:
            self.save_settings_soon()

        # 运行用时:每秒刷新
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._update_elapsed)
        self._elapsed_timer.start()

        self._build_shell()
        self._apply_qss()
        self._wire_controller()
        self._apply_window_state()

        # 定时任务:每秒轮询到点时刻,弹倒计时确认框(schedule_core 逻辑)
        self.schedule_resync()
        self._sched_timer = QTimer(self)
        self._sched_timer.setInterval(1000)
        self._sched_timer.timeout.connect(self._sched_tick)
        self._sched_timer.start()

        # 系统托盘:关闭窗口可只隐藏到托盘(设置项 close_to_tray,默认开),
        # 防止顺手点 X 把定时任务/挂机流程整个关掉
        self._build_tray()

        # 上次异常退出遗留的分辨率切换,启动时自动恢复(崩溃兜底):
        # 桌面分辨率(display_ctrl)+ 原神注册表分辨率(game_resolution)
        # + 终末地显示模式(endfield_resolution)
        self._startup_display_msgs = []
        _done, _msg = display_ctrl.restore_if_needed()
        if _done:
            self._startup_display_msgs.append(_msg)
        try:
            import game_resolution
            _g_done, _g_msg = game_resolution.restore_pending()
            if _g_done:
                self._startup_display_msgs.append(_g_msg)
        except Exception:
            pass
        try:
            import endfield_resolution
            _ef_done, _ef_msg = endfield_resolution.restore_pending()
            if _ef_done:
                self._startup_display_msgs.append(_ef_msg)
        except Exception:
            pass

        self.reload_plugins()
        for _msg in self._startup_display_msgs:
            self.append_log(_msg)
        self._startup_display_msgs = []
        if not self.settings.get("first_run_done"):
            self.go("first_run")
        else:
            self.go("home")
        self._apply_dark_titlebar()
        # 恢复几何期间忽略 move/resize 事件,300ms 后恢复正常保存
        QTimer.singleShot(300, self._end_restore)

    # ================= 外壳 =================
    def _build_shell(self):
        # 液态玻璃主题:中央画布整面绘制壁纸,其余容器在 QSS 里保持透明
        try:
            from ui_qt.glass import GlassCanvas
            central = GlassCanvas(self.settings)
        except Exception:
            import traceback, sys
            traceback.print_exc()   # 静默回退曾掩盖画布缺失,必须留痕
            central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_sidebar())

        body = QWidget()
        body.setObjectName("glassBody")   # 玻璃主题:透明,壁纸全幅透出
        body_l = QVBoxLayout(body)
        body_l.setContentsMargins(0, 0, 0, 0)
        body_l.setSpacing(0)
        root.addWidget(body, 1)

        # 页面栈(add/edit 由 go() 动态创建入栈)
        self.stack = QStackedWidget()
        body_l.addWidget(self.stack, 1)
        self._bar_wrap = QWidget()
        self._bar_wrap.setObjectName("glassBarWrap")   # 玻璃主题:透明
        self._bar_wrap_lay = QHBoxLayout(self._bar_wrap)
        self._bar_wrap_lay.setContentsMargins(0, 0, 0, 0)
        self._bar_wrap_lay.addWidget(self._build_run_bar())
        body_l.addWidget(self._bar_wrap)
        self._glass_panel = None
        self._apply_bar_float()
        self._apply_sidebar_shadow()

        self.home_page = HomePage(self)
        self.pages = {
            "home": self.home_page,
            "first_run": WizardPage(self),
            "help": HelpPage(self),
            "settings": SettingsPage(self),
        }
        # 玻璃主题:页面根本体透明(否则全局 QWidget 底色遮死壁纸)
        for page in self.pages.values():
            page.setObjectName("glassPage")
        for w in self.pages.values():
            self.stack.addWidget(w)

    def _refresh_glass_button(self):
        """悬浮小球仅玻璃主题显示;切走时收起面板并隐藏小球。"""
        show = bool(self._theme().get("wallpaper"))
        if show and getattr(self, "_glass_ball", None) is None:
            from ui_qt.glass_tune import GlassBall
            self._glass_ball = GlassBall(self.settings, self.centralWidget())
            self._glass_ball.clicked.connect(self._toggle_glass_tune)
        if getattr(self, "_glass_ball", None) is not None:
            self._glass_ball.setVisible(show)
            if show:
                self._place_glass_ball()
        if not show and self._glass_panel is not None:
            self._glass_panel.hide()

    def _place_glass_ball(self):
        """水滴靠右下停放，并自动避开当前页面所有可见按钮。"""
        ball = getattr(self, "_glass_ball", None)
        # MainWindow 构造期间父窗口还未 show，isVisible() 会返回 False；
        # 旧逻辑因此直接退出，让入口永远留在默认坐标 (0, 0) 压住 Logo。
        # isHidden() 只表示我们是否显式隐藏了水滴，适合这里的判断。
        if ball is None or ball.isHidden():
            return
        c = self.centralWidget()
        above_bar = self.run_bar.isVisible() if hasattr(self, "run_bar") else False
        lift = 92 if above_bar else 18
        x = max(12, c.width() - ball.width() - 20)
        y = max(12, c.height() - ball.height() - lift)

        # 页面不同、窗口缩放后按钮位置都会变化。逐个检查实际可见区域，
        # 若重叠就把水滴移到该按钮上方，直到落在一个安全空位。
        obstacles = []
        for button in c.findChildren(QAbstractButton):
            if button is ball or not button.isVisibleTo(c):
                continue
            try:
                top_left = button.mapTo(c, QPoint(0, 0))
                obstacles.append(QRect(top_left, button.size()).adjusted(-10, -10, 10, 10))
            except Exception:
                continue
        for _ in range(len(obstacles) + 1):
            candidate = QRect(x, y, ball.width(), ball.height())
            hit = next((r for r in obstacles if r.intersects(candidate)), None)
            if hit is None:
                break
            y = max(12, hit.top() - ball.height() - 12)
        ball.move(x, y)

    def _toggle_glass_tune(self):
        """右下角浮出/收起液态玻璃调参面板。"""
        if self._glass_panel is not None and self._glass_panel.isVisible():
            self._glass_panel.hide()
            return
        from ui_qt.glass_tune import GlassTunePanel
        if self._glass_panel is None:
            self._glass_panel = GlassTunePanel(self)
            self._glass_panel.changed.connect(self._on_glass_changed)
            self._glass_panel.setParent(self.centralWidget())
            self._glass_panel.setWindowFlags(Qt.Widget)
        self._glass_panel.sync()
        self._glass_panel.adjustSize()
        ball = self._glass_ball
        c = self.centralWidget()
        # 横向从水滴旁展开，底边对齐：大窗口中始终落在日志空白区，
        # 不像旧竖向弹层那样从第五个任务上方压下来。
        x = max(8, ball.x() - self._glass_panel.width() - 12)
        y = max(8, c.height() - self._glass_panel.height() - 24)
        self._glass_panel.move(x, y)
        self._glass_panel.show()
        self._glass_panel.raise_()

    def _on_glass_changed(self):
        """调参面板改动:失效材质缓存,全量重绘。"""
        from ui_qt import glass
        glass.bump_version()
        for w in self.findChildren(QWidget):
            if hasattr(w, "_glass_mat_key"):
                w._glass_mat_key = None
            w.update()

    def _apply_bar_float(self):
        """液态玻璃:运行条离边悬浮(iOS 26 控制层浮在内容上)+ 大软投影;其他贴边。"""
        t = self._theme()
        glass = bool(t.get("wallpaper"))
        m = (14, 2, 14, 12) if glass else (0, 0, 0, 0)
        self._bar_wrap_lay.setContentsMargins(*m)
        bar = self.run_bar
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QGraphicsDropShadowEffect
        if glass:
            eff = getattr(bar, "_shadow", None)
            if eff is None:
                eff = QGraphicsDropShadowEffect(bar)
                bar._shadow = eff
                bar.setGraphicsEffect(eff)
            eff.setBlurRadius(30)
            eff.setOffset(0, 8)
            eff.setColor(QColor(0, 0, 0, 64))
        elif getattr(bar, "_shadow", None) is not None:
            bar.setGraphicsEffect(None)
            bar._shadow = None
        self._refresh_glass_button()

    def _apply_sidebar_shadow(self):
        """玻璃主题:侧栏右缘落影(浮于壁纸之上);其他主题无。"""
        sidebar = getattr(self, "_sidebar", None)
        if sidebar is None:
            return
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QGraphicsDropShadowEffect
        t = self._theme()
        if t.get("wallpaper"):
            eff = getattr(sidebar, "_shadow", None)
            if eff is None:
                eff = QGraphicsDropShadowEffect(sidebar)
                sidebar._shadow = eff
                sidebar.setGraphicsEffect(eff)
            eff.setBlurRadius(24)
            eff.setOffset(6, 0)
            eff.setColor(QColor(60, 40, 90, 40))
        elif getattr(sidebar, "_shadow", None) is not None:
            sidebar.setGraphicsEffect(None)
            sidebar._shadow = None

    def _build_sidebar(self):
        """侧栏:logo + 标题、顶部导航(mono 序号)、底部(管理员徽标/帮助/设置)。"""
        t = self._theme()
        try:
            from ui_qt.glass import GlassCard
            sidebar = GlassCard(self.settings, radius=0)   # 液态玻璃:磨砂侧栏
        except Exception:
            sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(212)
        self._sidebar = sidebar
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(12, 24, 12, 14)
        sl.setSpacing(2)

        # —— 顶部 logo + 标题 ——
        logo_row = QWidget()
        # 透明底:避免全局 QWidget 背景色在侧栏卡底上盖出一块色差
        logo_row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        logo_row.setStyleSheet("background: transparent;")
        ll = QHBoxLayout(logo_row)
        ll.setContentsMargins(8, 0, 0, 0)
        ll.setSpacing(10)
        pixmap = self._load_logo_pixmap(36)
        if pixmap is not None:
            logo_lbl = QLabel()
            logo_lbl.setPixmap(pixmap)
            logo_lbl.setFixedSize(pixmap.size())
            ll.addWidget(logo_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            accent_bar = QFrame()
            accent_bar.setFixedSize(6, 40)
            accent_bar.setStyleSheet("background:%s;border-radius:2px;" % t["accent"])
            ll.addWidget(accent_bar)
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        title = QLabel("一键长草")
        title.setFont(theme.font(self.settings, 16, True))
        sub = QLabel("SERIAL RUNNER")
        sub.setFont(theme.font_display(self.settings, 8, tracking=1.8))
        sub.setStyleSheet("color:%s;" % t["sub"])
        bl.addWidget(title)
        bl.addWidget(sub)
        ll.addWidget(box)
        ll.addStretch(1)
        sl.addWidget(logo_row)
        sl.addSpacing(16)

        # —— 顶部导航(mono 序号标签) ——
        self._nav_buttons = {}
        self._add_nav(sl, "home", "主页", "01")
        self._add_nav(sl, "first_run", "部署向导", "02")
        sl.addStretch(1)

        # —— 底部:管理员状态徽标 / 使用帮助 / 设置 ——
        admin_row = QWidget()
        admin_row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        admin_row.setStyleSheet("background: transparent;")
        al = QHBoxLayout(admin_row)
        al.setContentsMargins(8, 0, 0, 0)
        al.setSpacing(0)
        self._admin_lbl = QLabel()
        self._admin_lbl.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        al.addWidget(self._admin_lbl)
        al.addStretch(1)
        sl.addWidget(admin_row)
        sl.addSpacing(6)
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background:%s;margin-left:8px;margin-right:8px;" % t["line"])
        sl.addWidget(line)
        sl.addSpacing(4)
        self._add_nav(sl, "help", "使用帮助", "")
        self._add_nav(sl, "settings", "设置", "")
        self._refresh_admin_label()
        return sidebar

    def _add_nav(self, layout, key, label, icon):
        """icon 传 mono 序号("01")为顶部导航;传空串为底部纯文本导航。"""
        text = ("  %s   %s" % (icon, label)) if icon else ("      %s" % label)
        btn = QPushButton(text)
        btn.setProperty("class", "nav")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFont(theme.font_display(self.settings, 12))
        btn.setFlat(True)
        btn.clicked.connect(lambda _=False, k=key: self.go(k))
        self._nav_buttons[key] = btn
        layout.addWidget(btn)

    def _highlight_nav(self):
        """当前导航项高亮(动态属性 navActive + 重刷样式)。"""
        for key, btn in self._nav_buttons.items():
            active = (key == self.current_view)
            if btn.property("navActive") != active:
                btn.setProperty("navActive", active)
                style = btn.style()
                style.unpolish(btn)
                style.polish(btn)

    def _refresh_admin_label(self):
        admin = bool(runner_core.is_admin())
        t = self._theme()
        self._admin_lbl.setText("● 管理员模式" if admin else "● 非管理员")
        self._admin_lbl.setFont(theme.font(self.settings, 9))
        self._admin_lbl.setStyleSheet(
            "QLabel { background:%s; color:%s; border-radius:9px; padding:3px 10px; }"
            % (t["ok_soft"] if admin else t["warn_soft"],
               t["ok"] if admin else t["warn"]))

    # ================= 底部全局运行条(主页隐藏,由主卡接管;其余页面显示) =================
    def _build_run_bar(self):
        t = self._theme()
        try:
            from ui_qt.glass import GlassPanel
            bar = GlassPanel(self.settings)   # 液态玻璃:浮动胶囊玻璃条
        except Exception:
            bar = QFrame()
        bar.setObjectName("runbar")
        bar.setFixedHeight(64)
        self.run_bar = bar
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 8, 16, 8)
        bl.setSpacing(8)

        self.global_state_dot = QLabel("●")
        self.global_state_dot.setFont(theme.font(self.settings, 11))
        bl.addWidget(self.global_state_dot)

        self.global_run_title = QLabel("串行任务未运行")
        self.global_run_title.setFont(theme.font(self.settings, 10, True))
        bl.addWidget(self.global_run_title)

        self.global_run_detail = QLabel(" · 准备好后可在任意页面开始")
        self.global_run_detail.setFont(theme.font(self.settings, 9))
        self.global_run_detail.setStyleSheet("color:%s;" % t["sub"])
        bl.addWidget(self.global_run_detail, 1)

        # 运行用时(每秒刷新)
        self.run_elapsed_lbl = QLabel("用时 00:00")
        self.run_elapsed_lbl.setFont(theme.mono_font(self.settings, 9))
        self.run_elapsed_lbl.setStyleSheet("color:%s;" % t["sub"])
        bl.addWidget(self.run_elapsed_lbl)

        self.global_progress = QProgressBar()
        self.global_progress.setFixedWidth(140)
        self.global_progress.setRange(0, 1)
        self.global_progress.setValue(0)
        self.global_progress.setTextVisible(False)
        bl.addWidget(self.global_progress)

        self.global_start_btn = QPushButton("▶ 开始运行")
        self.global_start_btn.setProperty("class", "accent")
        self.global_start_btn.setFont(theme.font(self.settings, 11, True))
        self.global_start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.global_start_btn.setFixedSize(128, 40)
        # lambda:避免 clicked(bool) 的 checked 落进 start_run 的 scheduled 形参
        self.global_start_btn.clicked.connect(lambda: self.start_run())
        bl.addWidget(self.global_start_btn)

        self.global_stop_btn = QPushButton("■ 结束")
        self.global_stop_btn.setProperty("class", "danger")
        self.global_stop_btn.setFont(theme.font(self.settings, 11, True))
        self.global_stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.global_stop_btn.setFixedSize(96, 40)
        self.global_stop_btn.clicked.connect(self.stop_run)
        bl.addWidget(self.global_stop_btn)

        # 兼容旧引用习惯
        self.run_btn = self.global_start_btn
        self.stop_btn = self.global_stop_btn
        self.status_lbl = self.global_run_detail
        return bar

    def _update_global_run_bar(self):
        """状态圆点/标题/进度。圆点:灰=空闲/橙=运行/绿=完成/红=失败。"""
        t = self._theme()
        run_state = self.controller.run_state
        state = run_state.get("state", "idle")
        index = int(run_state.get("index", 0) or 0)
        total = int(run_state.get("total", 0) or 0)
        name = run_state.get("name", "")
        message = run_state.get("message", "") or "就绪"
        parallel_names = run_state.get("parallel_names") or []
        if parallel_names:
            message = "%s · ⇉ 并行：%s" % (message, "、".join(parallel_names))
        if state == "preflight":
            title, detail, color = "正在运行前检查", "检查路径、权限和进程占用…", t["accent"]
        elif state in ("running", "stopping"):
            title = ("%d/%d  %s" % (index, total, name)) if total else (name or "任务运行中")
            detail = message
            color = t["warn"]
        elif state == "finished":
            title, detail = "本轮任务已结束", message
            result = run_state.get("result")
            if result == "cleanup_failed":
                title, color = "进程清理异常", t["err"]
            elif result == "failed":
                color = t["err"]
            elif result == "stopped":
                color = t["sub"]
            elif result == "timeout":
                color = t["err"]
            elif result == "partial":
                color = t["warn"]
            else:
                color = t["ok"]
        else:
            title, detail, color = "任务未运行", "准备好后可在任意页面开始", t["sub"]
            if self._sched_next is not None:
                detail = "下次定时 %s · 准备好后可在任意页面开始" % self._sched_next.strftime("%m-%d %H:%M")
        self.global_run_title.setText(title)
        self.global_run_detail.setText(" · " + detail)
        self.global_state_dot.setStyleSheet("color:%s;" % color)
        self.global_progress.setRange(0, max(1, total))
        self.global_progress.setValue(min(total, index))

    def _update_elapsed(self):
        """运行用时显示:运行中每秒累计,结束后停在最后值,空闲复位。"""
        started = self.controller.run_started_at
        if self.controller.running and started:
            delta = max(0, int((datetime.datetime.now() - started).total_seconds()))
            self.run_elapsed_lbl.setText("用时 %02d:%02d:%02d" % (
                delta // 3600, (delta % 3600) // 60, delta % 60))
        elif self.controller.run_state.get("state") == "idle":
            self.run_elapsed_lbl.setText("用时 00:00")

    # ================= 控制器接线 =================
    def _wire_controller(self):
        self.controller.log_lines.connect(self._on_log_lines)
        self.controller.state_changed.connect(self._on_state_changed)
        self.controller.preflight_done.connect(self._on_preflight_done)
        self.controller.finished.connect(self._on_finished)

    def _on_log_lines(self, lines):
        # LogStore 由主窗口维护(供复制/导出全量日志),面板只负责展示
        self.log_store.append_many(lines)
        self.home_page.log_panel.append_lines(lines)

    def append_log(self, text, level=None):
        """页面主动写一条运行日志(先入 LogStore 再上屏,与运行日志同源)。"""
        lines = [(str(text), level)]
        self.log_store.append_many(lines)
        try:
            self.home_page.log_panel.append_lines(lines)
        except Exception:
            print(text)

    def _on_state_changed(self, snapshot):
        self._update_elapsed()
        self.refresh_run_buttons()

    def _on_finished(self):
        self.refresh_run_buttons()
        if self._quit_after_run:
            # finished 在控制器排水回调里发射；下一次事件循环再关窗。
            QTimer.singleShot(0, self.close)

    # ================= 运行控制 =================
    def start_run(self, scheduled=False, scheduled_queue=None):
        """启动定时清单或主页手动清单，再交由控制器执行前检查。"""
        if self._quit_after_run or self._task_busy():
            return
        if scheduled:
            if scheduled_queue is None:
                scheduled_queue = schedule_core.scheduled_plugins(self.settings, self.plugins)
            # 运行副本统一设为启用，保留主页手动勾选和插件文件里的原值。
            active = [dict(p, enabled=True) for p in scheduled_queue]
        else:
            active = [p for p in self.plugins if p.get("enabled", True)]
        if not active:
            if scheduled:
                self.append_log("[定时] 清单中没有可运行的游戏，请检查定时任务设置。", level="warn")
            else:
                QMessageBox.warning(self, "无法开始", "没有勾选任何游戏，请至少开启一个。")
            return
        # 未开自动切换且当前非 16:9:提醒(开源脚本普遍只适配 16:9)
        if display_ctrl.parse_target(self.settings.get("run_resolution", "off")) is None:
            cur = display_ctrl.current_resolution()
            if cur and abs(cur[0] / cur[1] - 16 / 9) > 0.02:
                tip = ("当前分辨率 %d×%d 不是 16:9，开源脚本可能无法运行；"
                       "可在「设置 → 运行时分辨率」开启自动切换（结束后自动恢复）。" % cur)
                if scheduled:
                    self.append_log("[定时] " + tip, level="warn")
                else:
                    answer = QMessageBox.question(
                        self, "分辨率提示", tip + "\n仍要继续吗？",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No)
                    if answer != QMessageBox.StandardButton.Yes:
                        return
        self._scheduled_preflight = bool(scheduled)
        self.controller.start(active)

    def _on_preflight_done(self, token, active, issues):
        """前检查结果:error 阻断、warn 询问、通过则清日志并开跑(照旧 _finish_preflight)。"""
        if self.controller.run_in_progress or self.controller.running:
            return
        scheduled = self._scheduled_preflight
        self._scheduled_preflight = False
        if preflight.has_blocking_errors(issues):
            self.controller.cancel_preflight()   # 状态复原为「就绪」
            msg = issues[0].get("message", "没有可运行的游戏。")
            if scheduled:
                # 定时触发(凌晨无人值守):弹模态框没人点,会一直挂着挡住
                # 后续交互——与警告同策略,写日志自动跳过本次,明天再试
                self.append_log("[定时] 无法开始：%s，本次定时执行已跳过。"
                                % msg, level="error")
            else:
                QMessageBox.critical(self, "无法开始", msg)
            return
        warns = [i for i in issues if i.get("level") == "warn"]
        if warns and scheduled:
            # 定时触发:警告不弹窗阻塞挂机流程,写进日志自动通过
            for i in warns:
                prefix = ("「%s」" % i["plugin_name"]) if i.get("plugin_name") else ""
                self.append_log("[定时] 警告（已自动通过）：%s%s"
                                % (prefix, i.get("message", "")), level="warn")
        elif warns:
            lines = []
            for i in warns:
                prefix = ("「%s」" % i["plugin_name"]) if i.get("plugin_name") else ""
                lines.append("%s%s" % (prefix, i.get("message", "")))
            answer = QMessageBox.question(
                self, "运行前提示", "发现以下情况，仍要继续吗？\n\n" + "\n".join(lines),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                self.controller.cancel_preflight()   # run_state 复原("就绪")
                return
        # 旧版开跑前清空界面日志(_clear_log(confirm=False));LogStore 由主窗口持有
        self.log_store.clear()
        try:
            self.home_page.log_panel.render_store()
        except Exception:
            pass
        self.controller.begin_run(active, scheduled=scheduled)

    def stop_run(self):
        self.controller.stop()

    def _task_busy(self):
        return (self.controller.run_in_progress or self.controller.running
                or self.controller.preflight_busy)

    def refresh_run_buttons(self):
        busy = self._task_busy()
        can_start_here = self.current_view not in ("add", "edit", "first_run")
        self.global_start_btn.setEnabled(not busy and can_start_here)
        can_stop = self.controller.running and \
            self.controller.run_state.get("state") != "stopping"
        self.global_stop_btn.setEnabled(can_stop)
        self._refresh_card_controls()
        self._update_global_run_bar()
        self._update_tray()

    # ================= 系统托盘 =================
    def _build_tray(self):
        """托盘图标 + 右键菜单(显示/开始/停止/下次定时/退出)。"""
        self._tray = QSystemTrayIcon(QIcon(APP_ICON_PNG), self)
        menu = QMenu(self)   # 挂父对象并留引用:防菜单被回收导致右键失效
        self._tray_menu = menu
        self._tray_act_show = menu.addAction("显示主窗口")
        self._tray_act_show.triggered.connect(self.show_main_window)
        menu.addSeparator()
        self._tray_act_start = menu.addAction("▶ 开始运行")
        self._tray_act_start.triggered.connect(self._tray_start_run)
        self._tray_act_stop = menu.addAction("■ 停止运行")
        self._tray_act_stop.triggered.connect(self.stop_run)
        menu.addSeparator()
        self._tray_act_next = menu.addAction("定时任务未启用")
        self._tray_act_next.setEnabled(False)
        menu.addSeparator()
        self._tray_act_quit = menu.addAction("退出")
        self._tray_act_quit.triggered.connect(self._quit_from_tray)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._update_tray()
        self._tray.show()

    def _on_tray_activated(self, reason):
        """双击/单击托盘图标唤出主窗口。"""
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick,
                      QSystemTrayIcon.ActivationReason.Trigger):
            self.show_main_window()

    def _tray_start_run(self):
        """从托盘开始运行:先把主窗口带回前台,再走正常启动链路。"""
        self.show_main_window()
        self.start_run()

    def _quit_from_tray(self):
        """托盘「退出」:置强制退出位后走完整 closeEvent 清理。"""
        record_lifecycle("tray_exit_requested")
        self._force_quit = True
        self.close()
        if self.isVisible() and not self._quit_after_run:
            self._force_quit = False

    def show_main_window(self):
        """把主窗口带回前台(最小化还原/隐藏重现/置顶激活)。"""
        if self.isMinimized() or not self.isVisible():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _update_tray(self):
        """同步托盘菜单状态与提示文字(refresh_run_buttons/schedule_resync 调用)。"""
        if getattr(self, "_tray", None) is None:
            return
        busy = self._task_busy()
        state = self.controller.run_state.get("state")
        self._tray_act_start.setEnabled(not busy)
        self._tray_act_stop.setEnabled(
            self.controller.running and state != "stopping")
        if self._sched_next is not None:
            self._tray_act_next.setText(
                "下次定时：%s" % self._sched_next.strftime("%m-%d %H:%M"))
        elif bool(self.settings.get("schedule_enabled", False)):
            self._tray_act_next.setText("定时任务：未勾选任何游戏或时刻无效")
        else:
            self._tray_act_next.setText("定时任务未启用")
        if self.controller.run_in_progress or self.controller.running:
            tip = "一键长草助手 · 任务运行或清理中"
        elif self._sched_next is not None:
            tip = "一键长草助手 · 下次定时 %s" % self._sched_next.strftime("%m-%d %H:%M")
        else:
            tip = "一键长草助手"
        self._tray.setToolTip(tip)

    # ================= 定时任务 =================
    def schedule_resync(self):
        """启动/设置变化后重算下次触发时刻(未启用或时刻非法 → None)。"""
        cfg = schedule_core.schedule_config(self.settings)
        if cfg["enabled"]:
            self._sched_next = schedule_core.next_daily_occurrence(
                cfg["time"], datetime.datetime.now())
        else:
            self._sched_next = None
        self._apply_schedule_power(cfg)
        self._update_global_run_bar()   # 空闲条上的「下次定时」提示
        self._update_tray()             # 托盘菜单的「下次定时」与提示文字
        home = getattr(self, "home_page", None)   # __init__ 早期主页尚未创建
        if home is not None:
            home.refresh_status()       # 主页「下次定时」徽标同步,避免与设置页不一致

    def _apply_schedule_power(self, cfg):
        """按定时设置安排电源行为:唤醒计时器 + 可选的防自动睡眠(power_ctrl)。

        - 唤醒计时器指到下次触发时刻:睡眠/休眠中的电脑到点自动唤醒
          (需电源计划「允许使用唤醒计时器」;设置失败时写日志提示改用防睡眠)。
        - 「阻止自动睡眠」开启:等待期间电脑不自动睡(显示器仍会正常关闭)。
        """
        if cfg["enabled"] and self._sched_next is not None:
            ok, msg = power_ctrl.arm_wake_timer(self._sched_next)
            if not ok:
                self.append_log("[定时] 唤醒计时器未生效：%s。若电脑睡眠则到点不会"
                                "自动唤醒，建议保持勾选「阻止自动睡眠」。" % msg,
                                level="warn")
        else:
            power_ctrl.cancel_wake_timer()
        want = bool(cfg["enabled"] and cfg["keep_awake"])
        if want and not self._sched_awake_held:
            power_ctrl.hold_awake()
            self._sched_awake_held = True
            self.append_log("[定时] 等待定时期间：阻止系统睡眠（显示器不受影响，"
                            "照常按电源计划熄灭）。")
        elif not want and self._sched_awake_held:
            power_ctrl.release_awake()
            self._sched_awake_held = False

    def _sched_tick(self):
        """每秒检查:到点则触发一次定时流程(弹倒计时确认框)。"""
        if self._sched_next is None:
            return
        now = datetime.datetime.now()
        if now < self._sched_next:
            return
        cfg = schedule_core.schedule_config(self.settings)
        # 先把下次触发推到明天,避免确认框打开期间每秒重复触发
        self._sched_next = (schedule_core.next_daily_occurrence(cfg["time"], now)
                            if cfg["enabled"] else None)
        self._fire_scheduled(cfg)
        self._apply_schedule_power(cfg)   # 唤醒计时器/防睡眠跟进到明天
        # 「下次定时」已变(含跳过本次的情形):立即同步运行条、托盘与主页徽标
        self._update_global_run_bar()
        self._update_tray()
        self.home_page.refresh_status()

    def _fire_scheduled(self, cfg):
        if self._task_busy():
            self.append_log("[定时] %s 到点，但任务正在运行，本次定时执行已跳过。"
                            % cfg["time_text"], level="warn")
            return
        if power_ctrl.is_session_locked():
            self.append_log("[定时] %s 到点，但电脑处于锁屏状态：锁屏下脚本无法"
                            "截屏和模拟鼠标，本次已跳过。定时挂机请保持不锁屏"
                            "（显示器可以关闭）。" % cfg["time_text"], level="warn")
            return
        active = schedule_core.scheduled_plugins(self.settings, self.plugins)
        if not active:
            self.append_log("[定时] %s 到点，但定时清单中没有可运行的游戏，本次已跳过。"
                            "请检查「设置 → 定时任务」。" % cfg["time_text"], level="warn")
            return
        # 确认框:点「立即运行」或倒计时归零 → 开跑;点「跳过」/Esc → 放弃本次
        try:
            if not self.isVisible() or self.isMinimized():
                # 窗口可能正隐藏在托盘里:先带回来,确认框才看得见
                self.showNormal()
            self.activateWindow()
            names = [p.get("name", "未命名") for p in active]
            dlg = ScheduleCountdownDialog(self, cfg["time_text"],
                                          cfg["countdown_sec"], names)
            proceed = dlg.exec() == QDialog.DialogCode.Accepted
        except Exception as e:
            self.append_log("[定时] 确认框异常：%s，本次定时执行已跳过。" % e,
                            level="error")
            return
        if proceed:
            self.append_log("[定时] 已确认，开始执行定时任务。", level="ok")
            self.start_run(scheduled=True, scheduled_queue=active)
        else:
            self.append_log("[定时] 已跳过本次定时执行（明天 %s 会再次询问）。"
                            % cfg["time_text"], level="warn")

    def _refresh_card_controls(self):
        """运行中禁用卡片操作(旧 _refresh_card_controls 语义):
        忙闲状态翻转时重建卡片,卡片控件按 controller 状态自行启停。"""
        busy = bool(self._task_busy())
        if busy != self._cards_disabled:
            self._cards_disabled = busy
            self.home_page.refresh_cards()

    # ================= 路由 =================
    def go(self, name, plugin=None):
        previous_view = self.current_view
        if (self.current_view == "settings" and name != "settings"
                and not self.pages["settings"].confirm_leave()):
            return
        if name in ("add", "edit"):
            page = self._get_temp_page(name)
            if name == "add":
                page.open_for(plugin if isinstance(plugin, str) else None)
            else:
                page.open_for(plugin if isinstance(plugin, dict) else {})
            self.current_view = name
            self.run_bar.setVisible(True)
            self._highlight_nav()
            self.stack.setCurrentWidget(page)
            self.refresh_run_buttons()
            return
        # 返回常驻页:销毁 add/edit 临时页,避免堆积
        self._destroy_temp_pages()
        w = self.pages.get(name)
        if w is None:
            return
        self.current_view = name
        # 主页的运行控制由「运行中枢」主卡接管,隐藏全局运行条
        self.run_bar.setVisible(name != "home")
        self._place_glass_ball()
        if name != "home":
            # 离开主页时退出专注模式(旧 go 语义)
            try:
                self.home_page.set_log_focus(False)
            except Exception:
                pass
        if name == "settings":
            if previous_view != "settings":
                w.begin_session()
        elif name in ("first_run", "help"):
            try:
                w.refresh()
            except Exception:
                pass
        elif name == "home":
            # 主页徽标(含「下次定时」)按需重刷,保证与设置页/托盘一致
            try:
                self.home_page.refresh_status()
            except Exception:
                pass
        self._highlight_nav()
        self.stack.setCurrentWidget(w)
        self.refresh_run_buttons()

    def _get_temp_page(self, kind):
        page = self._temp_pages.get(kind)
        if page is None:
            page = AddPage(self) if kind == "add" else EditPage(self)
            self._temp_pages[kind] = page
            self.stack.addWidget(page)
        return page

    def _destroy_temp_pages(self):
        for page in list(self._temp_pages.values()):
            self.stack.removeWidget(page)
            page.deleteLater()
        self._temp_pages.clear()

    def open_edit(self, p):
        self.go("edit", plugin=p)

    def add_plugin(self):
        if self._task_busy():
            return
        self.go("add")

    # ================= 插件操作(照旧版语义) =================
    def reload_plugins(self):
        """重读插件并让主页刷新(reload:order 重排 + 渲染)。"""
        self.plugins = glue.load_plugins()
        for i, p in enumerate(self.plugins, 1):
            if p.get("order") != i:
                p["order"] = i
                glue.save_plugin(p)
        self._render_home()

    def reload_and_render(self):
        self.reload_plugins()

    def _render_home(self):
        self.home_page.refresh_cards()
        self.home_page.refresh_status()

    def _plugin_index(self, p):
        """按插件对象定位下标(卡片顺序会随拖拽变化,不能按值比较)。"""
        for i, q in enumerate(self.plugins):
            if q is p:
                return i
        return -1

    def toggle(self, p):
        if self._task_busy():
            self.home_page.refresh_cards()   # 运行中被拦截:还原开关显示
            return
        p["enabled"] = not bool(p.get("enabled", True))
        glue.save_plugin(p)
        self.home_page.refresh_status()

    def set_all_plugins_enabled(self, enabled: bool):
        """主页「全选 / 全部取消」:批量设置所有游戏的启用状态并逐个落盘。"""
        if self._task_busy():
            return
        changed = False
        for p in self.plugins:
            if bool(p.get("enabled", True)) != enabled:
                p["enabled"] = enabled
                glue.save_plugin(p)
                changed = True
        if changed:
            self.home_page.refresh_status()

    def toggle_parallel(self, p):
        """主页卡片「⇉」快捷开关:切换并行状态并保存。"""
        if self._task_busy():
            self.home_page.refresh_cards()
            return
        p["parallel"] = not bool(p.get("parallel", False))
        glue.save_plugin(p)
        self.home_page.refresh_status()

    def move_plugin(self, p, delta):
        """▲▼ 移动:按插件对象定位当前下标。"""
        if self._task_busy():
            return
        idx = self._plugin_index(p)
        if idx >= 0:
            self.move(idx, delta)

    def move(self, idx, delta):
        if self._task_busy():
            return
        j = idx + delta
        if j < 0 or j >= len(self.plugins) or idx == j:
            return
        self.plugins[idx], self.plugins[j] = self.plugins[j], self.plugins[idx]
        self._save_orders()
        self._render_home()

    def reorder_plugin(self, p, new_index):
        """拖拽落点:把 p 移到 new_index 并落盘 order(_save_orders 语义)。"""
        if self._task_busy():
            return
        idx = self._plugin_index(p)
        if idx < 0:
            return
        new_index = max(0, min(int(new_index), len(self.plugins) - 1))
        if new_index == idx:
            return
        item = self.plugins.pop(idx)
        self.plugins.insert(new_index, item)
        self._save_orders()
        self._render_home()

    def _save_orders(self):
        """把当前列表顺序写回 order 字段,只保存真正变化的任务。"""
        for order, plugin in enumerate(self.plugins, 1):
            if plugin.get("order") != order:
                plugin["order"] = order
                glue.save_plugin(plugin)

    def delete_plugin(self, p):
        if self._task_busy():
            return
        answer = QMessageBox.question(
            self, "确认删除",
            "确定删除「%s」吗？\n（只删本助手里的配置，不影响游戏或脚本本体）" % p.get("name"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            os.remove(p["_file"])
        except Exception as e:
            QMessageBox.critical(self, "删除失败", str(e))
        self.reload_plugins()

    # ================= 主题 / 设置 =================
    def _theme(self):
        return theme.current(self.settings)

    def _apply_qss(self):
        app = QApplication.instance()
        if app is None:
            return
        name = theme.resolve(self.settings)
        app.setStyleSheet(theme.qss(name, self.settings))
        # 全局默认字体用 QFont 设置而非 QSS,避免覆盖各页面 setFont 的自定义字号
        app.setFont(theme.font(self.settings, 11))

    def apply_theme_and_rebuild(self):
        """设置页切换主题/字体后调用:重刷全局样式与配色相关控件。"""
        self._apply_qss()
        self._apply_bar_float()
        self._apply_sidebar_shadow()
        self._refresh_admin_label()
        self._refresh_shell_fonts()
        try:
            self.home_page.log_panel.render_store()
        except Exception:
            pass
        try:
            # 工具栏按钮/标签的字体与配色跟随主题和字号档(此前从未被调用,
            # 专注按钮也因此一直是系统默认样式)
            self.home_page.log_panel.refresh_toolbar()
        except Exception:
            pass
        self._render_home()
        self._highlight_nav()
        self.refresh_run_buttons()
        self._apply_dark_titlebar()
        self.save_settings_soon()

    def _refresh_shell_fonts(self):
        """字号档位/主题变化后,重设外壳各固定控件的字体与配色。"""
        t = self._theme()
        for btn in self._nav_buttons.values():
            btn.setFont(theme.font_display(self.settings, 12))
        self._refresh_admin_label()
        self.global_state_dot.setFont(theme.font(self.settings, 11))
        self.global_run_title.setFont(theme.font(self.settings, 10, True))
        self.global_run_detail.setFont(theme.font(self.settings, 9))
        self.run_elapsed_lbl.setFont(theme.mono_font(self.settings, 9))
        self.global_start_btn.setFont(theme.font(self.settings, 11, True))
        self.global_stop_btn.setFont(theme.font(self.settings, 11, True))
        for lbl in (self.global_run_detail, self.run_elapsed_lbl):
            lbl.setStyleSheet("color:%s;" % t["sub"])
        self.global_progress.setStyleSheet("")

    def save_settings_soon(self):
        self._settings_save_timer.start()

    def _flush_settings(self):
        glue.save_settings(self.settings)

    # ================= 窗口几何持久化 =================
    def _restore_window_geometry(self):
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            sw, sh = geo.width(), geo.height()
        else:
            sw, sh = 1920, 1080
        saved = self.settings.get("window_bounds")
        if saved:
            x, y, w, h = clamp_window_bounds(saved, sw, sh, MIN_W, MIN_H)
            self.setGeometry(x, y, w, h)
        else:
            self.resize(1060, 760)
            self.move(max(0, (sw - 1060) // 2), max(0, (sh - 760) // 2 - 20))
        if self.settings.get("window_maximized"):
            self.setWindowState(Qt.WindowState.WindowMaximized)

    def _schedule_window_save(self):
        if self._restoring_window or not self.isVisible():
            return
        self._window_save_timer.start()

    def _save_window_state(self):
        self.settings["window_maximized"] = self.isMaximized()
        if not self.isMaximized():
            g = self.geometry()
            self.settings["window_bounds"] = {
                "x": g.x(), "y": g.y(), "width": g.width(), "height": g.height(),
            }
        glue.save_settings(self.settings)

    def _end_restore(self):
        self._restoring_window = False

    def moveEvent(self, event):
        super().moveEvent(event)
        self._schedule_window_save()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_window_save()
        self._place_glass_ball()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._schedule_window_save()

    def closeEvent(self, event):
        record_lifecycle("close_requested", force=bool(self._force_quit),
                         after_run=bool(self._quit_after_run),
                         running=bool(self.controller.run_in_progress or
                                      self.controller.running))
        if (not self._quit_after_run and hasattr(self, "pages") and
                not self.pages["settings"].confirm_leave()):
            record_lifecycle("close_cancelled", reason="unsaved_settings")
            event.ignore()
            self._force_quit = False
            return
        # 托盘模式(设置「关闭主窗口时=最小化到托盘」,默认开):
        # 点 X 只隐藏窗口,助手与定时任务继续运行;真正退出走托盘菜单「退出」
        if (not self._quit_after_run and not self._force_quit
                and bool(self.settings.get("close_to_tray", True))):
            event.ignore()
            tray = getattr(self, "_tray", None)
            if (tray is None or not QSystemTrayIcon.isSystemTrayAvailable()
                    or not tray.isVisible()):
                # 图标对象存在/isVisible=True 也不保证系统托盘实际可用。
                # 此时隐藏主窗口会失去入口，保留窗口和正在等待的定时任务。
                self.show_main_window()
                record_lifecycle("close_kept_visible", reason="tray_unavailable")
                self.append_log(
                    "系统托盘图标当前不可用，已保留主窗口，助手与定时任务继续运行。"
                    "可在设置中调整关闭主窗口时的行为。", level="warn")
                return
            self.hide()
            record_lifecycle("hidden_to_tray")
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                try:
                    self._tray.showMessage(
                        "一键长草助手", "已最小化到托盘；右键托盘图标可显示主窗口、"
                        "开始运行或退出。", QSystemTrayIcon.Information, 3000)
                except Exception:
                    pass
            return
        if (self.controller.run_in_progress or self.controller.running):
            if self._quit_after_run:
                event.ignore()
                return
            answer = QMessageBox.question(
                self, "退出确认", "任务仍在运行。退出前会先停止任务并完成清理，确定退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                record_lifecycle("close_cancelled", reason="running_confirmation")
                event.ignore()
                self._force_quit = False   # 取消退出,还原托盘语义
                return
            self._quit_after_run = True
            self._force_quit = True
            self._sched_timer.stop()  # 等待清理期间不再触发定时任务
            self.controller.request_shutdown()
            record_lifecycle("exit_waiting_for_cleanup")
            self.append_log("正在停止任务并清理，完成后自动退出。", level="warn")
            if not self.isVisible():
                self.show_main_window()
            event.ignore()
            return
        if self.controller.preflight_busy:
            self.controller.cancel_preflight()
        # 运行线程已收尾；若桌面恢复仍失败，保留恢复状态供下次启动重试。
        try:
            display_ctrl.restore_if_needed()
        except Exception as exc:
            self.append_log("[警告] 退出时恢复桌面分辨率失败：%s" % exc,
                            level="warn")
        # 退出后不再需要定时唤醒/防睡眠/显示器保持(唤醒计时器随句柄关闭失效)
        power_ctrl.cancel_wake_timer()
        if self._sched_awake_held:
            self._sched_awake_held = False
            power_ctrl.release_awake()
        power_ctrl.release_display()   # 运行中强退时归还(正常路径由 _finish_run 归还)
        # flush 防抖中的保存
        self._window_save_timer.stop()
        self._settings_save_timer.stop()
        self._save_window_state()
        glue.save_settings(self.settings)
        record_lifecycle("close_accepted")
        event.accept()
        # 隐藏到托盘后再 close 不会触发 lastWindowClosed；显式退出须结束事件循环。
        if self._force_quit or self._quit_after_run:
            app = QApplication.instance()
            if app is not None:
                app.quit()

    # ================= 图标 / 标题栏 =================
    def _load_logo_pixmap(self, size=40):
        if not os.path.isfile(APP_ICON_PNG):
            return None
        try:
            pix = QPixmap(APP_ICON_PNG)
            if pix.isNull():
                return None
            return pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
        except Exception:
            return None

    def _apply_window_state(self):
        self.setMinimumSize(MIN_W, MIN_H)
        try:
            self.setWindowIcon(QIcon(APP_ICON_PNG))
        except Exception:
            pass
        self._apply_dark_titlebar()

    def _apply_dark_titlebar(self):
        """用 DWM 把系统标题栏染成与主题一致（Win10 2004+/Win11），失败静默。"""
        if os.name != "nt":
            return
        try:
            import ctypes
            h = self._theme()["bg"].lstrip("#")
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            dark = (0.299 * r + 0.587 * g + 0.114 * b) < 128
            hwnd = int(self.winId())
            value = ctypes.c_int(1 if dark else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    smoke = "--smoke" in argv
    initialize_lifecycle(glue.LOG_DIR, smoke=smoke)
    try:
        job = current_job_info()
        record_lifecycle("launcher_job", in_job=job.in_job,
                         limit_flags=hex(job.limit_flags))
    except Exception as exc:
        record_lifecycle("launcher_job_unknown", error=str(exc))
    if maybe_relaunch_outside_kill_job(
            smoke=smoke, argv=argv[1:],
            log=lambda message: record_lifecycle("launcher_handoff", message=message)):
        record_lifecycle("handoff_process_return")
        return 0
    _set_app_user_model_id()
    settings = glue.load_settings()
    # 槽内异常/stderr 留档:打包版无控制台,这类故障此前完全无迹可查
    _install_error_capture()
    app = QApplication(argv)
    app.aboutToQuit.connect(lambda: record_lifecycle("about_to_quit"))
    # 滚轮防误改:鼠标扫过未点选的下拉/数字/时间控件时不改值,改为滚动页面
    widgets.install_wheel_guard(app)
    # 单实例锁(--smoke 冒烟跳过):受设置 single_instance 控制(默认开)。
    # 已有实例在跑时,连接动作会唤醒它的窗口,本进程直接退出。
    lock_server = None
    if not smoke and bool(settings.get("single_instance", True)):
        lock_server = _single_instance_server()
        if lock_server is None:
            record_lifecycle("single_instance_return")
            return 0
    app.setWindowIcon(QIcon(APP_ICON_PNG))
    win = MainWindow()
    if lock_server is not None:
        def _on_new_connection():
            lock_server.nextPendingConnection()
            win.show_main_window()
        lock_server.newConnection.connect(_on_new_connection)
    if ("--login-startup" in argv and not smoke and win._tray is not None
            and QSystemTrayIcon.isSystemTrayAvailable() and win._tray.isVisible()):
        record_lifecycle("login_startup_to_tray")
    else:
        win.show()
    record_lifecycle("main_window_ready")
    if smoke:
        # 离屏自检:切 6 页 + 灌 3 条日志 + 处理一轮事件后退出
        for name in ("home", "add", "edit", "first_run", "help", "settings"):
            win.go(name)
            app.processEvents()
        win.go("home")
        win.home_page.log_panel.append_lines([
            ("[信息] 冒烟测试行 1", None),
            ("[警告] 冒烟测试行 2", "warn"),
            ("[错误] 冒烟测试行 3", "error"),
        ])
        app.processEvents()
        print("SMOKE OK")
        record_lifecycle("smoke_return", exit_code=0)
        return 0
    QTimer.singleShot(0, lambda: None)
    exit_code = app.exec()
    record_lifecycle("event_loop_return", exit_code=exit_code)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
