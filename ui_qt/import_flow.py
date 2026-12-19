"""新手向导的扫描结果预览与提交。扫描阶段不创建插件，不运行外部程序。"""
import copy
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

import preset_catalog as pc
import preset_resolver as pr
from ui_qt import core_glue as glue, dialogs, theme


def same_path(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def check_launcher(script, path):
    expected = script["launcher_filename"]
    if not path or os.path.basename(path).casefold() != expected.casefold():
        raise ValueError(f"请在脚本的安装目录选择 {expected}。游戏本体、快捷方式和安装包不能用于此预设。")
    if not os.path.isfile(path):
        raise ValueError(f"文件已移动或不存在，请重新选择 {expected}。")


def with_launcher(plugin, script, path):
    """脚本搬家时迁移默认日志，保留用户自定义日志和其他设置。"""
    updated = dict(plugin, launcher=os.path.normpath(path))
    relative = script.get("log_file_relative")
    if relative:
        log = plugin.get("log_file") or ""
        old = os.path.join(os.path.dirname(plugin.get("launcher") or ""), relative)
        if not log or same_path(log, old):
            updated["log_file"] = os.path.join(os.path.dirname(path), relative)
            if not log:
                for key in ("daily_done_patterns", "daily_pending_patterns", "stamina_patterns"):
                    if key in script:
                        updated.setdefault(key, script[key])
    return updated


def existing_plugin(plugins, game):
    return next((p for p in plugins if p.get("preset_game_id") == game["id"]
                 or p.get("preset_id") == game["scripts"][0]["id"]), None)


def commit_choices(settings, choices):
    """把勾选的新增、修复与路径缓存一起提交。复查预览期间发生的变更。"""
    if not choices:
        return []
    current = glue.load_plugins()
    order = max((int(p.get("order", 0)) for p in current), default=0)
    candidate = copy.deepcopy(settings)
    updates, saved = [], []
    for game, before, path in choices:
        script = game["scripts"][0]
        check_launcher(script, path)
        if existing_plugin(current, game) != before:
            raise ValueError(f"{game['name']} 的配置已变化，请重新扫描后确认。")
        if before:
            plugin = with_launcher(before, script, path)
            target = plugin["_file"]
        else:
            order += 1
            plugin = pc.build_plugin(game, script, path, order=order)
            target = os.path.join(glue.PLUGIN_DIR, f"{order}_{pc._slug(plugin['name'])}.json")
            if os.path.lexists(target):
                raise FileExistsError(f"文件已存在，未覆盖。请检查 {target}")
            current.append(plugin)
        updates.append((target, {k: v for k, v in plugin.items() if not k.startswith("_")}))
        pr.update_path_cache(candidate, script["id"], path)
        saved.append(plugin)
    os.makedirs(glue.PLUGIN_DIR, exist_ok=True)
    glue._atomic_write_json_batch(updates + [(glue.SETTINGS_FILE, candidate)])
    settings["path_cache"] = candidate["path_cache"]
    return saved


class ImportPreview(QDialog):
    """每款助手最多选一个路径。多个版本必须手动选择。"""

    def __init__(self, parent, games, plugins, found, *, folder="", timed_out=False):
        super().__init__(parent)
        self.setWindowTitle("确认导入")
        self.resize(740, 554 if len(games) > 1 else 320)
        self.rows = []
        self.folder = folder
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)
        heading = QLabel("选择要加入队列的助手")
        heading.setFont(theme.font(parent.main.settings, 16, True))
        root.addWidget(heading)
        hint = QLabel(("搜索已超时，下面只显示已找到的结果。" if timed_out else "") +
                      "请核对文件来源和完整路径。只保存勾选项，导入不会启动游戏或修改外部脚本。")
        hint.setWordWrap(True)
        root.addWidget(hint)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(10)
        for game in games:
            old = existing_plugin(plugins, game)
            script = game["scripts"][0]
            if len(games) > 1 and old and os.path.isfile(old.get("launcher") or ""):
                layout.addWidget(QLabel(game["name"] + "    ·    已导入，保留原设置"))
                continue
            paths = found.get(script["id"], [])
            check = QCheckBox(game["name"] + "    ·    " + script["launcher_filename"])
            layout.addWidget(check)
            if old:
                prev = QLabel("当前路径  " + (old.get("launcher") or "未设置"))
                prev.setWordWrap(True)
                prev.setTextFormat(Qt.PlainText)
                layout.addWidget(prev)
            row = QHBoxLayout()
            combo = QComboBox()
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            if len(paths) != 1:
                combo.addItem("请选择平时使用的版本" if paths else "未找到文件，请手动选择", "")
            for path in paths:
                combo.addItem(path, path)
                combo.setItemData(combo.count() - 1, path, Qt.ToolTipRole)
            if len(paths) == 1:
                combo.setCurrentIndex(0)
            combo.setToolTip(combo.currentData())
            check.setEnabled(bool(combo.currentData()))
            check.setChecked(bool(combo.currentData()))
            row.addWidget(combo, 1)
            browse = QPushButton("选择文件")
            browse.clicked.connect(lambda _, c=combo, sc=script: self._browse(c, sc))
            row.addWidget(browse)
            layout.addLayout(row)
            self.rows.append((game, old, check, combo))
            check.toggled.connect(self._update)
            combo.currentIndexChanged.connect(lambda _, c=combo, cb=check: self._select(c, cb))
        layout.addStretch(1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)
        if not self.rows:
            hint.setText("所有内置助手都已导入。需要修改时，关闭预览并展开对应卡片，点击「更换路径」。")
        foot = QHBoxLayout()
        self.summary = QLabel()
        foot.addWidget(self.summary, 1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        foot.addWidget(cancel)
        self.confirm = QPushButton("确认导入")
        self.confirm.setProperty("class", "accent")
        self.confirm.clicked.connect(self.accept)
        foot.addWidget(self.confirm)
        root.addLayout(foot)
        self._update()

    def _browse(self, combo, script):
        expected = script["launcher_filename"]
        path, _ = QFileDialog.getOpenFileName(self, "选择 " + expected, self.folder,
                                              f"{expected} ({expected});;程序 (*.exe)")
        if not path:
            return
        try:
            check_launcher(script, path)
        except ValueError as exc:
            dialogs.showwarning(self, "文件不匹配", str(exc))
            return
        path = os.path.normpath(path)
        index = combo.findData(path)
        if index < 0:
            combo.addItem(path, path)
            index = combo.count() - 1
            combo.setItemData(index, path, Qt.ToolTipRole)
        if not combo.itemData(0):
            combo.setItemText(0, "请选择要导入的路径")
        combo.setCurrentIndex(index)

    def _select(self, combo, check):
        check.setEnabled(bool(combo.currentData()))
        check.setChecked(bool(combo.currentData()))
        combo.setToolTip(combo.currentData())
        self._update()

    def choices(self):
        return [(game, old, box.currentData()) for game, old, check, box in self.rows
                if check.isChecked() and box.currentData()]

    def _update(self):
        chosen = self.choices()
        repairs = sum(old is not None for _, old, _ in chosen)
        self.summary.setText(f"新增 {len(chosen) - repairs} 项    更新路径 {repairs} 项")
        self.confirm.setEnabled(bool(chosen))
