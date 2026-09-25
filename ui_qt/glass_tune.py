# -*- coding: utf-8 -*-
"""液态玻璃调参面板与悬浮小球入口。

GlassBall:固定在窗口右下角的悬浮圆形玻璃小球(不随内容滚动),点击
弹出/收起 GlassTunePanel;GlassTunePanel:六参数滑杆(模糊/扭曲置换/
色差/透明度/菲涅尔高光/圆角)+ 背景三模式(预设流光/图片/纯色),
全部写入 settings["glass"] 由主窗口 save_settings_soon() 持久化。
"""
from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QColorDialog,
                               QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QVBoxLayout)

from ui_qt import theme
from ui_qt.glass import GlassCard, _GLASS_DEFAULTS, _PALETTES


class GlassBall(QAbstractButton):
    """悬浮圆形玻璃小球(调参入口):玻璃材质 + 三道滑杆图标。"""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings or {}
        self.setFixedSize(48, 48)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("液态玻璃调参")
        self.setAttribute(Qt.WA_StyledBackground, False)

    def paintEvent(self, ev):
        from ui_qt import glass
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        glass._paint_glass(self, p)   # 方形 + 半径 clamp = 圆
        # 三道滑杆图标(调节隐喻),颜色随主题前景
        t = theme.current(self._settings)
        p.setPen(QPen(QColor(t["fg"]), 2, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap))
        cy = self.height() / 2
        for i, frac in enumerate((0.62, 0.38, 0.55)):
            y = cy + (i - 1) * 8
            x0, x1 = 13.0, self.width() - 13.0
            xd = x0 + (x1 - x0) * frac
            p.drawLine(int(x0), int(y), int(xd), int(y))
            p.setBrush(QColor(t["fg"]))
            p.drawEllipse(QRect(xd - 3.5, y - 3.5, 7, 7))
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.end()


class GlassTunePanel(GlassCard):
    """浮动调参面板(玻璃主题专用)。changed: 参数已写入 settings。"""

    changed = Signal()

    def __init__(self, main):
        super().__init__(main.settings, radius=14)
        self._main = main
        self.setFixedWidth(348)
        self.setAttribute(Qt.WA_StyledBackground, False)

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 14, 18, 14)
        v.setSpacing(10)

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
        self._anim_cb = QCheckBox("动态壁纸(柔光缓慢漂移)")
        self._anim_cb.setFont(theme.font(main.settings, 10))
        self._anim_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self._anim_cb.setChecked(bool(self._gp().get("animated", True)))
        self._anim_cb.toggled.connect(self._on_anim_toggled)
        arow.addWidget(self._anim_cb)
        arow.addStretch(1)
        v.addLayout(arow)

        # ---- 滑杆(名称/最小/最大/键/格式化) ----
        self._sliders = {}
        rows = (
            ("模糊", 2, 24, "blur", lambda x: "%d px" % x),
            ("扭曲", 0, 60, "magnify", lambda x: "%d%%" % x),
            ("色差", 0, 30, "aberration", lambda x: "%d%%" % x),
            ("透明度", 30, 100, "opacity", lambda x: "%d%%" % x),
            ("菲涅尔", 0, 200, "fresnel", lambda x: "%d%%" % x),
            ("圆角", 0, 36, "radius", lambda x: "%d px" % x),
            ("亮度", 0, 20, "bright", lambda x: "%d%%" % x),
        )
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._apply)
        for name, mn, mx, key, fmt in rows:
            row = QHBoxLayout()
            row.setSpacing(8)
            lbl = QLabel(name)
            lbl.setFont(theme.font(main.settings, 10))
            lbl.setFixedWidth(46)
            row.addWidget(lbl)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(mn, mx)
            slider.setValue(self._to_slider(key,
                           self._gp().get(key, _GLASS_DEFAULTS[key])))
            slider.setCursor(Qt.CursorShape.PointingHandCursor)
            val = QLabel(fmt(slider.value()))
            val.setFont(theme.mono_font(main.settings, 9))
            val.setFixedWidth(48)
            val.setAlignment(Qt.AlignmentFlag.AlignRight |
                             Qt.AlignmentFlag.AlignVCenter)
            slider.valueChanged.connect(
                lambda x, k=key, f=fmt, l=val: (
                    self._gp().__setitem__(k, self._from_slider(k, x)),
                    l.setText(f(x)), self._timer.start()))
            row.addWidget(slider, 1)
            row.addWidget(val)
            v.addLayout(row)
            self._sliders[key] = (slider, val, fmt)

        hint = QLabel("改动即时生效并自动记忆")
        hint.setFont(theme.font(main.settings, 9))
        hint.setStyleSheet("color:%s;" % theme.current(main.settings)["sub"])
        v.addWidget(hint)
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

    def _apply(self):
        self._main.save_settings_soon()
        self.changed.emit()   # 主窗口失效缓存并重绘
