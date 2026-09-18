# -*- coding: utf-8 -*-
"""液态玻璃主题的壁纸与玻璃材质(复刻 rdev/liquid-glass-react 的实现链路)。

rdev 组件的材质链(MIT 源码分析):
  backdrop-filter: blur(~6px) saturate(140-180%)        ← 玻璃=更亮更饱和的背景
  SVG filter: 边缘环带 feDisplacementMap(负向采样→边缘把外部内容
              放大弯入) + 三通道错位色散(仅边缘,中心干净) + 微模糊
  外观: 大软投影(0 12px 40px rgba(0,0,0,.25)) + 胶囊圆角 + 内容保持锐利

Qt 侧等价实现:
  material(): 取面板后方壁纸区域 → Qt 平滑缩放模糊 → numpy 提饱和/提亮
              → 圆角矩形 SDF 只在边缘环带做内向位移采样 + RGB 三通道
              错位色散 → 半分辨率计算并缓存(玻璃本身是模糊的,无损观感)。
  GlassCanvas: 主窗口中央画布(整面壁纸)。
  GlassCard:   通用玻璃卡(队列卡/侧栏),非玻璃主题回退 QSS 平板。
  GlassPanel:  控制层浮动胶囊玻璃(底部运行条)。
"""
import weakref

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import QFrame, QWidget

try:
    import numpy as _np
except Exception:   # 无 numpy 时退化为无位移的模糊玻璃
    _np = None

_CACHE = {}
_CACHE_MAX = 8


def _blob(p, w, h, cx, cy, r, rgba):
    """往壁纸上叠一枚柔光色斑(径向渐变,中心实、边缘透明)。"""
    rr = r * max(w, h)
    g = QRadialGradient(cx * w, cy * h, rr)
    g.setColorAt(0.0, QColor(rgba[0], rgba[1], rgba[2], rgba[3]))
    g.setColorAt(1.0, QColor(rgba[0], rgba[1], rgba[2], 0))
    p.setBrush(QBrush(g))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QRectF(cx * w - rr, cy * h - rr, rr * 2, rr * 2))


# 大型柔光:多色相大半径色斑,全平滑无硬边(梦感流光)
_BLOBS = (
    (0.16, 0.18, 0.46, (196, 120, 235, 190)),   # 紫罗兰(左上)
    (0.88, 0.16, 0.50, (250, 140, 130, 180)),   # 珊瑚(右上)
    (0.10, 0.86, 0.46, (110, 130, 245, 185)),   # 靛蓝(左下)
    (0.64, 0.96, 0.48, (90, 170, 250, 175)),    # 天蓝(下中)
    (0.50, 0.44, 0.40, (255, 170, 205, 150)),   # 玫粉(中央)
    (0.30, 0.70, 0.36, (150, 165, 250, 140)),   # 蓝紫(中下)
    (0.78, 0.46, 0.30, (255, 200, 150, 110)),   # 蜜桃(右中)
)


def wallpaper(size, dpr, vivid=True):
    """全幅流光壁纸:亮天空 + 深紫地平线剪影带 + 雾状下景。

    结构参照 rdev card.png('亮背景 + 暗色剪影横穿玻璃边缘'):头卡底缘与
    队列卡顶缘恰好横穿地平线带,位移折射才有高对比内容可弯折。
    """
    key = (int(size.width()), int(size.height()), round(dpr, 2))
    pm = _CACHE.get(key)
    if pm is not None:
        return pm
    pm = QPixmap(int(size.width() * dpr), int(size.height() * dpr))
    pm.setDevicePixelRatio(dpr)
    w, h = size.width(), size.height()
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    # 1) 天空(上 45%):暖白 → 淡紫
    sky = QLinearGradient(0, 0, 0, h)
    sky.setColorAt(0.0, QColor("#F2E7DC"))
    sky.setColorAt(0.28, QColor("#DCC8EC"))
    sky.setColorAt(0.45, QColor("#B9AEE8"))
    p.fillRect(0, 0, w, h, sky)
    # 2) 彩色柔光(中景色相)
    for cx, cy, r, rgba in _BLOBS:
        _blob(p, w, h, cx, cy, r, rgba)
    # 3) 地平线剪影带(y 0.30-0.42,两层,上缘清晰下缘渐隐)
    for y0, amp, color in ((0.31, 0.020, (110, 92, 160, 205)),
                           (0.365, 0.015, (140, 120, 185, 140))):
        band_path = QPainterPath()
        band_path.moveTo(-0.02 * w, y0 * h)
        band_path.cubicTo(0.30 * w, (y0 - amp) * h, 0.65 * w, (y0 + amp) * h,
                          1.02 * w, (y0 - amp * 0.5) * h)
        band_path.lineTo(1.02 * w, (y0 + 0.10) * h)
        band_path.lineTo(-0.02 * w, (y0 + 0.10) * h)
        band_path.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(*color))
        p.drawPath(band_path)
    # 4) 下景雾化(浅紫,把下半部托回中亮度)
    haze = QLinearGradient(0, 0.42 * h, 0, h)
    haze.setColorAt(0.0, QColor(214, 200, 240, 0))
    haze.setColorAt(0.5, QColor(214, 200, 240, 150))
    haze.setColorAt(1.0, QColor(222, 208, 244, 190))
    p.fillRect(0, 0, w, h, haze)
    # 5) 中央轻提亮
    lg = QRadialGradient(w * 0.5, h * 0.40, max(w, h) * 0.40)
    lg.setColorAt(0.0, QColor(255, 255, 255, 36))
    lg.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.setBrush(QBrush(lg))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QRectF(-w * 0.25, -h * 0.25, w * 1.5, h * 1.5))
    p.end()
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[key] = pm
    return pm


