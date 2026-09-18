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
    """两次下采样-上采样 ping-pong,近似高斯(比单程盒式平滑得多)。"""
    if radius_px < 2:
        return pm
    f = max(2, int(round(radius_px / 3)))
    small = pm.scaled(max(1, pm.width() // f), max(1, pm.height() // f),
                      Qt.AspectRatioMode.IgnoreAspectRatio,
                      Qt.TransformationMode.SmoothTransformation)
    mid = small.scaled(pm.width(), pm.height(),
                       Qt.AspectRatioMode.IgnoreAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
    small2 = mid.scaled(max(1, pm.width() // f), max(1, pm.height() // f),
                        Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)
    return small2.scaled(pm.width(), pm.height(),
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


def material(widget, radius, blur_px=10.0, saturate=1.4, magnify=0.5, aberration=0.12):
    """面板后方的液态玻璃材质 → QPixmap(物理像素,已设 DPR)。

    rdev/liquid-glass-react standard 模式等价(源码逆向结论):
    1. 采样面板足迹(含模糊出血 margin);
    2. blur(~10px 等效)+ saturate(140%)——玻璃比背景更亮更艳靠这两步,
       不叠任何白色;
    3. 全域线性斜坡位移(rdev standard 贴图 R255→0/B255→0 的线性 ramp,
       负 scale → 采样坐标向中心收敛 = 均匀放大透镜,边缘因 clamp 弯折;
       贴图的"边缘掩码"在原库中实际失效,位移作用于全域);
    4. RGB 三通道位移量错位 ±aberration 产生色散;
    5. 半分辨率计算 + 按几何缓存;无 numpy 时退化为纯模糊玻璃。
    """
    win = widget.window()
    dpr = widget.devicePixelRatioF()
    origin = widget.mapTo(win, QPoint(0, 0))
    # 材质是模糊的:位置按 8px 网格吸附,滚动/微动不至于每像素重算
    gx = origin.x() // 8 * 8
    gy = origin.y() // 8 * 8
    key = ("mat", gx, gy, widget.width(), widget.height(), round(dpr, 2), int(radius))
    pm = getattr(widget, "_glass_mat", None)
    if pm is not None and getattr(widget, "_glass_mat_key", None) == key:
        return pm

    scale = dpr * 0.5                     # 半分辨率(玻璃是模糊的)
    w = max(4, int(widget.width() * scale))
    h = max(4, int(widget.height() * scale))
    src = wallpaper(win.size(), dpr)

    # 1) 足迹采样 + 模糊出血 margin(margin 只为模糊边缘不发黑)
    m = int(blur_px * dpr * 0.5) + 2
    sr = (QRectF(origin.x() * dpr - m, origin.y() * dpr - m,
                 widget.width() * dpr + 2 * m, widget.height() * dpr + 2 * m)
          .intersected(QRectF(src.rect()))
          .adjusted(0.5, 0.5, -0.5, -0.5).toAlignedRect().intersected(src.rect()))
    region = _blur(src.copy(sr), blur_px * dpr * 0.5)
    arr = None
    if _np is not None:
        arr = _qimage_to_np(region.toImage())
        lum = (arr[..., 0] * 0.299 + arr[..., 1] * 0.587 + arr[..., 2] * 0.114)[..., None]
        arr = lum + (arr - lum) * saturate
        arr[..., 3] = 255.0

    mo = int(m * scale)
    out = QPixmap.fromImage(_np_to_qimage(arr)) if arr is not None else region
    out = out.scaled(w + 2 * mo, h + 2 * mo,
                     Qt.AspectRatioMode.IgnoreAspectRatio,
                     Qt.TransformationMode.SmoothTransformation)
    out = out.copy(mo, mo, w, h)          # 裁出足迹:位移在足迹内采样并 clamp

    # 2) 全域线性透镜位移 + 三通道色散(numpy)
    if _np is not None and w >= 16 and h >= 16:
        img = _qimage_to_np(out.toImage())
        hh, ww = img.shape[:2]
        ys, xs = _np.mgrid[0:hh, 0:ww].astype(_np.float32)
        # rdev standard 等价:off = strength·(ramp),ramp ∈ [+1,-1] 线性斜坡
        s = _np.clip(min(ww, hh) * magnify, 8, 40)     # 半程位移(半分辨率 px)
        ramp_x = (0.5 - xs / ww) * 2.0                 # 左 +1 → 右 -1
        ramp_y = (0.5 - ys / hh) * 2.0                 # 上 +1 → 下 -1
        chan = []
        for k in (0.0, 0.5, 1.0):                      # R/G/B 相对位移系数
            f = s * (1.0 - aberration * k)
            sx = _np.clip(xs + ramp_x * f, 0, ww - 1.001)
            sy = _np.clip(ys + ramp_y * f, 0, hh - 1.001)
            chan.append(_bilinear(img, sx, sy))
        img[..., 0] = chan[0][..., 0]
        img[..., 1] = chan[1][..., 1]
        img[..., 2] = chan[2][..., 2]
        img[..., 3] = 255.0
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


def _paint_glass(widget, p, radius, tint_alpha=30, gloss=True):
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
        g.setColorAt(0.0, QColor(255, 255, 255, 90))
        g.setColorAt(0.30, QColor(255, 255, 255, 0))
        g.setColorAt(0.85, QColor(255, 255, 255, 0))
        g.setColorAt(1.0, QColor(255, 255, 255, 40))
        p.fillRect(widget.rect(), g)
    p.restore()
    # 高光棱边(rdev 复刻):1.5px 渐变环 + 1px 亮环(双层叠加)
    # + 顶缘内发光带 + 底缘内暗线 + 外缘暗细线
    if rad > 0:
        rim1 = QLinearGradient(rect.topLeft(), rect.bottomRight())
        rim1.setColorAt(0.0, QColor(255, 255, 255, 150))
        rim1.setColorAt(0.5, QColor(255, 255, 255, 55))
        rim1.setColorAt(1.0, QColor(255, 255, 255, 120))
        p.setPen(QPen(QBrush(rim1), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.75, 0.75, -0.75, -0.75),
                          max(0.0, rad - 1), max(0.0, rad - 1))
        rim2 = QLinearGradient(rect.topLeft(), rect.bottomRight())
        rim2.setColorAt(0.0, QColor(255, 255, 255, 210))
        rim2.setColorAt(0.5, QColor(255, 255, 255, 70))
        rim2.setColorAt(1.0, QColor(255, 255, 255, 150))
        p.setPen(QPen(QBrush(rim2), 1.0))
        p.drawRoundedRect(rect.adjusted(0.4, 0.4, -0.4, -0.4),
                          max(0.0, rad - 0.6), max(0.0, rad - 0.6))
        top = QLinearGradient(0, 0, 0, 6)
        top.setColorAt(0.0, QColor(255, 255, 255, 130))
        top.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(top))
        p.setClipPath(path)
        p.drawRect(QRectF(rect.left(), rect.top(), rect.width(), 6))
        bot = QLinearGradient(0, rect.bottom() - 5, 0, rect.bottom())
        bot.setColorAt(0.0, QColor(0, 0, 0, 0))
        bot.setColorAt(1.0, QColor(40, 20, 60, 46))
        p.setBrush(QBrush(bot))
        p.drawRect(QRectF(rect.left(), rect.bottom() - 5, rect.width(), 5))
        p.setClipping(False)
        p.setPen(QPen(QColor(60, 40, 90, 50), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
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
