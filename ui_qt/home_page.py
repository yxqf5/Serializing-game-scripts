# -*- coding: utf-8 -*-
"""主页:运行中枢主卡 + 队列行式列表 + 日志面板。

2026-09 UI 重设计:顶部「运行中枢」卡(状态大字 + 状态徽标 + 主 CTA + 分段进度),
队列改为单卡内按发丝线分行的行式列表;拖拽排序/开关/并行/编辑删除等运行逻辑与
旧版完全一致。移植自 tkinter 版:build_home(600)/_render_cards(828)/_card_status(925)/
_card(938)/拖拽(1017-1081)/专注模式(722)。
"""
import os
import time

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QCursor, QColor
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

import preset_catalog as pc
import runner_core
from ui_helpers import LogStore

from ui_qt import theme
from ui_qt.log_panel import LogPanel
from ui_qt.widgets import CornerCard, SegBar, Switch, exe_icon, game_tile_color, pill

PARALLEL_TIP = ("并行开关：开启后点「开始运行」时该任务立即与其它任务同时跑。\n"
                "适合 MAA 等模拟器／后台脚本；会抢真实鼠标的脚本（原神、绝区零等）别开。")


class _ElidedLabel(QLabel):
    """按可用宽度省略显示的单行文本(游戏名=尾部省略,路径=中间省略)。

    注意:Ignored 横向策略下布局把显式 min/max 当 0(行内会与相邻控件重叠),
    所以参与同一行布局的名称列必须用 Preferred;只有行尾 stretch 的路径列用 Ignored。
    """

    def __init__(self, text="", elide=Qt.TextElideMode.ElideRight, parent=None,
                 policy=QSizePolicy.Policy.Ignored):
        super().__init__(parent)
        self._full = str(text or "")
        self._elide = elide
        self.setText(self._full)
        # 宽度由布局决定,不受自身文本 sizeHint 反馈影响,避免省略号抖动
        self.setSizePolicy(policy, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)

    def setFullText(self, text):
        self._full = str(text or "")
        self._apply_elide()

    def fullText(self):
        return self._full

    def setElideMode(self, mode):
        self._elide = mode
        self._apply_elide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self):
        fm = self.fontMetrics()
        width = max(0, self.width() - 2)
        if fm.horizontalAdvance(self._full) <= width:
            self.setText(self._full)
        else:
            self.setText(fm.elidedText(self._full, self._elide, width))