# 设置页主题卡迷你预览用的壁纸缩影(QSS 渐变近似,免自绘控件)
MINI_QSS = ("qlineargradient(x1:0,y1:0,x2:1,y2:1,"
            "stop:0 #F9B8D0,stop:0.35 #D3BEF7,stop:0.68 #A9CBF9,stop:1 #FAD3B8)")


# ================= 玻璃材质(模糊+饱和+边缘位移折射+色散) =================

def _blur(pm, radius_px):
    """平滑缩放近似高斯模糊(下采样再上采样)。"""
    if radius_px < 2:
        return pm
    f = max(2, int(round(radius_px / 2.5)))
    small = pm.scaled(max(1, pm.width() // f), max(1, pm.height() // f),
                      Qt.AspectRatioMode.IgnoreAspectRatio,
                      Qt.TransformationMode.SmoothTransformation)
    return small.scaled(pm.width(), pm.height(),
                        Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)


def _qimage_to_np(img):
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    h, w, bpl = img.height(), img.width(), img.bytesPerLine()
    buf = img.constBits()
    arr = _np.frombuffer(buf, dtype=_np.uint8, count=bpl * h).reshape(h, bpl)
    return arr[:, :w * 4].reshape(h, w, 4).astype(_np.float32)


def _np_to_qimage(arr):
    h, w = arr.shape[:2]
    data = _np.ascontiguousarray(arr.clip(0, 255).astype(_np.uint8)).tobytes()
    return QImage(data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()


def _bilinear(img, X, Y):
    """在 float 坐标 X,Y 上对 h×w×c 图像做双线性采样。

    X/Y 允许带尾随单维(如 h×w×1);返回与 X 形状去尾后一致的 h×w 结果
    或 X 形状的 (…,c) 结果——注意不要在这里再扩一维,否则通道赋值会因
    形状不匹配抛 ValueError(曾导致材质静默回退)。
    """
    h, w = img.shape[:2]
    X = X.reshape(X.shape[:2] if X.ndim == 3 else X.shape)
    Y = Y.reshape(Y.shape[:2] if Y.ndim == 3 else Y.shape)
    x0 = _np.clip(_np.floor(X).astype(_np.int32), 0, w - 2)
    y0 = _np.clip(_np.floor(Y).astype(_np.int32), 0, h - 2)
    fx = (X - x0)[..., None]   # (h,w,1): 与颜色数组 (h,w,c) 广播
    fy = (Y - y0)[..., None]
    c00 = img[y0, x0]
    c10 = img[y0, x0 + 1]
    c01 = img[y0 + 1, x0]
    c11 = img[y0 + 1, x0 + 1]
    return (c00 * (1 - fx) * (1 - fy) + c10 * fx * (1 - fy) +
            c01 * (1 - fx) * fy + c11 * fx * fy)


def material(widget, radius, blur_px=12.0, saturate=1.30, brighten=0.08,
             band_frac=0.14, strength_frac=0.15):
    """面板后方的液态玻璃材质 → QPixmap(物理像素,已设 DPR)。

    链路对照 rdev/liquid-glass-react:
    1. 采样面板后方壁纸(向外扩 margin,供边缘位移取样);
    2. 模糊(backdrop blur)+ 提饱和 + 提亮(玻璃比背景亮而艳);
    3. 仅边缘环带做位移采样(圆角矩形 SDF 距离场,内向采样=边缘放大弯折
       外部内容)+ RGB 三通道错位色散;中心保持干净;
    4. 半分辨率计算(材质本身模糊,观感无损),按几何缓存。
    无 numpy 时跳过位移,退化为模糊+饱和玻璃。
    """
    win = widget.window()
    dpr = widget.devicePixelRatioF()
    origin = widget.mapTo(win, QPoint(0, 0))
    # 材质是模糊的:位置按 8px 网格吸附,滚动/微动不至于每像素重算
    gx = origin.x() // 8 * 8
    gy = origin.y() // 8 * 8
    key = ("mat", gx, gy, widget.width(), widget.height(), round(dpr, 2))
    pm = getattr(widget, "_glass_mat", None)
    if pm is not None and getattr(widget, "_glass_mat_key", None) == key:
        return pm

    scale = dpr * 0.5                     # 半分辨率(玻璃是模糊的)
    w = max(4, int(widget.width() * scale))
    h = max(4, int(widget.height() * scale))
    margin = max(12.0, min(widget.width(), widget.height()) * 0.30)
    src = wallpaper(win.size(), dpr)

    # 1) 采样区域(物理像素,含 margin)
    ex = margin * dpr
    sr = (QRectF(origin.x() * dpr - ex, origin.y() * dpr - ex,
                 widget.width() * dpr + 2 * ex, widget.height() * dpr + 2 * ex)
          .intersected(QRectF(src.rect()))
          .adjusted(0.5, 0.5, -0.5, -0.5).toAlignedRect().intersected(src.rect()))
    region = src.copy(sr)
    # 2) 模糊 + 饱和 + 提亮
    region = _blur(region, blur_px * dpr * 0.5)
    arr = None
    if _np is not None:
        arr = _qimage_to_np(region.toImage())
        lum = (arr[..., 0] * 0.299 + arr[..., 1] * 0.587 + arr[..., 2] * 0.114)[..., None]
        arr = lum + (arr - lum) * saturate
        arr = arr + (255.0 - arr) * brighten
        arr[..., 3] = 255.0

    out = QPixmap.fromImage(_np_to_qimage(arr)) if arr is not None else region
    out = out.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio,
                     Qt.TransformationMode.SmoothTransformation)

    # 3) 边缘环带位移 + 色散(numpy)
    if _np is not None and w >= 16 and h >= 16:
        img = _qimage_to_np(out.toImage())
        hh, ww = img.shape[:2]
        r = min(radius * scale, min(ww, hh) / 2 - 1)
        # 圆角矩形 SDF(内正):iq 公式 sd = len(max(q,0)) + min(max(qx,qy),0) - r
        ys, xs = _np.mgrid[0:hh, 0:ww].astype(_np.float32)
        qx = _np.abs(xs - ww / 2) - (ww / 2 - r)
        qy = _np.abs(ys - hh / 2) - (hh / 2 - r)
        ax, ay = _np.maximum(qx, 0), _np.maximum(qy, 0)
        sd = _np.sqrt(ax * ax + ay * ay) + _np.minimum(_np.maximum(qx, qy), 0) - r
        dist = -sd                                  # 边距(内正,边界为 0)
        band = _np.clip(min(ww, hh) * band_frac, 8, 44)
        f = _np.clip(1 - dist / band, 0, 1) ** 1.5  # 环带强度(边缘 1 → 内 0)
        # 内向法线 = 距离场梯度的反方向(数值梯度)
        gy, gx = _np.gradient(_np.where(dist > -band * 2, dist, 0.0))
        gn = _np.sqrt(gx * gx + gy * gy) + 1e-6
        nx, ny = gx / gn, gy / gn                   # 远离边界(向内)
        strength = _np.clip(min(ww, hh) * strength_frac, 10, 30)
        ca = strength * 0.08                        # 色散:三通道错位
        base_x = xs[..., None]
        base_y = ys[..., None]
        fx_ = (f * nx)[..., None]
        fy_ = (f * ny)[..., None]
        # 采样坐标:边缘向外(负法线)——把面板外的壁纸压进棱边,外缘放大弯折
        # 外部内容(rdev 负 scale 的 feDisplacementMap 观感);中心保持干净。
        rch = _bilinear(img, base_x - fx_ * (strength + ca), base_y - fy_ * (strength + ca))[..., 0]
        gch = _bilinear(img, base_x - fx_ * strength, base_y - fy_ * strength)[..., 1]
        bch = _bilinear(img, base_x - fx_ * (strength - ca), base_y - fy_ * (strength - ca))[..., 2]
        img[..., 0], img[..., 1], img[..., 2] = rch, gch, bch
        # 环带轻微模糊,柔化色散接缝与采样条痕(rdev: feGaussianBlur 0.3-0.5)
        edge = (f > 0.02)
        if edge.any():
            soft = _blur(QPixmap.fromImage(_np_to_qimage(img)), 2.2 * scale)
            soft_np = _qimage_to_np(soft.toImage())
            m = (edge * f)[..., None]
            img = img * (1 - m * 0.8) + soft_np * (m * 0.8)
        out = QPixmap.fromImage(_np_to_qimage(img))

    out.setDevicePixelRatio(scale)
    widget._glass_mat_key = key
    widget._glass_mat = out
    return out


class GlassCanvas(QWidget):
    """主窗口中央画布:玻璃主题画整面壁纸,其余主题按主题底色填充。"""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings or {}
        # 全局 QSS 对 QWidget 的透明背景规则不得盖掉这里的自绘
        self.setAttribute(Qt.WA_StyledBackground, False)

    def paintEvent(self, ev):
        from ui_qt import theme
        t = theme.current(self._settings)
        p = QPainter(self)
        if t.get("wallpaper"):
            p.drawPixmap(self.rect(), wallpaper(self.size(), self.devicePixelRatioF()))
        else:
            p.fillRect(self.rect(), QColor(t["bg"]))
        p.end()


def _paint_glass(widget, p, radius, tint_alpha=26, gloss=True):
    """把 material() 画到 widget:圆角裁剪 + 轻白染 + 顶部高光 + 高光棱边。"""
    from ui_qt import theme
    t = theme.current(widget._settings)
    rect = QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
    rad = min(radius, min(widget.width(), widget.height()) / 2 - 1)
    path = QPainterPath()
    path.addRoundedRect(rect, max(0.0, rad), max(0.0, rad))
    p.save()
    p.setClipPath(path)
    try:
        pm = material(widget, radius)
        p.drawPixmap(QRect(0, 0, widget.width(), widget.height()), pm)
    except Exception:
        p.fillRect(widget.rect(), QColor(250, 248, 252, 235))   # 兜底乳白
    # 轻白染(亮度感主要来自材质的提饱和/提亮,白染只做轻微统一)
    p.fillRect(widget.rect(), QColor(255, 255, 255, tint_alpha))
    if gloss:
        g = QLinearGradient(0, 0, 0, widget.height())
        g.setColorAt(0.0, QColor(255, 255, 255, 64))
        g.setColorAt(0.30, QColor(255, 255, 255, 0))
        g.setColorAt(0.85, QColor(255, 255, 255, 0))
        g.setColorAt(1.0, QColor(255, 255, 255, 40))
        p.fillRect(widget.rect(), g)
    p.restore()
    # 高光棱边:左上受光最亮,右下弱反光 + 外缘暖灰细线
    if rad > 0:
        rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
        rim.setColorAt(0.0, QColor(255, 255, 255, 235))
        rim.setColorAt(0.45, QColor(255, 255, 255, 90))
        rim.setColorAt(1.0, QColor(255, 255, 255, 170))
        p.setPen(QPen(QBrush(rim), 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.7, 0.7, -0.7, -0.7),
                          max(0.0, rad - 1), max(0.0, rad - 1))
        p.setPen(QPen(QColor(110, 88, 140, 55), 1))
        p.drawRoundedRect(rect, rad, rad)
    else:
        # 方角卡(侧栏):右缘发丝高光分隔线
        p.setPen(QPen(QColor(255, 255, 255, 120), 1))
        p.drawLine(int(widget.width()) - 1, 0, int(widget.width()) - 1, widget.height() - 1)


class GlassCard(QFrame):
    """通用玻璃卡:玻璃主题自绘材质,其他主题回退全局 QSS 样式。"""

    def __init__(self, settings, radius=None, parent=None):
        super().__init__(parent)
        self._settings = settings or {}
        self._radius = radius
        self.setAttribute(Qt.WA_StyledBackground, False)

    def paintEvent(self, ev):
        from ui_qt import theme
        t = theme.current(self._settings)
        if t.get("wallpaper"):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            radius = self._radius if self._radius is not None else t.get("radius", 12)
            _paint_glass(self, p, radius)
            p.end()
        else:
            super().paintEvent(ev)


class GlassPanel(GlassCard):
    """控制层浮动胶囊玻璃(底部运行条):全胶囊圆角 + 玻璃材质。"""

    def paintEvent(self, ev):
        from ui_qt import theme
        t = theme.current(self._settings)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not t.get("wallpaper"):
            # 非玻璃主题:与原 QSS runbar 一致的平板观感
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t["card"]))
            p.drawRect(QRectF(self.rect()))
            p.setPen(QPen(theme.qcolor(t, "line"), 1))
            p.drawLine(0, 0, self.width() - 1, 0)
            p.end()
            return
        _paint_glass(self, p, 999, tint_alpha=22)
        p.end()
