# -*- coding: utf-8 -*-
"""日志面板:运行日志展示/着色 + 工具栏(跟随/复制/清空/导出/历史/专注)。

移植自 tkinter 版:_build_log_panel(650)/_render_log_store(2931)/_insert_log_batch(2946)/
_on_log_scroll(2976)/_update_log_toolbar(3000)/_flush_log_count(3013)/_copy_log(3020)/
_clear_log(3032)/_export_log(3041)/_open_log_dir(3144)/_import_log(3151)/
_show_log_viewer(3176)。
"""
import datetime
import os

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QGuiApplication, QTextCharFormat, QTextCursor, QTextOption,
)
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
    QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout,
    QWidget,
)

from ui_helpers import group_tagged_lines

import log_saver
import ui_qt.core_glue as glue
from ui_qt import theme

# 日志标签 → 主题配色键(照旧版 tag_configure)
_TAG_COLOR_KEYS = {
    "log_err": "err",
    "log_warn": "warn",
    "log_gold": "log_gold",
    "log_blue": "log_blue",
    "log_ok": "ok",
}


class LogPanel(QWidget):
    """主页下半部的日志面板。log_store 由主窗口创建并维护(全量可导出)。"""

    focus_requested = Signal(bool)   # 请求切换专注模式(True=进入)

    def __init__(self, main, log_store):
        super().__init__()
        self.main = main
        self.log_store = log_store
        self._log_follow = True       # 跟随最新(滚到底)
        self._focus_mode = False      # 专注模式状态(按钮文案)
        self._inserting = False       # 程序化插入期间不改跟随态(旧 _log_inserting)

        t = self._theme()
        settings = self._settings()

        # 日志随主题协调：玻璃主题使用明亮内容层，其余主题沿用终端配色。
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 0, 18, 8)
        root.setSpacing(0)

        console = QFrame()
        self._console = console
        console.setObjectName("logConsole")
        console.setStyleSheet(
            "QFrame#logConsole { background:%s; border:1px solid %s; }"
            % (t["log_bg"], t["log_line"]))
        root.addWidget(console, 1)

        cv = QVBoxLayout(console)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)

        # ---- 工具栏(顺序照旧:跟随/复制/清空/导出/目录/导入/专注) ----
        head = QWidget()
        self._head = head
        head.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        head.setStyleSheet("background:%s; border-bottom:1px solid %s;"
                           % (t["log_bar"], t["log_line"]))
        hl = QHBoxLayout(head)
        hl.setContentsMargins(14, 7, 10, 7)
        hl.setSpacing(8)
        self.log_tag_lbl = QLabel("RUN LOG")
        self.log_tag_lbl.setFont(theme.font_display(settings, 9, tracking=1.5))
        self.log_tag_lbl.setStyleSheet("color:%s;background:transparent;" % t["log_accent"])
        hl.addWidget(self.log_tag_lbl)
        self.log_title_lbl = QLabel("运行日志")
        self.log_title_lbl.setFont(theme.font(settings, 12, True))
        self.log_title_lbl.setStyleSheet("color:%s;background:transparent;" % t["log_fg"])
        hl.addWidget(self.log_title_lbl)
        self.log_save_lbl = QLabel("自动保存 logs\\YYYY-MM-DD.md")
        self.log_save_lbl.setFont(theme.mono_font(settings, 9))
        self.log_save_lbl.setStyleSheet("color:%s;background:transparent;" % t["log_sub"])
        # 窗口变窄时优先收缩/裁剪标签,而不是把右侧按钮挤出可视区
        self.log_save_lbl.setMinimumWidth(0)
        self.log_save_lbl.setSizePolicy(QSizePolicy.Policy.Ignored,
                                        QSizePolicy.Policy.Preferred)
        hl.addWidget(self.log_save_lbl)
        self.log_count_lbl = QLabel("")
        self.log_count_lbl.setFont(theme.mono_font(settings, 9))
        self.log_count_lbl.setStyleSheet("color:%s;background:transparent;" % t["log_sub"])
        self.log_count_lbl.setMinimumWidth(0)
        self.log_count_lbl.setSizePolicy(QSizePolicy.Policy.Ignored,
                                         QSizePolicy.Policy.Preferred)
        self.log_count_lbl.setToolTip(
            "界面最多保留最近 %d 行；复制/导出的是全量日志。" % glue.LOG_VIEW_LINES)
        hl.addWidget(self.log_count_lbl)
        hl.addStretch(1)

        self.log_follow_btn = QPushButton("● 跟随最新")
        self.log_follow_btn.setFont(theme.font(settings, 9))
        self.log_follow_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.log_follow_btn.clicked.connect(self._resume_log_follow)
        hl.addWidget(self.log_follow_btn)

        self._copy_btn = self._tool_button("复制", self._copy_log)
        hl.addWidget(self._copy_btn)
        self._clear_btn = self._tool_button("清空", self._clear_log)
        hl.addWidget(self._clear_btn)
        self._export_btn = self._tool_button("导出", self._export_log)
        hl.addWidget(self._export_btn)
        self._history_btn = self._tool_button("历史", self._open_log_history)
        hl.addWidget(self._history_btn)

        # 与其他工具按钮一致走幽灵样式(此前是裸 QPushButton,在深色终端头上
        # 显示为突兀的系统浅色样式)
        self.log_focus_btn = self._tool_button(
            "□ 专注", lambda: self.focus_requested.emit(not self._focus_mode))
        self.log_focus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        hl.addWidget(self.log_focus_btn)
        self._toolbar_btns = [
            self.log_follow_btn, self._copy_btn, self._clear_btn,
            self._export_btn, self._history_btn, self.log_focus_btn,
        ]
        cv.addWidget(head)

        # ---- 日志正文:只读、自动折行、600 行上限 ----
        self.text_edit = QPlainTextEdit()
        self.text_edit.setObjectName("logview")
        self.text_edit.setReadOnly(True)
        self.text_edit.setFont(theme.font(settings, 10))
        self.text_edit.setMaximumBlockCount(glue.LOG_VIEW_LINES)
        self.text_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.text_edit.setWordWrapMode(QTextOption.WrapMode.WordWrap)  # 按词折行(旧 wrap="word")
        self.text_edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        cv.addWidget(self.text_edit, 1)

        # 滚动 → 跟随态(移植 _on_log_scroll 语义)
        sb = self.text_edit.verticalScrollBar()
        sb.rangeChanged.connect(self._on_log_range_changed)
        sb.valueChanged.connect(self._on_log_value_changed)

        # 行数标签 200ms 节流(旧 _update_log_toolbar/_flush_log_count)
        self._count_timer = QTimer(self)
        self._count_timer.setSingleShot(True)
        self._count_timer.setInterval(200)
        self._count_timer.timeout.connect(self._flush_log_count)

        self.render_store()

    # ================= 主题 / 设置 =================
    def _settings(self) -> dict:
        return getattr(self.main, "settings", None) or {}

    def _theme(self) -> dict:
        # 走 theme.current:旧主题名(橙黑等)经 LEGACY_THEME_MAP 迁移,与全局一致
        return theme.current(self._settings())

    def _dark_ghost_qss(self):
        """工具栏按钮:深色终端头上的幽灵按钮(不随明暗主题反转)。"""
        t = self._theme()
        return ("QPushButton { background:transparent; color:%s; border:none; padding:3px 8px; }"
                "QPushButton:hover { color:%s; background:transparent; }"
                % (t["log_sub"], t["log_fg"]))

    def _tool_button(self, text, slot):
        btn = QPushButton(text)
        btn.setFont(theme.font(self._settings(), 9))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(self._dark_ghost_qss())
        btn.clicked.connect(slot)
        return btn

    def _build_formats(self) -> dict:
        """当前主题的着色字符格式表。"""
        t = self._theme()
        formats = {}
        for tag, key in _TAG_COLOR_KEYS.items():
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(t[key]))
            formats[tag] = fmt
        return formats

    # ================= 展示 =================
    def append_lines(self, lines) -> None:
        """批量追加日志(分组着色插入,超 600 行由 maximumBlockCount 自动裁剪)。"""
        if not lines:
            self._update_log_toolbar()
            return
        formats = self._build_formats()
        self._inserting = True
        cursor = self.text_edit.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        for tag, payload in group_tagged_lines(lines, glue.log_tag_for):
            fmt = formats.get(tag)
            if fmt is not None:
                cursor.insertText(payload, fmt)
            else:
                cursor.insertText(payload)
        self._inserting = False
        if self._log_follow:
            self._scroll_to_bottom()
        self._update_log_toolbar()

    def render_store(self) -> None:
        """清屏后重插 log_store 尾部 LOG_VIEW_LINES 行(主题切换/开跑前清屏用)。"""
        self.text_edit.setFont(theme.font(self._settings(), 10))
        self._inserting = True
        self.text_edit.clear()
        view = self.log_store.lines[-glue.LOG_VIEW_LINES:]
        formats = self._build_formats()
        cursor = self.text_edit.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        for tag, payload in group_tagged_lines(view, glue.log_tag_for):
            fmt = formats.get(tag)
            if fmt is not None:
                cursor.insertText(payload, fmt)
            else:
                cursor.insertText(payload)
        self._inserting = False
        if self._log_follow:
            self._scroll_to_bottom()
        self._update_log_toolbar()
        self._flush_log_count()

    # ================= 滚动 / 跟随 =================
    def _scroll_to_bottom(self):
        sb = self.text_edit.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_log_range_changed(self, minimum, maximum):
        """文档增高时若处于跟随态则自动滚底(旧 rangeChanged→see(end))。"""
        if self._log_follow and not self._inserting:
            self._scroll_to_bottom()

    def _on_log_value_changed(self, value):
        """用户滚动:是否仍在底部决定跟随态(旧 _on_log_scroll: last>=0.999)。"""
        if self._inserting:
            return
        sb = self.text_edit.verticalScrollBar()
        maximum = sb.maximum()
        at_bottom = maximum <= 0 or value >= maximum - 4
        if at_bottom != self._log_follow:
            self._log_follow = at_bottom
            self._update_log_toolbar()

    def _resume_log_follow(self):
        """点「跟随最新」恢复自动滚底。"""
        self._log_follow = True
        self._scroll_to_bottom()
        self._update_log_toolbar()

    # ================= 工具栏 =================
    def refresh_toolbar(self) -> None:
        """刷新工具栏字体/配色、行数计数与各按钮(主题/字号变化后也走这里)。"""
        settings = self._settings()
        t = self._theme()
        self._console.setStyleSheet(
            "QFrame#logConsole { background:%s; border:1px solid %s; }"
            % (t["log_bg"], t["log_line"]))
        self._head.setStyleSheet(
            "background:%s; border-bottom:1px solid %s;"
            % (t["log_bar"], t["log_line"]))
        for btn in self._toolbar_btns:
            btn.setFont(theme.font(settings, 9))
            if btn is not self.log_follow_btn:
                btn.setStyleSheet(self._dark_ghost_qss())
        self.log_title_lbl.setFont(theme.font(settings, 12, True))
        self.log_title_lbl.setStyleSheet("color:%s;background:transparent;" % t["log_fg"])
        self.log_tag_lbl.setFont(theme.font_display(settings, 9, tracking=1.5))
        self.log_tag_lbl.setStyleSheet("color:%s;background:transparent;" % t["log_accent"])
        self.log_save_lbl.setFont(theme.mono_font(settings, 9))
        self.log_save_lbl.setStyleSheet("color:%s;background:transparent;" % t["log_sub"])
        self.log_count_lbl.setFont(theme.mono_font(settings, 9))
        self.log_count_lbl.setStyleSheet("color:%s;background:transparent;" % t["log_sub"])
        self._update_log_toolbar()
        self._flush_log_count()

    def set_focus_mode(self, on: bool) -> None:
        """专注模式状态同步(由 HomePage.set_log_focus 调用)。"""
        self._focus_mode = bool(on)
        self.log_focus_btn.setText("▣ 退出专注" if self._focus_mode else "□ 专注")

    def _update_log_toolbar(self):
        t = self._theme()
        text = "● 跟随最新" if self._log_follow else "○ 已暂停 · 点此跟随"
        self.log_follow_btn.setText(text)
        # 按钮常驻深色终端头上:跟随=终端强调色,暂停=金色提醒(不用明暗主题的语义色)
        self.log_follow_btn.setStyleSheet(
            "QPushButton { background:transparent; border:none; padding:3px 8px; color:%s; }"
            % (t["log_accent"] if self._log_follow else t["log_gold"]))
        # 刷屏时节流:行数至多每 200ms 刷新一次
        if not self._count_timer.isActive():
            self._count_timer.start()

    def _flush_log_count(self):
        self.log_count_lbl.setText(self._count_text())

    def _count_text(self):
        dropped = self.log_store.dropped_total
        suffix = (" · 已丢弃较早 %d 行" % dropped) if dropped else ""
        return "%d 行%s" % (len(self.log_store.lines), suffix)

    # ================= 复制 / 清空 / 导出 / 目录 =================
    def _copy_log(self):
        """有选区复制选区,否则复制全部(export_text)。"""
        cursor = self.text_edit.textCursor()
        text = ""
        if cursor.hasSelection():
            text = cursor.selectedText().replace("\u2029", "\n")
        else:
            text = self.log_store.export_text()
        if text:
            QGuiApplication.clipboard().setText(text)

    def _clear_log(self, confirm=True):
        if confirm and self.log_store.lines:
            answer = QMessageBox.question(
                self, "清空日志", "确定清空当前运行日志吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.log_store.clear()
        self._log_follow = True
        self.render_store()

    def _export_log(self):
        if not self.log_store.lines:
            QMessageBox.information(self, "导出日志", "当前没有可以导出的日志。")
            return
        default_name = "运行日志_%s.txt" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        path, _ = QFileDialog.getSaveFileName(
            self, "导出运行日志", default_name,
            "文本文件 (*.txt);;所有文件 (*.*)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="\n") as f:
                f.write(self.log_store.export_text())
            QMessageBox.information(self, "导出完成", "日志已保存到：\n%s" % path)
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))

    def _open_log_dir(self):
        try:
            os.makedirs(glue.LOG_DIR, exist_ok=True)
            os.startfile(glue.LOG_DIR)
        except Exception as e:
            QMessageBox.critical(self, "打开失败", str(e))

    # ================= 历史 / 查看器 =================
    @staticmethod
    def _read_log_text(path) -> str:
        """读日志文本：utf-8-sig 失败回退 gbk；仍失败返回空串，永不向上抛。

        此前 gbk 回退自身再抛的异常只有 OSError 会被历史对话框兜住，
        其它在打包版里被 PySide6 吞掉（stderr 丢失），界面只剩一个空列表。
        """
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                return f.read()
        except (UnicodeDecodeError, OSError):
            pass
        try:
            with open(path, "r", encoding="gbk", errors="replace") as f:
                return f.read()
        except Exception:
            return ""

    @staticmethod
    def _cap_view_lines(text, limit=20000):
        """超大文本只保留尾部展示，避免查看窗口一次性插入卡死界面。"""
        view_lines = text.splitlines()
        if len(view_lines) > limit:
            total = len(view_lines)
            view_lines = view_lines[-limit:]
            view_lines.insert(0, "⚠ 文件过大（共 %d 行），仅显示最后 %d 行。" % (total, limit))
            return "\n".join(view_lines)
        return text

    def _open_log_history(self):
        """按天回顾已自动保存的运行日志：选日期 → 选当天某次运行 → 查看。"""
        days = log_saver.list_log_days(glue.LOG_DIR)
        if not days:
            QMessageBox.information(
                self, "历史日志",
                "还没有已保存的运行日志。\n每轮任务结束会自动保存到 logs\\YYYY-MM-DD.md。")
            return
        settings = self._settings()
        dlg = QDialog(self)
        dlg.setWindowTitle("历史日志")
        dlg.resize(880, 560)
        dlg.setMinimumSize(660, 430)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        tip = QLabel("选择日期和当天的运行记录，双击记录（或点「查看选中」）即可回顾；"
                     "「查看全天」打开当天完整文件。")
        tip.setFont(theme.font(settings, 9))
        tip.setWordWrap(True)
        lay.addWidget(tip)

        body = QHBoxLayout()
        body.setSpacing(10)

        def _list_header(text):
            lbl = QLabel(text)
            lbl.setFont(theme.font(settings, 10, True))
            return lbl

        day_box = QVBoxLayout()
        day_box.addWidget(_list_header("日期（新 → 旧）"))
        day_list = QListWidget()
        day_list.setFont(theme.font(settings, 10))
        for d in days:
            day_list.addItem(d)
        day_box.addWidget(day_list, 1)
        body.addLayout(day_box, 2)

        rec_box = QVBoxLayout()
        rec_box.addWidget(_list_header("当天的运行记录"))
        rec_list = QListWidget()
        rec_list.setFont(theme.font(settings, 10))
        rec_box.addWidget(rec_list, 1)
        body.addLayout(rec_box, 3)
        lay.addLayout(body, 1)

        state = {"day_row": -1, "records": []}   # records: [(title, text), ...]

        def load_day(row):
            state["day_row"] = row
            state["records"] = []
            rec_list.clear()
            if row < 0 or row >= len(days):
                return
            path = os.path.join(glue.LOG_DIR, days[row])
            # except Exception 而非只 OSError：打包版里槽内异常会被 PySide6
            # 静默吞掉，若在这里漏出去，右侧只剩一个空列表、毫无线索
            try:
                state["records"] = log_saver.split_run_records(
                    self._read_log_text(path))
                items = [title for title, _text in state["records"]]
                if not items:
                    items = ["（当天没有运行记录）"]
            except Exception as e:
                state["records"] = []
                items = ["（读取失败：%s: %s）" % (type(e).__name__, e)]
                try:
                    QMessageBox.critical(
                        dlg, "读取失败",
                        "读取 %s 失败：\n%s: %s" % (days[row], type(e).__name__, e))
                except Exception:
                    pass
            for it in items:
                rec_list.addItem(it)

        def view_selected():
            row = rec_list.currentRow()
            if state["day_row"] < 0:
                QMessageBox.information(dlg, "历史日志", "请先选择一个日期。")
                return
            if not (0 <= row < len(state["records"])):
                QMessageBox.information(
                    dlg, "历史日志",
                    "请先选择一条运行记录。" if state["records"]
                    else "这一天没有可查看的运行记录（读取失败或当天没有运行）。")
                return
            title, text = state["records"][row]
            self._show_log_viewer("%s · %s" % (days[state["day_row"]], title),
                                  self._cap_view_lines(text))

        def view_whole_day():
            row = day_list.currentRow()
            if row < 0 or row >= len(days):
                QMessageBox.information(dlg, "历史日志", "请先选择一个日期。")
                return
            path = os.path.join(glue.LOG_DIR, days[row])
            try:
                text = self._read_log_text(path)
            except Exception as e:
                QMessageBox.critical(
                    dlg, "读取失败", "读取 %s 失败：\n%s: %s"
                    % (days[row], type(e).__name__, e))
                return
            self._show_log_viewer(days[row], self._cap_view_lines(text))

        day_list.currentRowChanged.connect(load_day)
        rec_list.itemDoubleClicked.connect(lambda _item: view_selected())
        day_list.itemDoubleClicked.connect(lambda _item: view_whole_day())
        day_list.setCurrentRow(0)

        btns = QHBoxLayout()
        btns.addStretch(1)
        for text, slot in (("查看全天", view_whole_day),
                           ("查看选中", view_selected),
                           ("打开日志目录", self._open_log_dir),
                           ("关闭", dlg.close)):
            btn = QPushButton(text)
            btn.setFont(theme.font(settings, 10))
            btn.clicked.connect(slot)
            btns.addWidget(btn)
        lay.addLayout(btns)

        dlg.exec()

    def _show_log_viewer(self, title, text):
        """独立只读窗口展示导入的日志,保留按级别的着色(旧 _show_log_viewer)。"""
        settings = self._settings()
        dlg = QDialog(self)
        dlg.setWindowTitle("日志查看 · %s" % title)
        dlg.resize(980, 640)
        dlg.setMinimumSize(640, 420)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(8)

        head = QHBoxLayout()
        title_lbl = QLabel(title)
        title_lbl.setFont(theme.font(settings, 12, True))
        head.addWidget(title_lbl)
        head.addStretch(1)

        txt = QPlainTextEdit()
        txt.setObjectName("logview")
        txt.setReadOnly(True)
        txt.setFont(theme.font(settings, 12))
        txt.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        formats = self._build_formats()
        cursor = txt.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        for tag, payload in group_tagged_lines(text.splitlines(), glue.log_tag_for):
            fmt = formats.get(tag)
            if fmt is not None:
                cursor.insertText(payload, fmt)
            else:
                cursor.insertText(payload)

        def copy_all():
            content = txt.toPlainText()
            if content:
                QGuiApplication.clipboard().setText(content)

        copy_btn = QPushButton("复制全部")
        copy_btn.setFont(theme.font(settings, 9))
        copy_btn.clicked.connect(copy_all)
        head.addWidget(copy_btn)
        close_btn = QPushButton("关闭")
        close_btn.setFont(theme.font(settings, 9))
        close_btn.clicked.connect(dlg.close)
        head.addWidget(close_btn)
        lay.addLayout(head)
        lay.addWidget(txt, 1)

        dlg.exec()