class _RowFrame(QFrame):
    """队列行容器:非按钮区域(标签/空白)按住即可拖动排序。"""

    def __init__(self, home, parent=None):
        super().__init__(parent)
        self._home = home

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._home._start_card_drag(self):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._home._drag_active():
            self._home._move_card_drag()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._home._drag_active():
            self._home._finish_card_drag()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class HeroCard(CornerCard):
    """运行中枢:状态大字 + 徽标行 + 主 CTA + 分段进度。"""

    def __init__(self, home):
        super().__init__(home._settings())
        self._home = home
        self._idle_headline = "全部就绪，可以开始"
        self._idle_detail = "勾选要运行的游戏，点右侧按钮开始。"

        h = QHBoxLayout(self)
        h.setContentsMargins(20, 16, 20, 16)
        h.setSpacing(24)

        left = QVBoxLayout()
        left.setSpacing(8)
        self.headline_lbl = QLabel("")
        self.headline_lbl.setFont(theme.font_display(self._settings, 19, True))
        left.addWidget(self.headline_lbl)

        self.badges_host = QWidget()
        # 透明底:避免全局 QWidget 背景色在白色主卡上盖出一条灰带
        self.badges_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.badges_host.setStyleSheet("background: transparent;")
        self.badges_lay = QHBoxLayout(self.badges_host)
        self.badges_lay.setContentsMargins(0, 0, 0, 0)
        self.badges_lay.setSpacing(6)
        left.addWidget(self.badges_host)
        self.detail_lbl = QLabel("")
        self.detail_lbl.setFont(theme.font(self._settings, 9))
        self.detail_lbl.setStyleSheet("color:%s;" % theme.current(self._settings)["sub"])
        self.detail_lbl.setWordWrap(True)
        left.addWidget(self.detail_lbl)
        left.addStretch(1)
        h.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(10)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.start_btn = QPushButton("▶ 开始今日挂机")
        self.start_btn.setProperty("class", "accent")
        self.start_btn.setFont(theme.font_display(self._settings, 13, True))
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.setMinimumHeight(48)
        self.start_btn.setMinimumWidth(188)
        self.start_btn.clicked.connect(lambda: self._home.main.start_run())
        btns.addWidget(self.start_btn)
        self.stop_btn = QPushButton("■ 结束")
        self.stop_btn.setProperty("class", "danger")
        self.stop_btn.setFont(theme.font_display(self._settings, 12, True))
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setMinimumHeight(48)
        self.stop_btn.clicked.connect(self._home.main.stop_run)
        btns.addWidget(self.stop_btn)
        right.addLayout(btns)
        self.segbar = SegBar(self._settings)
        self.segbar.setFixedWidth(280)
        right.addWidget(self.segbar)
        right.addStretch(1)
        h.addLayout(right, 0)

    # ---- 徽标行(refresh_status 调用) ----
    def set_badges(self, badges):
        while self.badges_lay.count():
            item = self.badges_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        for b in badges:
            self.badges_lay.addWidget(b)
        self.badges_lay.addStretch(1)

    def set_idle_summary(self, headline, detail):
        self._idle_headline = headline
        self._idle_detail = detail

    def refresh_fonts(self):
        t = theme.current(self._settings)
        self._refresh_style()
        self.headline_lbl.setFont(theme.font_display(self._settings, 19, True))
        self.detail_lbl.setFont(theme.font(self._settings, 9))
        self.detail_lbl.setStyleSheet("color:%s;" % t["sub"])
        self.start_btn.setFont(theme.font_display(self._settings, 13, True))
        self.stop_btn.setFont(theme.font(self._settings, 12, True))
        self.update()   # 角标颜色随主题

    def update_run(self, snapshot):
        """controller.state_changed → 刷新状态大字/详情/分段进度/按钮。"""
        state = snapshot.get("state", "idle")
        index = int(snapshot.get("index", 0) or 0)
        total = int(snapshot.get("total", 0) or 0)
        name = snapshot.get("name", "")
        message = snapshot.get("message", "") or "就绪"
        parallel_names = snapshot.get("parallel_names") or []
        settings = self._settings
        if state == "preflight":
            headline, detail = "正在运行前检查…", "检查路径、权限和进程占用…"
        elif state in ("running", "stopping"):
            headline = ("%d/%d · %s" % (index, total, name)) if total else (name or "任务运行中")
            detail = message
            if parallel_names:
                detail += " · ⇉ 并行：%s" % "、".join(parallel_names)
        elif state == "finished":
            result = snapshot.get("result")
            incomplete = int(snapshot.get("incomplete_count", 0) or 0)
            unknown = int(snapshot.get("unknown_count", 0) or 0)
            if result == "partial":
                if incomplete and unknown:
                    headline = "本轮有任务未完成或未确认"
                elif incomplete:
                    headline = "本轮有任务未完成"
                elif unknown:
                    headline = "本轮有任务未确认"
                else:
                    headline = "本轮未全部确认完成"
            else:
                headline = {"cleanup_failed": "进程清理异常",
                            "failed": "本轮结束 · 有任务未成功",
                            "stopped": "已停止本轮运行",
                            "timeout": "已达时长上限 · 本轮强制结束",
                            "completed": "本轮全部完成"}.get(result, "本轮任务已结束")
            detail = message
        else:
            headline, detail = self._idle_headline, self._idle_detail
        self.headline_lbl.setText(headline)
        self.detail_lbl.setText(detail)
        self.segbar.update_state(index, total, state)
        busy = state in ("preflight", "running", "stopping")
        self.start_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(state == "running")
        self.start_btn.setText("▶ 运行中…" if busy else "▶ 开始今日挂机")


