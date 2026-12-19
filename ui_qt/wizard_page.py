# -*- coding: utf-8 -*-
"""新手导入、配置检查及备份还原。"""
import os
import threading

import assistant_setup
import preset_catalog as pc
import preset_resolver as pr
import runner_core

import ui_qt.core_glue as glue
import ui_qt.dialogs as dlg
from ui_qt import theme
from ui_qt.import_flow import ImportPreview, check_launcher, commit_choices, existing_plugin
from ui_qt.widgets import exe_icon, game_tile_color, pill

from PySide6.QtCore import Qt, QUrl, Signal, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QDialog,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)


def _theme_of(settings):
    return theme.current(settings)


class _ClickWidget(QWidget):
    """整块可点击的头部区域(部署向导卡片的收起/展开热区)。"""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pressed = False

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev):
        if self._pressed and ev.button() == Qt.MouseButton.LeftButton:
            self._pressed = False
            if self.rect().contains(ev.position().toPoint()):
                self.clicked.emit()
        super().mouseReleaseEvent(ev)


class WizardPage(QWidget):
    # 一键配置完成:preset_id, 结果 dict
    _setup_done = Signal(str, dict)
    _scan_done = Signal(int, object, object, str, bool, str)
    # 还原备份完成:preset_id, 还原文件列表, 备份名, 错误信息
    _restore_done = Signal(str, list, str, str)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self._wizard_result = {}     # preset_id → 一键配置结果回显
        self._scan_token = 0
        self._importing = False
        self._setting_up = False
        self._restoring = False
        self._expanded = set()       # 已展开的部署卡(game id);refresh 后保持

        self._build_shell()

        self._setup_done.connect(self._on_setup_done)
        self._scan_done.connect(self._on_scan_done)
        self._restore_done.connect(self._on_restore_done)
        self._focus_game = ""
        self._feedback = ""

        self.refresh()

    # ---------------- 外壳(静态) ----------------
    def _build_shell(self):
        s = self.main.settings
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶部标题 + 说明(静态)
        head = QWidget()
        hv = QVBoxLayout(head)
        hv.setContentsMargins(26, 28, 26, 10)
        hv.setSpacing(8)
        title_row = QHBoxLayout()
        title = QLabel("导入游戏助手")
        title.setFont(theme.font_display(s, 21, True))
        title_row.addWidget(title)
        title_row.addStretch()
        self._admin_note = QLabel()
        self._admin_note.setFont(theme.font(s, 9))
        title_row.addWidget(self._admin_note)
        hv.addLayout(title_row)
        intro = QLabel("已安装助手可直接选择文件，或扫描文件夹批量导入。还没安装？展开游戏卡片查看下载和配置步骤。")
        intro.setWordWrap(True)
        hv.addWidget(intro)
        tools = QHBoxLayout()
        self._folder_btn = self._chip("扫描文件夹", self._pick_root)
        self._folder_btn.setProperty("class", "accent")
        self._auto_btn = self._chip("自动查找", lambda: self._scan())
        self._cancel_btn = self._chip("取消搜索", self._cancel_scan)
        tools.addWidget(self._folder_btn)
        tools.addWidget(self._auto_btn)
        tools.addWidget(self._cancel_btn)
        self._status = self._hint("")
        self._status.setTextFormat(Qt.PlainText)
        tools.addWidget(self._status, 1)
        hv.addLayout(tools)
        root.addWidget(head)

        # 卡片滚动区(refresh() 重建)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        root.addWidget(scroll, 1)
        self._scroll = scroll

        # 底部按钮
        bf = QWidget()
        bl = QHBoxLayout(bf)
        bl.setContentsMargins(26, 12, 26, 20)
        bl.addWidget(self._chip("使用帮助", lambda: self.main.go("help")))
        bl.addWidget(self._chip("自定义脚本", lambda: self.main.go("add", plugin="manual")))
        bl.addStretch(1)
        self._finish = QPushButton("进入主页")
        self._finish.setProperty("class", "accent")
        self._finish.clicked.connect(self._first_run_finish)
        bl.addWidget(self._finish)
        root.addWidget(bf)

    def _chip(self, text, cmd):
        b = QPushButton(text)
        b.setFont(theme.font(self.main.settings, 9))
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(cmd)
        return b

    def _hint(self, text):
        t = _theme_of(self.main.settings)
        lab = QLabel(text)
        lab.setFont(theme.font(self.main.settings, 9))
        lab.setStyleSheet("color: %s; border: none;" % t["sub"])
        lab.setWordWrap(True)
        return lab

    # ---------------- 重建(refresh) ----------------
    def refresh(self) -> None:
        s = self.main.settings
        t = _theme_of(s)

        # 管理员检测说明(照旧文案)
        try:
            admin = runner_core.is_admin()
        except Exception:
            admin = False
        if admin:
            self._admin_note.setText("● 管理员模式")
            self._admin_note.setStyleSheet("color: %s;" % t["ok"])
        else:
            self._admin_note.setText("● 非管理员模式，部分脚本可能启动失败")
            self._admin_note.setStyleSheet("color: %s;" % t["warn"])

        # 重建卡片容器
        old = self._scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        inner = QWidget()
        self._scroll.setWidget(inner)
        v = QVBoxLayout(inner)
        v.setContentsMargins(26, 0, 26, 8)
        v.setSpacing(6)

        try:
            games = pc.list_games(pc.load_catalog())
        except Exception:
            games = []

        plugins = self.main.plugins
        self._cards = {}
        self._ready_count = 0
        imported = sum(existing_plugin(plugins, g) is not None for g in games)
        for game in games:
            card = self._game_card(game, plugins)
            self._cards[game["id"]] = card
            v.addWidget(card)
        self._finish.setText("进入主页" if imported else "暂时跳过")
        self._default_status = (
            f"已导入 {imported} 款，{self._ready_count} 款检查通过。首次运行建议在主页只开一款。"
            if imported else "扫描后可预览路径，只导入你勾选的助手。")
        if not games:
            self._default_status = "预设加载失败，请检查安装包是否完整。"
        self._show_state()
        if self._focus_game:
            QTimer.singleShot(0, self._scroll_to_game)

        disclaimer = QLabel("使用即表示您已阅读并同意免责声明（见「使用帮助」或 DISCLAIMER.md）。")
        disclaimer.setFont(theme.font(s, 9))
        disclaimer.setStyleSheet("color: %s;" % t["warn"])
        disclaimer.setWordWrap(True)
        v.addWidget(disclaimer)
        v.addStretch(1)

    # ---------------- 数据 ----------------
    def _scroll_to_game(self):
        card = self._cards.get(self._focus_game)
        self._focus_game = ""
        if card:
            self._scroll.verticalScrollBar().setValue(card.y())

    def _show_state(self):
        self._folder_btn.setEnabled(not self._importing)
        self._auto_btn.setEnabled(not self._importing)
        self._cancel_btn.setVisible(self._importing)
        self._status.setText("正在查找助手程序，找到后可预览路径…" if self._importing
                             else self._feedback or self._default_status)

    def _available(self):
        if self.main._task_busy():
            dlg.showinfo(self, "任务正在运行", "请等队列结束后再修改脚本配置。")
            return False
        if self._setting_up or self._restoring or self._importing:
            dlg.showinfo(self, "操作进行中", "请等待当前操作完成，或先取消搜索。")
            return False
        return True

    def _open_url(self, url):
        if url:
            if not QDesktopServices.openUrl(QUrl(url)):
                dlg.showinfo(self, "请在浏览器中打开", url)

    def _expand_plugin(self, plugin):
        """动作完成后自动展开对应卡片,让用户看到检查项/回显。"""
        if plugin and plugin.get("preset_game_id"):
            self._focus_game = plugin["preset_game_id"]
            self._expanded.add(self._focus_game)

    def _log_line(self, text, level="info"):
        try:
            self.main.append_log(text, level)
        except Exception:
            print(text)

    # ---------------- 每游戏卡片:收起头部 + 可展开详情 ----------------
    def _wizard_icon(self, game, p):
        """卡片图标:已导入取助手 exe 内嵌图标,未导入回退首字色块。"""
        s = self.main.settings
        launcher = (p or {}).get("launcher", "")
        ic = exe_icon(launcher)
        if ic is not None:
            lab = QLabel()
            lab.setPixmap(ic.pixmap(34, 34))
            lab.setFixedSize(38, 38)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            t = _theme_of(s)
            lab.setStyleSheet("background:%s; border:1px solid %s; border-radius:2px;"
                              % (t["card"], t["line"]))
            return lab
        tile = QFrame()
        tile.setFixedSize(38, 38)
        tile.setObjectName("gameTile")
        tile.setStyleSheet("QFrame#gameTile { background:%s; border-radius:2px; }"
                           % game_tile_color(game.get("name", "")))
        tv = QVBoxLayout(tile)
        tv.setContentsMargins(0, 0, 0, 0)
        tl = QLabel((game.get("name", "") or "?")[:1])
        tl.setFont(theme.font(s, 15, True))
        tl.setStyleSheet("color:#FFFFFF;background:transparent;")
        tl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tv.addWidget(tl)
        return tile

    def _toggle_card(self, gid, detail, chev):
        if gid in self._expanded:
            self._expanded.discard(gid)
        else:
            self._expanded.add(gid)
        open_ = gid in self._expanded
        detail.setVisible(open_)
        chev.setText("收起" if open_ else "展开")

    def _game_card(self, game, plugins=None):
        """单款游戏一张收起式卡:头部 = 图标+名称+状态徽标+展开箭头;
        详情 = 检查项/结果回显/操作按钮,点击头部展开收起。"""
        s = self.main.settings
        t = _theme_of(s)
        gname = game.get("name", "")
        gid = game.get("id", "")
        scripts = game.get("scripts", [])
        sname = scripts[0].get("name", "") if scripts else ""
        p = existing_plugin(plugins, game)
        script = scripts[0]
        launcher_ok = bool(p and os.path.isfile(p.get("launcher") or ""))
        checks = assistant_setup.verify_for_plugin(p) if launcher_ok else []
        ready = bool(checks) and all(c.get("ok") for c in checks)
        if ready:
            self._ready_count += 1

        card = QFrame()
        card.setObjectName("wizCard")
        card.setStyleSheet("QFrame#wizCard { background:%s; border:1px solid %s; }"
                           % (t["card"], t["line"]))
        v = QVBoxLayout(card)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # ---- 头部(整行可点) ----
        head = _ClickWidget()
        head.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        head.setStyleSheet("QWidget { background: transparent; }")
        hh = QHBoxLayout(head)
        hh.setContentsMargins(14, 12, 14, 12)
        hh.setSpacing(12)
        hh.addWidget(self._wizard_icon(game, p))
        labels = QVBoxLayout()
        labels.setSpacing(3)
        title_lbl = QLabel(gname + "  ·  " + sname.split(" · ")[0])
        title_lbl.setFont(theme.font_display(s, 12, True))
        title_lbl.setStyleSheet("border: none;")
        title_lbl.setWordWrap(True)
        labels.addWidget(title_lbl)
        labels.addWidget(self._hint(script.get("summary", "") + "  " + script["launcher_filename"]))
        hh.addLayout(labels, 1)
        if not launcher_ok:
            if p:
                hh.addWidget(pill("路径失效", s, "err", "err_soft", dot_key="err"))
            hh.addWidget(self._chip("修复路径" if p else "选择文件",
                                   lambda: self._browse_game(game)))
        elif ready:
            hh.addWidget(pill("检查通过", s, "ok", "ok_soft", dot_key="ok"))
        else:
            hh.addWidget(pill("待配置", s, "warn", "warn_soft", dot_key="warn"))
        expanded = gid in self._expanded
        chev = self._chip("收起" if expanded else "展开",
                          lambda: self._toggle_card(gid, detail, chev))
        hh.addWidget(chev)
        v.addWidget(head)

        # ---- 详情(可展开) ----
        detail = QWidget()
        dv = QVBoxLayout(detail)
        dv.setContentsMargins(16, 0, 16, 14)
        dv.setSpacing(6)
        dv.addWidget(self._hline())
        dv.addSpacing(4)
        self._fill_game_detail(dv, game, p, checks)
        detail.setVisible(expanded)
        v.addWidget(detail)

        head.clicked.connect(lambda: self._toggle_card(gid, detail, chev))
        return card

    def _hline(self):
        line = QFrame()
        line.setFixedHeight(1)
        t = _theme_of(self.main.settings)
        line.setStyleSheet("background:%s; border:none;" % t["line"])
        return line

    def _fill_game_detail(self, dv, game, p, checks):
        s = self.main.settings
        t = _theme_of(s)
        script = game["scripts"][0]
        dv.addWidget(self._hint(script.get("first_step", "")))
        if p:
            path = self._hint("当前程序  " + (p.get("launcher") or "未设置"))
            path.setTextFormat(Qt.PlainText)
            path.setTextInteractionFlags(Qt.TextSelectableByMouse)
            dv.addWidget(path)
        if not p or not os.path.isfile(p.get("launcher") or ""):
            dv.addWidget(self._hint("已安装就点「选择文件」或「修复路径」。还没安装可先打开项目下载页。"))
            row = QHBoxLayout()
            row.addWidget(self._chip("查找这款助手", lambda: self._scan(game=game)))
            self._dl_buttons(row, game)
            dv.addLayout(row)
            return

        supported = p.get("preset_id", "") in assistant_setup.SUPPORTED_PRESET_IDS
        if checks:
            for c in checks:
                row = QHBoxLayout()
                row.setSpacing(8)
                mark = QLabel("✓" if c.get("ok") else "△")
                mark.setFont(theme.font(s, 10, True))
                mark.setStyleSheet("border: none; color: %s;"
                                   % (t["ok"] if c.get("ok") else t["warn"]))
                row.addWidget(mark)
                name_lbl = QLabel(c.get("name", ""))
                name_lbl.setWordWrap(True)
                name_lbl.setFont(theme.font(s, 10))
                name_lbl.setStyleSheet("border: none;")
                row.addWidget(name_lbl)
                row.addStretch(1)
                dv.addLayout(row)
                if c.get("hint"):
                    hint_row = QHBoxLayout()
                    hint_row.setContentsMargins(22, 0, 0, 0)
                    hint = QLabel(c["hint"])
                    hint.setFont(theme.font(s, 9))
                    hint.setStyleSheet("border: none; color: %s;" % t["sub"])
                    hint.setWordWrap(True)
                    hint_row.addWidget(hint)
                    dv.addLayout(hint_row)
        if not supported:
            dv.addWidget(self._hint("请在脚本里完成上面的设置，再点「编辑」勾选已完成的待办。"))
        elif checks and all(c.get("ok") for c in checks):
            dv.addWidget(self._hint("配置检查已通过。进入主页单独试跑，确认奖励和退出情况。"))

        # 一键配置后的结果回显
        res = self._wizard_result.get(p.get("preset_id", ""))
        if res:
            if res.get("applied"):
                lab = QLabel("✓ 已自动写入：%s" % "、".join(res["applied"]))
                lab.setFont(theme.font(s, 10))
                lab.setStyleSheet("border: none; color: %s;" % t["ok"])
                lab.setWordWrap(True)
                dv.addWidget(lab)
            if res.get("error"):
                lab = QLabel(res["error"])
                lab.setFont(theme.font(s, 10))
                lab.setStyleSheet("border: none; color: %s;" % t["err"])
                lab.setWordWrap(True)
                dv.addWidget(lab)
            for m in res.get("manual") or []:
                lab = QLabel("△ 还需人工：%s" % m)
                lab.setFont(theme.font(s, 10))
                lab.setStyleSheet("border: none; color: %s;" % t["warn"])
                lab.setWordWrap(True)
                dv.addWidget(lab)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addSpacing(2)
        dv.addLayout(btns)
        if supported and not (checks and all(c.get("ok") for c in checks)):
            setup_btn = self._chip("一键配置", lambda: self._apply_setup(p))
            setup_btn.setProperty("class", "accent")
            btns.addWidget(setup_btn)
        btns.addWidget(self._chip("重新检查", lambda: self._recheck(p)))
        btns.addWidget(self._chip("更换路径", lambda: self._browse_game(game)))
        btns.addWidget(self._chip("编辑", lambda: self.main.open_edit(p)))
        if assistant_setup.list_backups(p.get("preset_id", "")):
            btns.addWidget(self._chip("还原备份", lambda: self._restore(p)))
        btns.addStretch()
        links = QHBoxLayout()
        self._dl_buttons(links, game, first_padx=0)
        dv.addLayout(links)

    def _recheck(self, plugin):
        self._wizard_result.pop(plugin["preset_id"], None)
        self._expand_plugin(plugin)
        self._feedback = ""
        self.refresh()

    def _dl_buttons(self, layout, game, first_padx=8):
        """「↗ 官方下载」「使用文档」按钮组(照 _wizard_dl_buttons:2515)。"""
        dl = game.get("download_url") or game.get("doc_url")
        if first_padx:
            layout.addSpacing(first_padx)
        if dl:
            layout.addWidget(self._chip("↗ 官方下载", lambda _=False, u=dl: self._open_url(u)))
        doc = game.get("doc_url")
        if doc and doc != dl:
            layout.addSpacing(6)
            layout.addWidget(self._chip("使用文档", lambda _=False, u=doc: self._open_url(u)))
        layout.addStretch(1)

    def _pick_root(self):
        if not self._available():
            return
        folder = QFileDialog.getExistingDirectory(
            self, "选择存放助手的文件夹", pr.get_assistants_root(self.main.settings))
        if folder:
            self._scan(folder=folder)

    def _cancel_scan(self):
        self._scan_token += 1
        self._importing = False
        self._feedback = "已取消搜索，未修改队列。"
        self._show_state()

    def _scan(self, game=None, folder=""):
        if not self._available():
            return
        try:
            games = [game] if game else pc.list_games()
        except Exception as exc:
            dlg.showerror(self, "无法读取预设", str(exc))
            return
        settings = {"assistants_root": pr.get_assistants_root(self.main.settings),
                    "path_cache": dict(self.main.settings.get("path_cache") or {})}
        self._scan_token += 1
        token = self._scan_token
        self._importing = True
        self._show_state()

        def worker():
            try:
                roots = [folder] if folder else pr.default_search_roots(glue.BASE_DIR, settings)
                found, timed_out = pr.scan_installations(
                    [g["scripts"][0] for g in games], roots, None if folder else settings)
                error = ""
            except Exception as exc:
                found, timed_out, error = {}, False, str(exc)
            try:
                self._scan_done.emit(token, games, found, folder, timed_out, error)
            except RuntimeError:
                pass  # 窗口已关闭

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_done(self, token, games, found, folder, timed_out, error):
        if token != self._scan_token:
            return
        self._importing = False
        self._feedback = ""
        self._show_state()
        if self.main.current_view != "first_run":
            return
        if error:
            dlg.showerror(self, "查找失败", error)
            return
        self._preview(games, found, folder, timed_out)

    def _browse_game(self, game):
        if not self._available():
            return
        script = game["scripts"][0]
        old = existing_plugin(self.main.plugins, game) or {}
        folder = os.path.dirname(old.get("launcher") or "")
        if not os.path.isdir(folder):
            folder = pr.get_assistants_root(self.main.settings)
        expected = script["launcher_filename"]
        path, _ = QFileDialog.getOpenFileName(self, "选择 " + expected, folder,
                                              f"程序 (*.exe)")
        if not path:
            return
        try:
            check_launcher(script, path)
        except ValueError as exc:
            dlg.showwarning(self, "文件不匹配", str(exc))
            return
        self._preview([game], {script["id"]: [os.path.normpath(path)]}, folder)

    def _preview(self, games, found, folder, timed_out=False):
        if not self._available():
            return
        preview = ImportPreview(self, games, self.main.plugins, found,
                                folder=folder, timed_out=timed_out)
        try:
            if preview.exec() != QDialog.Accepted or not self._available():
                return
            choices = preview.choices()
            try:
                saved = commit_choices(self.main.settings, choices)
            except Exception as exc:
                dlg.showerror(self, "导入失败", str(exc))
                return
        finally:
            preview.deleteLater()
        if saved:
            self.main.reload_and_render()
            self._feedback = f"已保存 {len(saved)} 项。检查脚本设置，再到主页单独试跑。"
            for plugin in saved:
                self._wizard_result.pop(plugin["preset_id"], None)
            self._expand_plugin(saved[0])
            self.refresh()

    # ---------------- 一键配置(线程,照 _wizard_apply_setup:2558) ----------------
    def _apply_setup(self, plugin):
        if not self._available():
            return
        if not dlg.askyesno(self, "确认一键配置",
                            "请先关闭对应的脚本。将备份并修改该脚本的启动或收尾设置，"
                            "请自行检查日常任务清单。继续配置「%s」吗？" % plugin["name"]):
            return
        pid = plugin.get("preset_id", "")
        self._setting_up = True

        def worker():
            r = assistant_setup.apply_for_plugin(plugin)
            self._setup_done.emit(pid, r)

        threading.Thread(target=worker, daemon=True).start()

    def _on_setup_done(self, pid, r):
        self._setting_up = False
        self._feedback = ""
        self._wizard_result[pid] = r
        if r.get("ok") and r.get("applied"):
            # 找到插件名写日志
            name = pid
            for p in getattr(self.main, "plugins", []) or []:
                if p.get("preset_id", "") == pid:
                    name = p.get("name", pid)
                    self._expand_plugin(p)
                    break
            self._log_line("「%s」已写入推荐配置：%s" % (name, "、".join(r["applied"])), level="info")
        else:
            # 写入失败/需人工的也要展开看回显
            for p in getattr(self.main, "plugins", []) or []:
                if p.get("preset_id", "") == pid:
                    self._expand_plugin(p)
                    break
        # 重建卡片 → verify_for_plugin 重新显示检查结果
        self.refresh()

    # ---------------- 还原备份(线程,照 _wizard_restore:2632) ----------------
    def _restore(self, plugin):
        if not self._available():
            return
        pid = plugin.get("preset_id", "")
        backups = assistant_setup.list_backups(pid)
        if not backups:
            dlg.showinfo(self, "还原备份", "没有可还原的备份。")
            return
        latest, name = backups[0]
        if not dlg.askyesno(
                self, "还原备份",
                "把「%s」的配置恢复到最近一次一键配置之前的备份？\n\n备份时间：%s\n当前配置会被覆盖。"
                % (plugin.get("name", ""), assistant_setup.backup_time_label(latest))):
            return
        self._restoring = True

        def worker():
            try:
                files = assistant_setup.restore_backup(latest)
                err = ""
            except Exception as e:
                files = []
                err = str(e)
            self._restore_done.emit(pid, files, name, err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_restore_done(self, pid, files, name, err):
        self._restoring = False
        self._wizard_result.pop(pid, None)
        plugin = None
        for p in getattr(self.main, "plugins", []) or []:
            if p.get("preset_id", "") == pid:
                plugin = p
                break
        if err:
            dlg.showerror(self, "还原备份", err)
        elif files:
            dlg.showinfo(self, "还原备份",
                         "已还原 %d 个文件：\n%s" % (
                             len(files),
                             "\n".join(os.path.basename(f) for f in files)))
            if plugin is not None:
                self._log_line("「%s」已还原一键配置备份（%s）" % (plugin.get("name", ""), name),
                               level="info")
        else:
            dlg.showerror(self, "还原备份", "还原失败，请检查文件是否被占用。")
        self.refresh()

    def _first_run_finish(self):
        """保存首次引导完成状态。"""
        if self._importing:
            self._cancel_scan()
        self.main.settings["first_run_done"] = True
        self.main.save_settings_soon()
        self.main.go("home")
