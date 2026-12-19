# -*- coding: utf-8 -*-
"""液态玻璃调参面板与悬浮水滴入口。

GlassBall:固定在窗口右下角的悬浮玻璃水滴(不随内容滚动),点击
弹出/收起 GlassTunePanel;GlassTunePanel:六参数滑杆(模糊/扭曲置换/
色差/透明度/菲涅尔高光/圆角)+ 背景三模式(预设流光/图片/纯色),
全部写入 settings["glass"] 由主窗口 save_settings_soon() 持久化。
"""
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QColorDialog,
                               QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QVBoxLayout,
                               QGraphicsDropShadowEffect)

from ui_qt import theme
from ui_qt.glass import GlassCard, _GLASS_DEFAULTS


class GlassBall(QAbstractButton):
    """悬浮玻璃水滴：调参入口，外形本身就是功能提示。"""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings or {}
        self.setFixedSize(54, 62)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("调整液态玻璃与背景")
        self.setAccessibleName("调整液态玻璃与背景")
        self.setAttribute(Qt.WA_StyledBackground, False)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 7)
        shadow.setColor(QColor(28, 45, 75, 78))
        self.setGraphicsEffect(shadow)

    def _drop_path(self):
        """略带不对称的饱满水滴，底部保留足够点击面积。"""
        w, h = float(self.width()), float(self.height())
        path = QPainterPath()
        path.moveTo(w * 0.52, 3.0)
        path.cubicTo(w * 0.63, h * 0.17, w * 0.91, h * 0.39,
                     w * 0.91, h * 0.61)
        path.cubicTo(w * 0.91, h * 0.84, w * 0.74, h * 0.96,
                     w * 0.50, h * 0.96)
        path.cubicTo(w * 0.23, h * 0.96, w * 0.08, h * 0.81,
                     w * 0.10, h * 0.59)
        path.cubicTo(w * 0.12, h * 0.38, w * 0.40, h * 0.15,
                     w * 0.52, 3.0)
        path.closeSubpath()
        return path

    def paintEvent(self, ev):
        from ui_qt import glass
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = self._drop_path()
        p.save()
        p.setClipPath(path)
        p.setOpacity(0.88 if not self.isDown() else 0.72)
        p.drawPixmap(self.rect(), glass.material(self, 24))
        p.setOpacity(1.0)
        wash = QLinearGradient(0, 3, 0, self.height())
        wash.setColorAt(0.0, QColor(255, 255, 255, 92))
        wash.setColorAt(0.45, QColor(255, 255, 255, 20))
        wash.setColorAt(1.0, QColor(210, 232, 255, 38))
        p.fillPath(path, QBrush(wash))
        glint = QRadialGradient(self.width() * 0.34, self.height() * 0.32,
                                self.width() * 0.30)
        glint.setColorAt(0.0, QColor(255, 255, 255, 190))
        glint.setColorAt(0.35, QColor(255, 255, 255, 58))
        glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillPath(path, QBrush(glint))
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 205), 1.35))
        p.drawPath(path)
        p.end()


