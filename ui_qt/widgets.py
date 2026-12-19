# -*- coding: utf-8 -*-
"""新 UI 公共控件:拨动开关 / 角标卡 / 分段进度条 / 分段选择器 / 状态徽标 / 游戏图标。

均为纯绘制或轻量组合件,离屏(测试)与真机行为一致;配色一律从 ui_qt.theme
取当前主题,不硬编码色值。
"""
import os
import shiboken6

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QApplication, QButtonGroup, QComboBox,
    QDial, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
    QWidget,
)

from ui_qt import theme

# exe 内嵌图标缓存 {绝对路径: QIcon 或 None};进程内不失效
_EXE_ICON_CACHE = {}


class WheelFocusGuard(QObject):
    """滚轮防误改:只有明确点击过的值控件才能响应滚轮。

    Qt 会把滚轮事件派发给鼠标所指的控件,鼠标扫过 QComboBox/QSpinBox/
    QTimeEdit/QSlider 时不需要点选就能改值——设置页的定时时间、液态玻璃
    调参面板的滑杆被滚轮误改就是这个通病。规则:

    - 只有鼠标点击值控件才开启滚轮调值;程序设焦点或悬停都不算选中;
    - 鼠标离开、点击/滚动别处即解除,避免焦点残留导致回头扫过误改;
    - 未选中的控件把滚轮转交滚动区域,页面仍可正常滚动。

    经 app.installEventFilter 全局安装,对全部页面生效。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        # 最近一次按下事件的首个投递目标:控件忽略按下后,Qt 会把(翻译过的)
        # 同一次按下继续发给父级——新目标是旧目标的祖先且中间无其他事件,
        # 即为同一次按下的向上传播,不算「点了别处」。
        self._press_target = None
        self._armed = None

    def eventFilter(self, obj, event):
        if self._armed is not None and not shiboken6.isValid(self._armed):
            self._armed = None
        et = event.type()
        if et == QEvent.Type.Wheel:
            self._press_target = None
            owner = _owning_value_widget(obj)
            if owner is not None and obj.window() is not owner.window():
                owner = None  # 下拉列表等独立弹层仍按正常列表滚动
            if self._armed is not None and not _within(obj, self._armed):
                if isinstance(obj, QWidget) and obj.window() is self._armed.window():
                    self._disarm()
            if owner is not None and self._armed is not owner:
                self._forward_wheel(owner, event)
                return True
        elif et in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if (self._press_target is not None
                    and _within(self._press_target, obj)):
                return False   # 同一次按下在向上传播
            self._press_target = obj
            value_widget = _owning_value_widget(obj)
            if value_widget is not None:
                self._armed = value_widget
            elif (self._armed is not None and isinstance(obj, QWidget)
                  and obj.window() is self._armed.window()):
                self._disarm()
        elif et == QEvent.Type.Destroy and obj is self._armed:
            self._armed = None
        elif et == QEvent.Type.Leave and obj is self._armed:
            self._disarm()
        else:
            self._press_target = None
        return False

    @staticmethod
    def _forward_wheel(obj, event):
        """沿祖先链逐层代发滚轮,直到有控件接受(滚动区接管)或到顶。

        真实滚轮的父级传播由窗口系统层(QWidgetWindow)完成;事件过滤器里
        把事件改投给父级后,父级一旦忽略就终止,不会自动续传——所以必须
        手动逐层代发,外层 QScrollArea 的 viewport 才有机会接管滚屏。
        没有任何祖先接受时事件就此吞掉(值不动,页面也无滚动,行为可预期)。
        """
        w = obj.parentWidget()
        while w is not None:
            ev = QWheelEvent(
                QPointF(w.mapFromGlobal(event.globalPosition().toPoint())),
                event.globalPosition(), QPoint(), event.angleDelta(),
                event.buttons(), event.modifiers(), event.phase(),
                event.isInverted())
            QApplication.sendEvent(w, ev)
            # 停止条件看事件的 accepted 状态:sendEvent 的布尔返回值与
            # 「控件是否接受」并不一致(QFrame 忽略滚轮也返回 True)
            if ev.isAccepted():
                return
            w = w.parentWidget()

    def _disarm(self):
        armed, self._armed = self._armed, None
        if armed is not None:
            armed.clearFocus()


def _is_value_widget(w):
    """滚轮能改值的控件:下拉框、数字框(含 QSpinBox/QTimeEdit)、滑杆、旋钮。

    QScrollBar 故意不算:光标压在滚动条上滚滚轮本就是预期的滚动行为。
    """
    return isinstance(w, (QComboBox, QAbstractSpinBox, QSlider, QDial))


def _within(child, ancestor):
    """child 的 parentWidget 链能否走到 ancestor(下拉弹层/行编辑等子件都算)。"""
    if not isinstance(child, QWidget):
        return False
    w = child
    while w is not None:
        if w is ancestor:
            return True
        w = w.parentWidget()
    return False


def _owning_value_widget(w):
    """w 或其父链上最近的值控件(点选数字框后焦点可能落在其内部行编辑上)。

    无则返回 None。
    """
    while isinstance(w, QWidget):
        if _is_value_widget(w):
            return w
        w = w.parentWidget()
    return None


def install_wheel_guard(app):
    """把滚轮防误改过滤器装到整个应用(main()/测试各调一次)。"""
    existing = getattr(app, "_wheel_focus_guard", None)
    if existing is not None:
        return existing
    guard = WheelFocusGuard(app)   # 以 app 为父:随 QApplication 存活
    app.installEventFilter(guard)
    app._wheel_focus_guard = guard
    return guard

# 游戏头像色板(低饱和,明暗主题通用):按游戏名哈希取色,同名恒定
GAME_TILE_COLORS = ("#1A3C2B", "#2F5566", "#6B4A3D", "#4A6B3F",
                    "#5B4A6B", "#6B5A3D", "#3D6B62", "#66454A")


def game_tile_color(name):
    """按游戏名哈希从色板取头像色,同名恒定。"""
    h = 0
    for ch in (name or "?"):
        h = (h * 31 + ord(ch)) & 0xFFFFFF
    return GAME_TILE_COLORS[h % len(GAME_TILE_COLORS)]


def exe_icon(path):
    """取可执行文件的 Windows 内嵌图标(MAA/BetterGI 等助手图标自带游戏识别度)。

    无路径/文件不存在/非 Windows/提取失败一律返回 None,调用方回退首字色块。
    """
    if not path or not os.path.isfile(path) or os.name != "nt":
        return None
    key = os.path.normpath(os.path.abspath(path))
    if key in _EXE_ICON_CACHE:
        return _EXE_ICON_CACHE[key]
    icon = None
    try:
        from PySide6.QtCore import QFileInfo
        from PySide6.QtGui import QFileIconProvider
        icon = QFileIconProvider().icon(QFileInfo(key))
        if icon is not None and icon.isNull():
            icon = None
    except Exception:
        icon = None
    _EXE_ICON_CACHE[key] = icon
    return icon


class Switch(QAbstractButton):
    """拨动开关(36×20):开=主色填充+反色点,关=发丝线描边+灰点。"""

    def __init__(self, settings, checked=False, parent=None):
        super().__init__(parent)
        self._settings = settings or {}
        self.setCheckable(True)
        self.setChecked(bool(checked))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(36, 20)

    def paintEvent(self, ev):
        t = theme.current(self._settings)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        if not self.isEnabled():
            p.setOpacity(0.42)
        if self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t["accent"]))
            p.drawRoundedRect(r, 10, 10)
            p.setBrush(QColor(t["on_accent"]))
        else:
            # line 可能是 rgba(液态玻璃的高光描边),QColor 解析不了,走 qcolor
            p.setPen(QPen(theme.qcolor(t, "line"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 10, 10)
            p.setBrush(QColor(t["sub"]))
        d = 12
        x = self.width() - d - 4 if self.isChecked() else 4
        p.drawEllipse(QRectF(x, (self.height() - d) / 2, d, d))


def pill(text, settings, fg_key, soft_key, dot_key=None, dot_color=None, mono=False):
    """状态徽标:软底色圆角胶囊 + 可选彩色圆点。返回 QLabel。"""
    t = theme.current(settings)
    dot = dot_color or (t[dot_key] if dot_key else None)
    dot_html = ('<span style="color:%s;">&#9679;</span>&nbsp;' % dot) if dot else ""
    lab = QLabel(dot_html + text)
    lab.setFont(theme.mono_font(settings, 9) if mono else theme.font(settings, 9))
    lab.setStyleSheet(
        "QLabel { background:%s; color:%s; border-radius:9px; padding:2px 9px; }"
        % (t[soft_key], t[fg_key]))
    return lab


class CornerCard(QFrame):
    """四角 L 形角标卡(品牌记号):卡片底色 + 发丝线描边 + 角标,内容照常布局。"""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self.setObjectName("cornerCard")
        self._refresh_style()

    def _refresh_style(self):
        t = theme.current(self._settings)
        if t.get("wallpaper"):
            # 液态玻璃:背景交给 glass 模块自绘(模糊+折射材质),QSS 只留透明
            self.setStyleSheet("QFrame#cornerCard { background: transparent; border: none; }")
        else:
            self.setStyleSheet("QFrame#cornerCard { background:%s; border:1px solid %s; }"
                               % (t["card"], t["line"]))

    def paintEvent(self, ev):
        t = theme.current(self._settings)
        if t.get("wallpaper"):
            from ui_qt import glass
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            glass._paint_glass(self, p)   # 调参圆角
            p.end()
            self._paint_corners(glass=True)
            return
        self._paint_corners()
        super().paintEvent(ev)

    def _paint_corners(self, glass=False):
        """四角 L 形角标(品牌记号);玻璃模式用白角标(蓝色读作选中框)。"""
        t = theme.current(self._settings)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(255, 255, 255, 160) if glass else QColor(t["accent"]))
        pen.setWidthF(2.0)
        p.setPen(pen)
        w, h, n = self.width(), self.height(), 10
        for (x1, y1, x2, y2) in (
                (1, 1, 1 + n, 1), (1, 1, 1, 1 + n),
                (w - 1 - n, 1, w - 1, 1), (w - 1, 1, w - 1, 1 + n),
                (1, h - 1, 1 + n, h - 1), (1, h - 1 - n, 1, h - 1),
                (w - 1 - n, h - 1, w - 1, h - 1), (w - 1, h - 1 - n, w - 1, h - 1)):
            p.drawLine(x1, y1, x2, y2)


class SegBar(QWidget):
    """分段进度条:每段=一个任务。done=主色 / current=金色(呼吸) / pending=底线。"""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._total = 0
        self._index = 0
        self._state = "idle"
        self._pulse = False
        self._timer = QTimer(self)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._on_pulse)
        self.setFixedHeight(8)
        self.setMinimumWidth(160)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def _on_pulse(self):
        self._pulse = not self._pulse
        self.update()

    def update_state(self, index, total, state):
        """state ∈ idle/preflight/running/stopping/finished(语义见 run_controller)。"""
        self._index, self._total, self._state = int(index), int(total), state
        running = state in ("running", "stopping", "preflight")
        if running and self._total > 0 and not self._timer.isActive():
            self._timer.start()
        elif not running:
            self._timer.stop()
            self._pulse = False
        self.setVisible(self._total > 0)
        self.update()

    def paintEvent(self, ev):
        if self._total <= 0:
            return
        t = theme.current(self._settings)
        done_c, cur_c, pend_c = QColor(t["accent"]), QColor(t["gold"]), QColor(t["dim_bg"])
        if self._pulse:
            cur_c = QColor(t["gold"])
            cur_c.setAlpha(120)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        gap = 4
        seg_w = (self.width() - gap * (self._total - 1)) / float(self._total)
        for i in range(self._total):
            x = i * (seg_w + gap)
            if i < self._index or self._state == "finished":
                c = done_c
            elif i == self._index and self._state in ("running", "stopping", "preflight"):
                c = cur_c
            else:
                c = pend_c
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(x, 0, seg_w, self.height()), 2, 2)


class SegmentedControl(QWidget):
    """单选分段控件(字号档位/日志保留):一排互斥 seg 按钮。"""

    changed = Signal(str)

    def __init__(self, options, parent=None):
        super().__init__(parent)
        self._values = [v for v, _ in options]
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons = {}
        for i, (value, text) in enumerate(options):
            btn = QPushButton(text)
            btn.setProperty("class", "seg")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(btn)
            lay.addWidget(btn)
            self._buttons[value] = btn
        # 只挂 buttonToggled:clicked 与它同时触发会双发 changed(保存/重建跑两遍);
        # 点已选中项时不发事件(无状态变化,本就应静默)。
        self._group.buttonToggled.connect(self._on_toggled)

    def _on_toggled(self, btn, on):
        if on:
            for v, b in self._buttons.items():
                if b is btn:
                    self.changed.emit(v)
                    return

    def set_value(self, value):
        btn = self._buttons.get(value)
        if btn is not None:
            btn.setChecked(True)

    def value(self):
        for v, b in self._buttons.items():
            if b.isChecked():
                return v
        return None