class HomePage(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self._cards = []              # 行引用列表(与显示顺序一致)
        self._path_cache = {}         # _path_exists 的 TTL 缓存 {path: (ok, monotonic)}
        self._drag_from = None        # 拖拽中的行下标(None=未拖拽)
        self._drag_widget = None      # 拖拽起始行(防止中途重建后误判)
        self._placeholder = None
        self._log_focus_mode = False  # 专注模式(隐藏队列区)
        self._restore_retries = 0

        # splitter 比例:拖动过则记忆占比;没有记录(首次)时按队列内容自适应
        saved = (getattr(main, "settings", None) or {}).get("home_log_ratio")
        try:
            self._home_log_ratio = min(0.72, max(0.25, float(saved)))
        except (TypeError, ValueError):
            self._home_log_ratio = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.queue_pane = self._build_queue_pane()
        self.queue_pane.setMinimumHeight(240)
        self.log_panel = LogPanel(main, self._get_log_store())
        self.log_panel.setMinimumHeight(190)
        self.splitter.addWidget(self.queue_pane)
        self.splitter.addWidget(self.log_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.splitterMoved.connect(self._on_splitter_moved)
        self.log_panel.focus_requested.connect(self.set_log_focus)
        root.addWidget(self.splitter)

        # 运行状态 → 主卡(控制器在主窗口里先于主页创建)
        try:
            self.main.controller.state_changed.connect(
                lambda snap: self.hero.update_run(snap))
        except Exception:
            pass

        self.refresh_cards()

    def _get_log_store(self):
        """主窗口持有 LogStore;测试等场景下 main 没有时就地补一个。"""
        store = getattr(self.main, "log_store", None)
        if store is None:
            store = LogStore(10000)
            try:
                self.main.log_store = store
            except Exception:
                pass
        return store

    # ================= 主题 / 状态 =================
    def _settings(self) -> dict:
        return getattr(self.main, "settings", None) or {}

    def _theme(self) -> dict:
        return theme.current(self._settings())

    def _busy(self) -> bool:
        ctrl = getattr(self.main, "controller", None)
        if ctrl is None:
            return False
        return bool(getattr(ctrl, "run_in_progress", False)
                    or getattr(ctrl, "running", False)
                    or getattr(ctrl, "preflight_busy", False))

    def _save_settings_soon(self):
        save = getattr(self.main, "save_settings_soon", None)
        if callable(save):
            save()

    # ================= 界面构建 =================
    def _build_queue_pane(self):
        """队列区:标题行 + 运行中枢卡 + 队列卡滚动区。"""
        settings = self._settings()
        t = self._theme()
        pane = QWidget()
        pane.setObjectName("glassPane")   # 玻璃主题:透明
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(18, 10, 18, 6)
        lay.setSpacing(10)

        # ---- 标题行 ----
        head = QWidget()
        head.setObjectName("glassHead")   # 玻璃主题:透明
        hl = QHBoxLayout(head)
        hl.setContentsMargins(4, 0, 4, 0)
        hl.setSpacing(8)
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        self._title_lbl = QLabel("游戏队列")
        self._title_lbl.setFont(theme.font_display(settings, 21, True))
        title_box.addWidget(self._title_lbl)
        self._desc_lbl = QLabel("勾选要运行的游戏，同一时间只跑一个，跑完自动切换下一个。")
        self._desc_lbl.setFont(theme.font(settings, 9))
        self._desc_lbl.setStyleSheet("color:%s;" % t["sub"])
        title_box.addWidget(self._desc_lbl)
        hl.addLayout(title_box)
        hl.addStretch(1)
        self._toggle_all_btn = QPushButton("全选")
        self._toggle_all_btn.setFont(theme.font(settings, 9))
        self._toggle_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_all_btn.setToolTip("一键勾选 / 取消全部游戏")
        self._toggle_all_btn.clicked.connect(self._on_toggle_all_clicked)
        hl.addWidget(self._toggle_all_btn)
        self._refresh_btn = QPushButton("↻ 刷新")
        self._refresh_btn.setFont(theme.font(settings, 9))
        self._refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_btn.clicked.connect(lambda: self.main.reload_and_render())
        hl.addWidget(self._refresh_btn)
        self._add_btn = QPushButton("＋ 添加游戏")
        self._add_btn.setProperty("class", "accent")
        self._add_btn.setFont(theme.font(settings, 9, True))
        self._add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_btn.clicked.connect(lambda: self.main.add_plugin())
        hl.addWidget(self._add_btn)
        lay.addWidget(head)

        # ---- 运行中枢主卡 ----
        self.hero = HeroCard(self)
        # 投影:玻璃主题用 rdev 式大软投影(浮起感),其余主题极轻层次
        self.hero_shadow = QGraphicsDropShadowEffect(self)
        self.hero.setGraphicsEffect(self.hero_shadow)
        self._apply_hero_shadow()
        lay.addWidget(self.hero)

        # ---- 队列卡滚动区 ----
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        container.setObjectName("glassScroll")   # 玻璃主题:透明
        body_l = QVBoxLayout(container)
        body_l.setContentsMargins(0, 0, 0, 4)
        body_l.setSpacing(0)
        self._body_lay = body_l
        from ui_qt.glass import ContentCard
        self._queue_card = ContentCard(self._settings())
        self._queue_card.setObjectName("queueCard")
        self._queue_shadow = QGraphicsDropShadowEffect(self)
        self._queue_card.setGraphicsEffect(self._queue_shadow)
        self._cards_layout = QVBoxLayout(self._queue_card)
        self._cards_layout.setContentsMargins(0, 0, 0, 0)
        self._cards_layout.setSpacing(0)
        self._cards_layout.addStretch(1)   # 行顶部对齐;拖拽 insertWidget 按 0..n-1 插
        body_l.addWidget(self._queue_card)
        body_l.addStretch(1)
        self._scroll.setWidget(container)
        lay.addWidget(self._scroll, 1)
        return pane

    # ================= 状态汇总 → 主卡徽标 =================
    def _apply_hero_shadow(self):
        """投影随主题:玻璃=rdev 式大软投影(0 12 40 rgba(0,0,0,.25)),其余极轻。"""
        t = theme.current(self._settings())
        if t.get("wallpaper"):
            self.hero_shadow.setBlurRadius(32)
            self.hero_shadow.setOffset(0, 8)
            self.hero_shadow.setColor(QColor(44, 68, 102, 39))
        else:
            self.hero_shadow.setBlurRadius(14)
            self.hero_shadow.setOffset(0, 2)
            self.hero_shadow.setColor(QColor(0, 0, 0, 38))
        qs = getattr(self, "_queue_shadow", None)
        if qs is not None:
            if t.get("wallpaper"):
                qs.setBlurRadius(26)
                qs.setOffset(0, 5)
                qs.setColor(QColor(44, 68, 102, 27))
            else:
                qs.setBlurRadius(14)
                qs.setOffset(0, 2)
                qs.setColor(QColor(0, 0, 0, 38))

    def refresh_status(self) -> None:
        """汇总勾选任务的自检状态,渲染为主卡徽标行(旧 _refresh_home_status)。"""
        settings = self._settings()
        hero = self.hero
        hero.refresh_fonts()

        active = [p for p in (self.main.plugins or []) if p.get("enabled", True)]
        total = len(active)
        ok_ct = bad_ct = pending_ct = 0
        bad_names, pending_names = [], []
        for p in active:
            launcher = p.get("launcher", "")
            if launcher and self._path_exists(launcher):
                ok_ct += 1
            else:
                bad_ct += 1
                bad_names.append(p.get("name", "?"))
            if pc.pending_checklist_count(p):
                pending_ct += 1
                pending_names.append(p.get("name", "?"))

        admin_ok = bool(runner_core.is_admin())
        badges = []
        if total == 0:
            badges.append(pill("尚未勾选任何游戏（行左侧开关切换）", settings,
                               "warn", "warn_soft", dot_key="warn"))
        else:
            if ok_ct:
                badges.append(pill("%d 就绪" % ok_ct, settings,
                                   "ok", "ok_soft", dot_key="ok"))
            if pending_ct:
                tip = "待办未确认：" + "、".join(pending_names)
                b = pill("%d 待办" % pending_ct, settings,
                         "warn", "warn_soft", dot_key="warn")
                b.setToolTip(tip)
                badges.append(b)
            if bad_ct:
                tip = "路径缺失：" + "、".join(bad_names)
                b = pill("%d 路径无效" % bad_ct, settings,
                         "err", "err_soft", dot_key="err")
                b.setToolTip(tip)
                badges.append(b)
        sched_next = getattr(self.main, "_sched_next", None)
        if sched_next is not None:
            badges.append(pill("下次定时 %s" % sched_next.strftime("%m-%d %H:%M"),
                               settings, "fg", "info_soft", dot_color="#F4D35E", mono=True))
        if not admin_ok:
            b = pill("非管理员模式", settings, "warn", "warn_soft", dot_key="warn")
            b.setToolTip("部分脚本（需要写游戏目录/模拟器 ADB）可能启动失败")
            badges.append(b)
        hero.set_badges(badges)

        # 空闲态大字与详情
        if total == 0:
            headline = "还没有可运行的游戏"
            detail = "点右上角「＋ 添加游戏」或打开「部署向导」开始配置。"
        elif bad_ct or pending_ct:
            headline = "还差一点，先处理黄色/红色标记的游戏"
            detail = "点对应行的「编辑」处理后，再点右侧按钮开始挂机。"
        else:
            headline = "全部就绪，可以开始"
            detail = "点「开始今日挂机」后按顺序逐个运行，跑完自动切换下一个。"
        hero.set_idle_summary(headline, detail)
        if not hero.start_btn.isEnabled():
            return   # 运行中:大字由 update_run 控制,不要覆盖
        hero.headline_lbl.setText(headline)
        hero.detail_lbl.setText(detail)

    # ================= 队列行 =================
    def refresh_cards(self) -> None:
        """全量重建队列行(旧 _render_cards),保留滚动位置。"""
        settings = self._settings()
        self._apply_hero_shadow()
        self._title_lbl.setFont(theme.font_display(settings, 21, True))
        self._desc_lbl.setFont(theme.font(settings, 9))
        self._desc_lbl.setStyleSheet("color:%s;" % self._theme()["sub"])
        self._toggle_all_btn.setFont(theme.font(settings, 9))
        self._refresh_btn.setFont(theme.font(settings, 9))
        self._add_btn.setFont(theme.font(settings, 9, True))

        scroll_val = self._scroll.verticalScrollBar().value()
        for refs in self._cards:
            self._cards_layout.removeWidget(refs["widget"])
            refs["widget"].deleteLater()
        self._cards = []
        if self._placeholder is not None:
            self._placeholder.deleteLater()
            self._placeholder = None

        if not self.main.plugins:
            self._queue_card.setVisible(False)
            placeholder = QLabel("还没有任何游戏，点击「＋ 添加游戏」开始。")
            placeholder.setFont(theme.font(settings, 11))
            placeholder.setStyleSheet("color:%s;" % self._theme()["sub"])
            placeholder.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            self._placeholder = placeholder
            self._body_lay.insertWidget(0, placeholder)
        else:
            self._queue_card.setVisible(True)
            for idx, p in enumerate(self.main.plugins):
                self._card(idx, p)

        self._scroll.verticalScrollBar().setValue(scroll_val)
        self.refresh_status()
        self.refresh_controls()

    def _path_exists(self, path, ttl=3.0):
        """带短 TTL 缓存的存在性探测,勾选/刷新时不再每次都读盘。"""
        if not path:
            return False
        now = time.monotonic()
        hit = self._path_cache.get(path)
        if hit and now - hit[1] < ttl:
            return hit[0]
        ok = os.path.exists(path)
        self._path_cache[path] = (ok, now)
        return ok

    def _card_status(self, p):
        """行状态徽标(文字/颜色键)——旧 _card_status。"""
        ok = self._path_exists(p.get("launcher", ""))
        pending = pc.pending_checklist_count(p)
        if not ok:
            return "路径无效", "err", "err_soft", "err"
        if pending:
            return "%d 项待办" % pending, "warn", "warn_soft", "warn"
        return "就绪", "ok", "ok_soft", "ok"

    def _card(self, idx, p):
        """单行游戏队列(旧 _card):拖拽手柄/序号/名称/状态/路径 + 开关/并行/排序/编辑/删除。"""
        settings = self._settings()
        t = self._theme()
        enabled = bool(p.get("enabled", True))
        row = _RowFrame(self)
        row.setObjectName("queueRow")
        row.setStyleSheet(self._row_qss(t["line"], last=False))

        outer = QHBoxLayout(row)
        outer.setContentsMargins(14, 11, 12, 11)
        outer.setSpacing(8)

        # 拖动手柄(视觉提示;实际整行非按钮区均可拖动)
        handle = QLabel("≡")
        handle.setFont(theme.mono_font(settings, 14))
        handle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        handle.setFixedWidth(22)
        handle.setStyleSheet("color:%s;background:transparent;" % t["sub"])
        handle.setCursor(Qt.CursorShape.SizeAllCursor)
        outer.addWidget(handle)

        # 序号(展示字体:Space Grotesk 几何数字)
        index_lbl = QLabel("%02d" % (idx + 1))
        index_lbl.setFont(theme.font_display(settings, 10))
        index_lbl.setFixedWidth(22)
        index_lbl.setStyleSheet("color:%s;background:transparent;" % t["sub"])
        outer.addWidget(index_lbl)

        # 游戏头像:优先助手 exe 内嵌图标(真实识别度),取不到回退首字色块
        launcher = p.get("launcher", "")
        exe_ic = exe_icon(launcher)
        tile_r = t.get("radius", 2)   # 34px 磁贴,圆角跟随主题(玻璃主题=大圆角)
        if exe_ic is not None:
            tile = QLabel()
            tile.setObjectName("gameTile")
            tile.setFixedSize(34, 34)
            tile.setPixmap(exe_ic.pixmap(32, 32))
            tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tile.setStyleSheet("background:%s; border-radius:%spx;" % (t["card"], tile_r))
        else:
            tile = QFrame()
            tile.setObjectName("gameTile")
            tile.setFixedSize(34, 34)
            tile.setStyleSheet("QFrame#gameTile { background:%s; border-radius:%spx; }"
                               % (game_tile_color(p.get("name", "未命名")), tile_r))
            tv = QVBoxLayout(tile)
            tv.setContentsMargins(0, 0, 0, 0)
            tile_lbl = QLabel((p.get("name", "未命名") or "?")[:1])
            tile_lbl.setFont(theme.font(settings, 14, True))
            tile_lbl.setStyleSheet("color:#FFFFFF;background:transparent;")
            tile_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tv.addWidget(tile_lbl)
        outer.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)

        # 名称 + 状态徽标(同一行,名称可省略;Preferred 策略避免 Ignored 布局塌缩)
        name_lbl = _ElidedLabel(p.get("name", "未命名"), Qt.TextElideMode.ElideRight,
                                policy=QSizePolicy.Policy.Preferred)
        name_lbl.setFont(theme.font_display(settings, 12, True))
        name_lbl.setStyleSheet("color:%s;background:transparent;"
                               % (t["fg"] if enabled else t["sub"]))
        name_lbl.setMinimumWidth(110)
        name_lbl.setMaximumWidth(300)
        name_lbl.setToolTip(p.get("name", "未命名"))
        outer.addWidget(name_lbl, 1)

        status_text, fg_key, soft_key, dot_key = self._card_status(p)
        status_pill = pill(status_text, settings, fg_key, soft_key, dot_key=dot_key)
        if not enabled:
            status_pill.setStyleSheet(
                "QLabel { background:transparent; color:%s; border-radius:9px; padding:2px 9px; }"
                % t["sub"])
        outer.addWidget(status_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        # 并行徽标
        par = QPushButton("⇉ 并行")
        par.setFont(theme.font(settings, 9))
        par.setCursor(Qt.CursorShape.PointingHandCursor)
        par.setToolTip(PARALLEL_TIP)
        self._style_parallel(par, bool(p.get("parallel")))
        par.clicked.connect(lambda _=False, pl=p: self._on_parallel_clicked(pl))
        outer.addWidget(par, 0, Qt.AlignmentFlag.AlignVCenter)

        # 启动器路径(中间省略)
        launcher = p.get("launcher", "")
        path_lbl = _ElidedLabel(launcher or "（未设置）", Qt.TextElideMode.ElideMiddle)
        path_lbl.setFont(theme.mono_font(settings, 9))
        path_lbl.setStyleSheet("color:%s;background:transparent;" % t["sub"])
        path_lbl.setToolTip(launcher or "尚未设置启动器路径")
        outer.addWidget(path_lbl, 1)

        # 右侧:开关 + 排序/编辑/删除
        sw = Switch(settings, checked=enabled)
        sw.setToolTip("开启后才会参与「开始运行」的队列")
        sw.toggled.connect(lambda _=False, pl=p: self._on_enable_clicked(pl))
        outer.addWidget(sw)
        outer.addSpacing(4)

        up = self._icon_btn("▲")
        up.clicked.connect(lambda _=False, pl=p: self.main.move_plugin(pl, -1))
        outer.addWidget(up)
        down = self._icon_btn("▼")
        down.clicked.connect(lambda _=False, pl=p: self.main.move_plugin(pl, +1))
        outer.addWidget(down)
        edit = QPushButton("编辑")
        edit.setProperty("class", "ghost")
        edit.setFont(theme.font(settings, 9))
        edit.setCursor(Qt.CursorShape.PointingHandCursor)
        edit.clicked.connect(lambda _=False, pl=p: self.main.open_edit(pl))
        outer.addWidget(edit)
        delete = self._icon_btn("✕")
        delete.clicked.connect(lambda _=False, pl=p: self.main.delete_plugin(pl))
        outer.addWidget(delete)

        self._cards.append({
            "plugin": p, "widget": row, "switch": sw, "pos": idx,
            "name": name_lbl, "index_lbl": index_lbl, "full_name": p.get("name", "未命名"),
            "path": path_lbl, "full_path": launcher, "tile": tile,
            "parallel_btn": par, "handle": handle,
            "controls": [par, sw, up, down, edit, delete],
        })
        # stretch 占布局末位,行按当前张数插入其前
        self._cards_layout.insertWidget(len(self._cards) - 1, row)
        self._restyle_row_borders()

    def _row_qss(self, border_color, last=False):
        t = self._theme()
        if last:
            return "#queueRow { background: transparent; }"
        return "#queueRow { background: transparent; border-bottom: 1px solid %s; }" % t["line"]

    def _restyle_row_borders(self):
        """行间发丝线:最后一行不带 border-bottom(拖拽/增删后调用)。"""
        t = self._theme()
        n = len(self._cards)
        for i, refs in enumerate(self._cards):
            refs["widget"].setStyleSheet(self._row_qss(t["line"], last=(i == n - 1)))

    def _icon_btn(self, text):
        b = QPushButton(text)
        b.setProperty("class", "ghost")
        b.setFont(theme.font(self._settings(), 9))
        b.setFixedWidth(28)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        return b

    def _style_parallel(self, btn, on):
        """⇉ 并行徽标按钮:开启=info 软底高亮,关闭=描边弱化。"""
        t = self._theme()
        if on:
            btn.setStyleSheet(
                "QPushButton { background:%s; color:%s; border:1px solid %s;"
                "border-radius:9px; padding:2px 10px; }"
                % (t["info_soft"], t["info"], t["line"]))
        else:
            btn.setStyleSheet(
                "QPushButton { background:transparent; color:%s; border:1px solid %s;"
                "border-radius:9px; padding:2px 10px; }"
                % (t["sub"], t["line"]))

    def _on_enable_clicked(self, p):
        """启用开关 → main.toggle;状态确实变化时重建行同步文字。"""
        before = bool(p.get("enabled", True))
        self.main.toggle(p)
        if bool(p.get("enabled", True)) != before:
            self.refresh_cards()

    def _on_parallel_clicked(self, p):
        """⇉ 并行开关 → main.toggle_parallel;成功后重建行同步状态。"""
        before = bool(p.get("parallel", False))
        self.main.toggle_parallel(p)
        if bool(p.get("parallel", False)) != before:
            self.refresh_cards()

    def refresh_controls(self) -> None:
        """运行中禁用行内操作。"""
        busy = self._busy()
        t = self._theme()
        for refs in self._cards:
            for ctl in refs.get("controls", []):
                ctl.setEnabled(not busy)
            handle = refs.get("handle")
            handle.setCursor(Qt.CursorShape.ArrowCursor if busy
                             else Qt.CursorShape.SizeAllCursor)
            handle.setStyleSheet("color:%s;background:transparent;"
                                 % (t["line"] if busy else t["sub"]))
        self._update_toggle_all()

    # ================= 全选 / 全部取消 =================
    def _all_enabled(self) -> bool:
        plugins = self.main.plugins or []
        return bool(plugins) and all(bool(p.get("enabled", True)) for p in plugins)

    def _update_toggle_all(self) -> None:
        """按钮文案随状态:有未勾选→「全选」;全部已勾→「全部取消」;无游戏/运行中禁用。"""
        plugins = self.main.plugins or []
        if not plugins:
            self._toggle_all_btn.setText("全选")
            self._toggle_all_btn.setEnabled(False)
            return
        self._toggle_all_btn.setText("全部取消" if self._all_enabled() else "全选")
        self._toggle_all_btn.setEnabled(not self._busy())

    def _on_toggle_all_clicked(self) -> None:
        if self._busy() or not self.main.plugins:
            return
        self.main.set_all_plugins_enabled(not self._all_enabled())
        self.refresh_cards()

    # ================= 行拖拽排序 =================
    def _start_card_drag(self, row) -> bool:
        if self._busy() or not self._cards:
            return False
        idx = next((i for i, refs in enumerate(self._cards)
                    if refs["widget"] is row), -1)
        if idx < 0:
            return False
        self._drag_from = idx
        self._drag_widget = row
        t = self._theme()
        row.setStyleSheet("#queueRow { background:%s; border-bottom:1px solid %s; }"
                          % (t["hover_bg"], t["accent"]))
        return True

    def _drag_active(self) -> bool:
        return self._drag_from is not None

    def _move_card_drag(self):
        """拖拽中按全局 Y 坐标命中测试,实时换位。"""
        if self._drag_from is None or not self._cards:
            return
        if not (0 <= self._drag_from < len(self._cards)):
            self._drag_from = None
            return
        y = QCursor.pos().y()
        cards = self._cards
        dragged = cards[self._drag_from]["widget"]
        first, last = cards[0]["widget"], cards[-1]["widget"]
        first_top = first.mapToGlobal(QPoint(0, 0)).y()
        last_top = last.mapToGlobal(QPoint(0, 0)).y()
        if y < first_top:                                   # 拖到列表上方 → 置顶
            self._drag_card_to(self._drag_from, 0)
            return
        if y >= last_top + last.height():                   # 拖到列表下方 → 沉底
            if self._drag_from != len(cards) - 1:
                self._drag_card_to(self._drag_from, len(cards) - 1)
            return
        for i, refs in enumerate(cards):
            w = refs["widget"]
            top, height = w.mapToGlobal(QPoint(0, 0)).y(), w.height()
            if top - 3 <= y < top + height + 3:
                if w is dragged:
                    return
                # 上半 → 插到它前面,下半 → 插到它后面(防抖逻辑照旧)
                self._drag_card_to(self._drag_from, i if y < top + height / 2 else i + 1)
                return

    def _drag_card_to(self, from_idx, to_idx):
        """拖拽中把行挪到新位置:只移动这一行的布局位置,不重建、不落盘。"""
        n = len(self._cards)
        if not (0 <= from_idx < n):
            return
        to_idx = max(0, min(to_idx, n - 1))
        if to_idx == from_idx:
            return
        refs = self._cards.pop(from_idx)
        self._cards.insert(to_idx, refs)
        self._cards_layout.removeWidget(refs["widget"])
        self._cards_layout.insertWidget(to_idx, refs["widget"])
        self._drag_from = to_idx
        self._renumber_cards()
        self._restyle_row_borders()

    def _renumber_cards(self):
        """换位后就地刷新行上的序号(01、02…),不重建行。"""
        for pos, refs in enumerate(self._cards):
            refs["pos"] = pos
            refs["index_lbl"].setText("%02d" % (pos + 1))

    def _finish_card_drag(self):
        """松手:清高亮,把最终位置交给 main.reorder_plugin 落盘。"""
        if self._drag_from is None:
            return
        from_idx = self._drag_from
        self._drag_from = None
        self._restyle_row_borders()
        if not (0 <= from_idx < len(self._cards)):
            return
        refs = self._cards[from_idx]
        if refs["widget"] is not self._drag_widget or self._busy():
            # 中途行被重建/开始运行等异常:放弃本次拖拽,恢复真实顺序
            self.refresh_cards()
            return
        self.main.reorder_plugin(refs["plugin"], refs["pos"])

    # ================= Splitter 比例 / 专注模式 =================
    def showEvent(self, event):
        super().showEvent(event)
        self._restore_retries = 0
        QTimer.singleShot(0, self._restore_splitter)

    def _restore_splitter(self):
        """恢复上下比例:有记忆按占比;首次打开按队列内容高度自适应。"""
        if self._log_focus_mode:
            return
        total = sum(self.splitter.sizes())
        if total <= 1:
            # 布局尚未完成,稍后重试
            if self._restore_retries < 20:
                self._restore_retries += 1
                QTimer.singleShot(50, self._restore_splitter)
            return
        if self._home_log_ratio is None:
            qh = self.queue_pane.sizeHint().height()
            qh = max(self.queue_pane.minimumSizeHint().height(),
                     min(qh, int(total * 0.68), total - self.log_panel.minimumHeight()))
            self.splitter.setSizes([qh, total - qh])
            return
        log_h = int(round(total * self._home_log_ratio))
        self.splitter.setSizes([total - log_h, log_h])

    def _save_home_ratio(self):
        """把当前上下比例写回 settings。"""
        if self._log_focus_mode:
            return
        sizes = self.splitter.sizes()
        total = sum(sizes)
        if total <= 1:
            return
        ratio = min(0.72, max(0.25, sizes[1] / float(total)))
        self._home_log_ratio = ratio
        self.main.settings["home_log_ratio"] = round(ratio, 3)
        self._save_settings_soon()

    def _on_splitter_moved(self, pos, index):
        self._save_home_ratio()

    def set_log_focus(self, on: bool) -> None:
        """专注模式 = 隐藏/恢复队列区。"""
        on = bool(on)
        if on != self._log_focus_mode:
            self._log_focus_mode = on
            if on:
                self._save_home_ratio()          # 进入前先保存当前比例
                self.queue_pane.setVisible(False)
            else:
                self.queue_pane.setVisible(True)
                self._restore_retries = 0
                QTimer.singleShot(0, self._restore_splitter)
        try:
            self.log_panel.set_focus_mode(on)
            if on:
                self.log_panel.text_edit.setFocus()
        except Exception:
            pass