class GlassTunePanel(GlassCard):
    """浮动调参面板(玻璃主题专用)。changed: 参数已写入 settings。"""

    changed = Signal()

    def __init__(self, main):
        super().__init__(main.settings, radius=14)
        self._main = main
        self.setObjectName("glassTunePanel")
        self.setFixedWidth(608)
        self.setAttribute(Qt.WA_StyledBackground, False)

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 16, 20, 16)
        v.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("液态玻璃")
        title.setFont(theme.font_display(main.settings, 13, True))
        head.addWidget(title)
        head.addStretch(1)
        close = QPushButton("✕")
        close.setProperty("class", "ghost")
        close.setFont(theme.font(main.settings, 11))
        close.setFixedSize(30, 26)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.hide)
        head.addWidget(close)
        v.addLayout(head)

        # ---- 背景 ----
        brow = QHBoxLayout()
        brow.setSpacing(8)
        blbl = QLabel("背景")
        blbl.setFont(theme.font(main.settings, 10))
        brow.addWidget(blbl)
        self._bg_combo = QComboBox()
        self._bg_combo.addItems(["极光", "落日金", "青雾", "图片", "纯色"])
        self._bg_combo.setFont(theme.font(main.settings, 10))
        self._bg_combo.currentTextChanged.connect(self._on_bg_changed)
        brow.addWidget(self._bg_combo, 1)
        self._file_btn = QPushButton("图片…")
        self._file_btn.setProperty("class", "ghost")
        self._file_btn.setFont(theme.font(main.settings, 9))
        self._file_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._file_btn.clicked.connect(self._browse_image)
        brow.addWidget(self._file_btn)
        self._color_btn = QPushButton()
        self._color_btn.setFixedSize(34, 26)
        self._color_btn.setToolTip("选择纯色背景")
        self._color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._color_btn.clicked.connect(self._pick_color)
        brow.addWidget(self._color_btn)
        v.addLayout(brow)

        # ---- 动态壁纸开关 ----
        arow = QHBoxLayout()
        arow.setSpacing(8)
        self._anim_cb = QCheckBox("动态背景（缓慢漂移）")
        self._anim_cb.setFont(theme.font(main.settings, 10))
        self._anim_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self._anim_cb.setChecked(bool(self._gp().get("animated", True)))
        self._anim_cb.toggled.connect(self._on_anim_toggled)
        arow.addWidget(self._anim_cb)
        arow.addStretch(1)
        v.addLayout(arow)

        # 两列紧凑布局：弹层停在右下日志空白区，避免遮住队列操作。
        self._sliders = {}
        effects = QHBoxLayout()
        effects.setSpacing(20)
        columns = (QVBoxLayout(), QVBoxLayout())
        for column in columns:
            column.setSpacing(8)
            effects.addLayout(column, 1)
        rows = (
            ("模糊", 2, 24, "blur", lambda x: "%d px" % x),
            ("边缘折射", 0, 60, "magnify", lambda x: "%d%%" % x),
            ("边缘色散", 0, 30, "aberration", lambda x: "%d%%" % x),
            ("玻璃浓度", 30, 100, "opacity", lambda x: "%d%%" % x),
            ("边缘高光", 0, 200, "fresnel", lambda x: "%d%%" % x),
            ("圆角", 0, 36, "radius", lambda x: "%d px" % x),
            ("亮度", 0, 20, "bright", lambda x: "%d%%" % x),
        )
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._apply)
        for index, (name, mn, mx, key, fmt) in enumerate(rows):
            row = QHBoxLayout()
            row.setSpacing(6)
            lbl = QLabel(name)
            lbl.setFont(theme.font(main.settings, 10))
            lbl.setFixedWidth(70)
            row.addWidget(lbl)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(mn, mx)
            slider.setValue(self._to_slider(key,
                           self._gp().get(key, _GLASS_DEFAULTS[key])))
            slider.setCursor(Qt.CursorShape.PointingHandCursor)
            val = QLabel(fmt(slider.value()))
            val.setFont(theme.mono_font(main.settings, 9))
            val.setFixedWidth(46)
            val.setAlignment(Qt.AlignmentFlag.AlignRight |
                             Qt.AlignmentFlag.AlignVCenter)
            slider.valueChanged.connect(
                lambda x, k=key, f=fmt, l=val: (
                    self._gp().__setitem__(k, self._from_slider(k, x)),
                    l.setText(f(x)), self._timer.start()))
            row.addWidget(slider, 1)
            row.addWidget(val)
            columns[0 if index < 4 else 1].addLayout(row)
            self._sliders[key] = (slider, val, fmt)
        columns[1].addStretch(1)
        v.addLayout(effects)

        foot = QHBoxLayout()
        hint = QLabel("即时生效并自动记忆")
        hint.setFont(theme.font(main.settings, 9))
        hint.setStyleSheet("color:%s;" % theme.current(main.settings)["sub"])
        foot.addWidget(hint)
        foot.addStretch(1)
        reset = QPushButton("恢复默认")
        reset.setProperty("class", "ghost")
        reset.setFont(theme.font(main.settings, 9))
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(self._reset_defaults)
        foot.addWidget(reset)
        v.addLayout(foot)
        self._sync_buttons()

    # ---- 参数读写 ----
    def _gp(self):
        return self._main.settings.setdefault("glass", {})

    def _to_slider(self, key, value):
        try:
            v = float(value)
        except Exception:
            v = _GLASS_DEFAULTS[key]
        if key in ("blur", "radius"):
            return int(round(v))
        if key == "opacity":
            return int(round(v * 100))
        if key in ("fresnel", "magnify", "aberration", "bright"):
            return int(round(v * 100))
        return int(v)

    def _from_slider(self, key, x):
        if key in ("blur", "radius"):
            return float(x)
        return x / 100.0

    def _on_anim_toggled(self, on):
        self._gp()["animated"] = bool(on)
        self._apply()

    def _sync_buttons(self):
        gp = self._gp()
        self._file_btn.setVisible(gp.get("wp") == "图片")
        self._color_btn.setVisible(gp.get("wp") == "纯色")
        self._anim_cb.setEnabled(gp.get("wp") not in ("图片", "纯色"))
        self._color_btn.setStyleSheet(
            "QPushButton { background:%s; border:1px solid rgba(255,255,255,60%%);"
            " border-radius:6px; }" % gp.get("solid", "#DCE4F5"))

    def sync(self):
        """从 settings 重读并刷新控件(打开面板/外部改动后)。"""
        gp = self._gp()
        wp = gp.get("wp", "极光")
        self._bg_combo.blockSignals(True)
        self._bg_combo.setCurrentText(wp if wp in ("极光", "落日金", "青雾",
                                                   "图片", "纯色") else "极光")
        self._bg_combo.blockSignals(False)
        self._anim_cb.blockSignals(True)
        self._anim_cb.setChecked(bool(gp.get("animated", True)))
        self._anim_cb.blockSignals(False)
        for key, (slider, val, fmt) in self._sliders.items():
            slider.blockSignals(True)
            slider.setValue(self._to_slider(key, gp.get(key, _GLASS_DEFAULTS[key])))
            val.setText(fmt(slider.value()))
            slider.blockSignals(False)
        self._sync_buttons()

    # ---- 行为 ----
    def _on_bg_changed(self, text):
        self._gp()["wp"] = text
        self._sync_buttons()
        self._apply()

    def _browse_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择背景图片", "",
            "图片 (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not path:
            return
        self._gp()["custom"] = path
        self._gp()["wp"] = "图片"
        self._bg_combo.blockSignals(True)
        self._bg_combo.setCurrentText("图片")
        self._bg_combo.blockSignals(False)
        self._sync_buttons()
        self._apply()

    def _pick_color(self):
        c = QColorDialog.getColor(QColor(self._gp().get("solid", "#DCE4F5")),
                                  self, "选择纯色背景")
        if not c.isValid():
            return
        self._gp()["solid"] = c.name()
        self._sync_buttons()
        self._apply()

    def _reset_defaults(self):
        self._gp().clear()
        self._gp().update(_GLASS_DEFAULTS)
        self.sync()
        self._apply()

    def _apply(self):
        self._main.save_settings_soon()
        self.changed.emit()   # 主窗口失效缓存并重绘
