# -*- coding: utf-8 -*-
"""液态玻璃调参面板:运行条右下角圆钮点出的浮动玻璃卡。

滑杆实时改 settings["glass"](blur/saturate/magnify/aberration/tint),
壁纸可选预设(极光/落日金/青雾)或自定义图片;全部改动经 GlassCard 的
共享 settings dict 即时生效,并由主窗口 save_settings_soon() 持久化。
"""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QVBoxLayout)

from ui_qt import theme
from ui_qt.glass import GlassCard, _GLASS_DEFAULTS, _PALETTES


class GlassTunePanel(GlassCard):
    """浮动调参面板(玻璃主题专用)。changed: 参数已写入 settings。"""

    changed = Signal()

    def __init__(self, main):
        super().__init__(main.settings, radius=14)
        self._main = main
        self.setFixedWidth(340)
        self.setAttribute(Qt.WA_StyledBackground, False)

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 14, 18, 14)
        v.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("液态玻璃")
        title.setFont(theme.font_display(main.settings, 13, True))
        head.addWidget(title)
        head.addStretch(1)
        reset = QPushButton("恢复默认")
        reset.setProperty("class", "ghost")
        reset.setFont(theme.font(main.settings, 9))
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(self._reset)
        head.addWidget(reset)
        v.addLayout(head)

        # ---- 壁纸 ----
        wrow = QHBoxLayout()
        wrow.setSpacing(8)
        wlbl = QLabel("壁纸")
        wlbl.setFont(theme.font(main.settings, 10))
        wrow.addWidget(wlbl)
        self._wp_combo = QComboBox()
        self._wp_combo.addItems(list(_PALETTES.keys()) + ["自定义"])
        self._wp_combo.setFont(theme.font(main.settings, 10))
        self._wp_combo.currentTextChanged.connect(self._on_wp_changed)
        wrow.addWidget(self._wp_combo, 1)
        self._browse_btn = QPushButton("…")
        self._browse_btn.setProperty("class", "ghost")
        self._browse_btn.setFont(theme.font(main.settings, 10))
        self._browse_btn.setFixedWidth(34)
        self._browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._browse_btn.setToolTip("选择自定义壁纸图片")
        self._browse_btn.clicked.connect(self._browse)
        wrow.addWidget(self._browse_btn)
        v.addLayout(wrow)

        # ---- 滑杆(名称/最小/最大/格式化/键) ----
        self._sliders = {}
        rows = (
            ("模糊", 2, 24, "blur", lambda x: "%d px" % x),
            ("饱和", 100, 220, "saturate", lambda x: "%d%%" % x),
            ("透镜", 0, 60, "magnify", lambda x: "%d%%" % x),
            ("色散", 0, 30, "aberration", lambda x: "%d%%" % x),
            ("白染", 0, 80, "tint", lambda x: "%d" % x),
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
            lbl.setFixedWidth(34)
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
                lambda x, k=key, f=fmt, l=val: (self._gp().__setitem__(k, self._from_slider(k, x)),
                                                l.setText(f(x)), self._timer.start()))
            row.addWidget(slider, 1)
            row.addWidget(val)
            v.addLayout(row)
            self._sliders[key] = (slider, val, fmt)

        hint = QLabel("改动即时生效并自动记忆")
        hint.setFont(theme.font(main.settings, 9))
        hint.setStyleSheet("color:%s;" % theme.current(main.settings)["sub"])
        v.addWidget(hint)

    # ---- 参数读写 ----
    def _gp(self):
        return self._main.settings.setdefault("glass", {})

    def _to_slider(self, key, value):
        try:
            v = float(value)
        except Exception:
            v = _GLASS_DEFAULTS[key]
        if key == "blur":
            return int(round(v))
        if key == "saturate":
            return int(round(v * 100))
        if key == "magnify":
            return int(round(v * 100))
        if key == "aberration":
            return int(round(v * 100))
        return int(v)

    def _from_slider(self, key, x):
        if key == "blur":
            return float(x)
        return x / 100.0

    def sync(self):
        """从 settings 重读并刷新控件(主题切换/外部改动后)。"""
        gp = self._gp()
        wp = gp.get("wp", "极光")
        self._wp_combo.blockSignals(True)
        self._wp_combo.setCurrentText(wp if wp in _PALETTES or wp == "自定义" else "极光")
        self._wp_combo.blockSignals(False)
        for key, (slider, val, fmt) in self._sliders.items():
            slider.blockSignals(True)
            slider.setValue(self._to_slider(key, gp.get(key, _GLASS_DEFAULTS[key])))
            val.setText(fmt(slider.value()))
            slider.blockSignals(False)

    # ---- 行为 ----
    def _on_wp_changed(self, text):
        self._gp()["wp"] = text
        self._apply()

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择壁纸图片", "",
            "图片 (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not path:
            return
        self._gp()["custom"] = path
        self._gp()["wp"] = "自定义"
        self._wp_combo.blockSignals(True)
        self._wp_combo.setCurrentText("自定义")
        self._wp_combo.blockSignals(False)
        self._apply()

    def _reset(self):
        self._main.settings["glass"] = dict(_GLASS_DEFAULTS)
        self.sync()
        self._apply()

    def _apply(self):
        self._main.save_settings_soon()
        self.changed.emit()   # 主窗口失效缓存并重绘
