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
import math
import os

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
_VERSION = 0          # 调参版本号:面板每次改动 +1,材质缓存键随之失效
_FRAME = 0            # 动画帧计数(动态壁纸漂移相位)
_ANIM_INTERVAL_MS = 700  # 准动态步进:全窗重绘 ~125ms,700ms 间隔占空比 ~18%,不卡交互

# 壁纸预设:每个变体一套 (天空渐变, 柔光色斑, 地平线带, 雾色)
# 结构参照 rdev card.png(亮背景+暗色剪影横穿玻璃边缘)
_PALETTES = {
    "极光": {
        "sky": ((0.0, "#F6ECEF"), (0.30, "#E9D9F2"), (0.60, "#CFD6F4"), (1.0, "#EFE3F0")),
        "blobs": (
            (0.16, 0.18, 0.46, (206, 148, 240, 165)),  # 紫罗兰(左上)
            (0.86, 0.16, 0.50, (250, 158, 138, 150)),  # 珊瑚(右上)
            (0.12, 0.84, 0.46, (150, 168, 246, 160)),  # 靛蓝(左下)
            (0.62, 0.96, 0.48, (140, 196, 250, 150)),  # 天蓝(下中)
            (0.50, 0.46, 0.42, (255, 190, 215, 120)),  # 玫粉(中央)
            (0.30, 0.56, 0.30, (110, 92, 168, 105)),   # 软暗斑1(紫灰,模糊后=柔和暗晕)
            (0.74, 0.34, 0.26, (98, 84, 150, 90)),     # 软暗斑2
        ),
        "haze": (222, 212, 240),
    },
    "落日金": {
        "sky": ((0.0, "#FDF3E0"), (0.30, "#F7E3C4"), (0.60, "#F0CFA8"), (1.0, "#F7E4D2")),
        "blobs": (
            (0.18, 0.20, 0.46, (250, 186, 126, 150)),
            (0.86, 0.16, 0.50, (246, 150, 142, 150)),
            (0.12, 0.86, 0.46, (228, 178, 212, 130)),
            (0.64, 0.94, 0.48, (250, 202, 140, 140)),
            (0.50, 0.46, 0.40, (255, 214, 170, 110)),
            (0.32, 0.58, 0.30, (128, 88, 92, 95)),     # 软暗斑(暖褐)
            (0.72, 0.30, 0.26, (110, 78, 84, 80)),
        ),
        "haze": (248, 232, 212),
    },
    "青雾": {
        "sky": ((0.0, "#EDF3F9"), (0.30, "#D8E5F3"), (0.60, "#BED4EC"), (1.0, "#E3EDF8")),
        "blobs": (
            (0.16, 0.18, 0.46, (166, 192, 238, 160)),
            (0.86, 0.16, 0.50, (162, 212, 240, 150)),
            (0.10, 0.86, 0.46, (140, 166, 226, 155)),
            (0.62, 0.96, 0.48, (178, 206, 244, 145)),
            (0.50, 0.46, 0.40, (222, 234, 252, 115)),
            (0.30, 0.58, 0.30, (86, 100, 138, 100)),   # 软暗斑(青灰)
            (0.74, 0.32, 0.26, (76, 92, 126, 85)),
        ),
        "haze": (218, 230, 246),
    },
}

# 调参默认值(settings["glass"] 缺省/缺键时回退)
_GLASS_DEFAULTS = {
    "blur": 10.0,       # 模糊 px
    "saturate": 1.4,    # 饱和倍率
    "magnify": 0.30,    # 扭曲置换(透镜位移,占短边比例)
    "aberration": 0.12, # 色差(三通道错位)
    "tint": 30,         # 白染 alpha(辅助)
    "opacity": 1.0,     # 玻璃透明度(材质绘制不透明度,越低越透)
    "bright": 0.08,     # 磨砂提亮(玻璃恒比背景亮一档)
    "fresnel": 1.0,     # 菲涅尔高光强度(棱边高光倍率)
    "radius": 12,       # 圆角大小(逻辑 px,>=短边一半即为胶囊)
    "wp": "极光",        # 背景:极光/落日金/青雾/图片/纯色
    "custom": "",       # 图片背景路径
    "solid": "#DCE4F5", # 纯色背景色值
    "animated": True,   # 动态壁纸:柔光色斑缓慢漂移
}
_WP_VARIANTS = ("极光", "落日金", "青雾", "图片", "纯色")


def glass_params(settings):
    """settings["glass"] → 完整参数 dict(缺键回退默认,类型强转)。"""
    gp = dict(_GLASS_DEFAULTS)
    gp.update((settings or {}).get("glass") or {})
    if gp.get("wp") == "自定义":
        gp["wp"] = "图片"   # 旧值兼容
    try:
        gp["blur"] = max(2.0, min(24.0, float(gp["blur"])))
        gp["saturate"] = max(1.0, min(2.2, float(gp["saturate"])))
        gp["magnify"] = max(0.0, min(0.6, float(gp["magnify"])))
        gp["aberration"] = max(0.0, min(0.3, float(gp["aberration"])))
        gp["tint"] = int(max(0, min(80, int(gp["tint"]))))
        gp["opacity"] = max(0.30, min(1.0, float(gp["opacity"])))
        gp["fresnel"] = max(0.0, min(2.0, float(gp["fresnel"])))
        gp["radius"] = int(max(0, min(36, int(gp["radius"]))))
        gp["bright"] = max(0.0, min(0.2, float(gp.get("bright", 0.08))))
        c = QColor(str(gp["solid"]))
        gp["solid"] = c.name() if c.isValid() else _GLASS_DEFAULTS["solid"]
        gp["animated"] = bool(gp.get("animated", True))
    except Exception:
        gp = dict(_GLASS_DEFAULTS)
    if gp["wp"] not in _WP_VARIANTS:
        gp["wp"] = "极光"   # 兼容旧值:"自定义" 视作"图片"
    return gp


def bump_version():
    """调参面板改动后调用:材质/壁纸缓存键全部失效。"""
    global _VERSION
    _VERSION += 1


def next_frame():
    """动态壁纸:推进一帧(玻璃画布定时器每 tick 调用)。"""
    global _FRAME
    _FRAME += 1


def current_frame():
    return _FRAME


def animating(settings):
    """是否需要动画(玻璃主题 + 开关开启)。"""
    return bool(glass_params(settings).get("animated"))


def _custom_image(path, size, dpr):
    """自定义壁纸:按 cover 方式铺满窗口;失败返回 None。"""
    try:
        img = QImage(path)
        if img.isNull():
            return None
        tw, th = int(size.width() * dpr), int(size.height() * dpr)
        s = max(tw / max(1, img.width()), th / max(1, img.height()))
        img = img.scaled(max(1, int(img.width() * s)), max(1, int(img.height() * s)),
                         Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                         Qt.TransformationMode.SmoothTransformation)
        x = max(0, (img.width() - tw) // 2)
        y = max(0, (img.height() - th) // 2)
        out = img.copy(x, y, min(img.width(), tw), min(img.height(), th))
        pm = QPixmap.fromImage(out)
        pm.setDevicePixelRatio(dpr)
        return pm
    except Exception:
        return None


_SPRITES = {}


def _blob_sprite(rgba):
    """柔光色斑精灵(256px 径向渐变,按色值缓存)——逐帧只做缩放贴图。"""
    sp = _SPRITES.get(rgba)
    if sp is None:
        size = 256
        sp = QPixmap(size, size)
        sp.fill(Qt.GlobalColor.transparent)
        pt = QPainter(sp)
        g = QRadialGradient(size / 2, size / 2, size / 2)
        g.setColorAt(0.0, QColor(rgba[0], rgba[1], rgba[2], rgba[3]))
        g.setColorAt(1.0, QColor(rgba[0], rgba[1], rgba[2], 0))
        pt.setBrush(QBrush(g))
        pt.setPen(Qt.PenStyle.NoPen)
        pt.drawEllipse(0, 0, size, size)
        pt.end()
        _SPRITES[rgba] = sp
    return sp


def _blob(p, w, h, cx, cy, r, rgba):
    """往壁纸上叠一枚柔光色斑(精灵缩放贴图,避免逐帧径向渐变)。"""
    rr = r * max(w, h)
    sp = _blob_sprite(rgba)
    p.drawPixmap(QRectF(cx * w - rr, cy * h - rr, rr * 2, rr * 2),
                 sp, QRectF(0, 0, sp.width(), sp.height()))


def wallpaper(size, dpr, vivid=True, settings=None, frame=None):
    """全幅流光壁纸:亮天空 + 地平线剪影带 + 雾状下景。

    变体/图片/纯色由 settings["glass"] 读取。frame 不为 None 时为动态
    模式:柔光色斑按多频正弦缓慢漂移(每帧重绘,不进缓存);None 为静态
    模式(缓存键含变体/自定义图 mtime/调参版本)。
    """
    gp = glass_params(settings)
    animated = frame is not None
    variant = gp["wp"]
    custom = gp.get("custom") or ""
    ckey = ""
    if not animated:
        if variant == "图片" and custom:
            try:
                ckey = "%s:%d" % (os.path.abspath(custom), int(os.path.getmtime(custom)))
            except Exception:
                ckey = custom
        elif variant == "纯色":
            ckey = gp["solid"]
    key = (int(size.width()), int(size.height()), round(dpr, 2), variant, ckey,
           _VERSION, frame if animated else -1)
    if not animated:
        pm = _CACHE.get(key)
        if pm is not None:
            return pm
    if variant == "纯色":
        c = QColor(gp["solid"])
        pm = QPixmap(int(size.width() * dpr), int(size.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(c)
        if not animated:
            _CACHE[key] = pm
        return pm
    if variant == "图片" and custom:
        pm = _custom_image(custom, size, dpr)
        if pm is not None:
            if not animated:
                _CACHE[key] = pm
            return pm
        variant = "极光"   # 图片加载失败回退
    pal = _PALETTES.get(variant, _PALETTES["极光"])
    pm = QPixmap(int(size.width() * dpr), int(size.height() * dpr))
    pm.setDevicePixelRatio(dpr)
    w, h = size.width(), size.height()
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    # 1) 天空(上 45%)
    sky = QLinearGradient(0, 0, 0, h)
    for stop, color in pal["sky"]:
        sky.setColorAt(stop, QColor(color))
    p.fillRect(0, 0, w, h, sky)
    # 2) 彩色柔光(中景色相;动态模式下多频正弦缓慢漂移)
    ph = float(frame or 0)
    for i, (cx, cy, r, rgba) in enumerate(pal["blobs"]):
        dx = 0.055 * math.sin(2 * math.pi * (ph * 0.010 + i * 0.37))
        dy = 0.045 * math.sin(2 * math.pi * (ph * 0.007 + i * 0.61))
        _blob(p, w, h, cx + dx, cy + dy, r, rgba)
    # 3) 下景雾化(把下半部托回中亮度)
    hz = pal["haze"]
    haze = QLinearGradient(0, 0.42 * h, 0, h)
    haze.setColorAt(0.0, QColor(hz[0], hz[1], hz[2], 0))
    haze.setColorAt(0.5, QColor(hz[0], hz[1], hz[2], 150))
    haze.setColorAt(1.0, QColor(hz[0], hz[1], hz[2], 190))
    p.fillRect(0, 0, w, h, haze)
    # 5) 中央轻提亮
    light = _blob_sprite((255, 255, 255, 36))
    lr = 0.40 * max(w, h)
    p.drawPixmap(QRectF(w * 0.5 - lr, h * 0.40 - lr, lr * 2, lr * 2),
                 light, QRectF(0, 0, light.width(), light.height()))
    p.end()
    if not animated:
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


def glass_bilinear(img, X, Y):
    """同 _bilinear;独立命名供位移路径使用(不经 _np 判定)。"""
    return _bilinear(img, X, Y)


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


def _blur_strong(pm, radius_px):
    """重度模糊:3 组下采样-上采样 ping-pong(6 次平滑缩放,≈高斯)。"""
    f = max(2, int(round(radius_px / 3)))
    cur = pm
    for _ in range(3):
        small = cur.scaled(max(1, cur.width() // f), max(1, cur.height() // f),
                           Qt.AspectRatioMode.IgnoreAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
        cur = small.scaled(pm.width(), pm.height(),
                           Qt.AspectRatioMode.IgnoreAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
    return cur


_BACKDROP_CACHE = {}
_GRID_CACHE = {}


def backdrop(size, dpr, settings=None, frame=None):
    """整窗共享磨砂层:壁纸 → 重模糊 → 提饱和 → 提亮,每帧一次,
    所有玻璃面从本层裁剪取用(替代"每面各跑一遍全管线")。
    物理分辨率 = size × dpr×0.5(磨砂无细节,半分辨率无损)。"""
    gp = glass_params(settings)
    animated = frame is not None
    variant = gp["wp"]
    ckey = ""
    if not animated and variant == "图片" and gp.get("custom"):
        try:
            ckey = "%s:%d" % (os.path.abspath(gp["custom"]),
                              int(os.path.getmtime(gp["custom"])))
        except Exception:
            ckey = gp["custom"]
    key = (int(size.width()), int(size.height()), round(dpr, 2),
           variant, ckey, gp["solid"], _VERSION, int(frame) if animated else -1)
    pm = _BACKDROP_CACHE.get(key)
    if pm is not None:
        return pm
    try:
        if variant == "纯色":
            c = QColor(gp["solid"])
            r = int(c.red() + (255 - c.red()) * gp["bright"])
            g = int(c.green() + (255 - c.green()) * gp["bright"])
            b = int(c.blue() + (255 - c.blue()) * gp["bright"])
            out = QPixmap(int(size.width() * dpr * 0.5),
                          int(size.height() * dpr * 0.5))
            out.setDevicePixelRatio(dpr * 0.5)
            out.fill(QColor(r, g, b))
        else:
            wall = wallpaper(size, dpr * 0.5, settings=settings,
                             frame=(frame if animated else None))
            out = _blur_strong(wall, gp["blur"] * dpr * 0.5)
            if _np is not None:
                arr = _qimage_to_np(out.toImage())
                lum = (arr[..., 0] * 0.299 + arr[..., 1] * 0.587 +
                       arr[..., 2] * 0.114)[..., None]
                arr = lum + (arr - lum) * gp["saturate"]
                arr = arr + (255.0 - arr) * gp["bright"]
                arr[..., 3] = 255.0
                out = QPixmap.fromImage(_np_to_qimage(arr))
    except Exception:
        import traceback
        traceback.print_exc()   # 静默回退曾掩盖画布缺失,必须留痕
        out = QPixmap(int(size.width() * dpr * 0.5),
                      int(size.height() * dpr * 0.5))
        out.setDevicePixelRatio(dpr * 0.5)
        out.fill(QColor("#EDEAF4"))
    if len(_BACKDROP_CACHE) >= 3:
        _BACKDROP_CACHE.clear()
    _BACKDROP_CACHE[key] = out
    return out


def material(widget, radius, magnify=None, aberration=None):
    """面板玻璃材质 = 从共享磨砂层 backdrop() 裁剪 + 每面透镜位移/色散。

    模糊/饱和/提亮已整窗烘焙一次(backdrop),本函数只做:
    1. 在 backdrop 上裁出面板足迹(含位移出血 margin);
    2. 全域线性斜坡位移(rdev standard 等价)+ RGB 三通道色散;
    3. 半分辨率输出,按几何缓存。无 numpy 时退化为纯裁剪。
    """
    gp = glass_params(getattr(widget, "_settings", None))
    radius = gp["radius"] if radius is None else int(radius)
    magnify = gp["magnify"] if magnify is None else float(magnify)
    aberration = gp["aberration"] if aberration is None else float(aberration)
    win = widget.window()
    dpr = widget.devicePixelRatioF()
    origin = widget.mapTo(win, QPoint(0, 0))
    bd_scale = dpr * 0.5
    gx, gy = origin.x() // 8 * 8, origin.y() // 8 * 8
    key = ("mat", _VERSION, _FRAME, gp["wp"], gx, gy,
           widget.width(), widget.height(), round(dpr, 2), int(radius))
    pm = getattr(widget, "_glass_mat", None)
    if pm is not None and getattr(widget, "_glass_mat_key", None) == key:
        return pm
    try:
        bd = backdrop(win.size(), dpr, settings=widget._settings,
                      frame=(_FRAME if gp.get("animated") else None))
        sw = max(4, int(widget.width() * bd_scale))
        sh = max(4, int(widget.height() * bd_scale))
        # 位移出血:透镜最大偏移(短边×magnify,clamp 8-40)+2px
        m = int(min(max(min(sw, sh) * magnify, 8.0), 40.0)) + 2
        sx0 = int(origin.x() * bd_scale) - m
        sy0 = int(origin.y() * bd_scale) - m
        src = QRect(sx0, sy0, sw + 2 * m, sh + 2 * m).intersected(bd.rect())
        crop = bd.copy(src)
        # 位移在 1/3 分辨率计算再平滑放大(重模糊后无损;本机 numpy
        # fancy-indexing 慢,全分辨率三通道 ≈100ms,1/3 分辨率 ≈3ms)
        if _np is not None and crop.width() >= 24 and crop.height() >= 24:
            dw = max(4, crop.width() // 3)
            dh = max(4, crop.height() // 3)
            small = crop.scaled(dw, dh, Qt.AspectRatioMode.IgnoreAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
            img = _qimage_to_np(small.toImage())
            hh, ww = img.shape[:2]
            s = _np.clip(min(ww, hh) * magnify, 3, 14)
            gkey = (ww, hh, round(float(s), 1), round(aberration, 2))
            grids = _GRID_CACHE.get(gkey)
            if grids is None:
                ys, xs = _np.mgrid[0:hh, 0:ww].astype(_np.float32)
                rx = (0.5 - xs / ww) * 2.0
                ry = (0.5 - ys / hh) * 2.0
                grids = []
                for k in (0.0, 0.5, 1.0):
                    f = float(s) * (1.0 - aberration * k)
                    grids.append((_np.clip(xs + rx * f, 0, ww - 1.001),
                                  _np.clip(ys + ry * f, 0, hh - 1.001)))
                if len(_GRID_CACHE) >= 8:
                    _GRID_CACHE.clear()
                _GRID_CACHE[gkey] = grids
            chan = [glass_bilinear(img, X, Y) for X, Y in grids]
            img[..., 0] = chan[0][..., 0]
            img[..., 1] = chan[1][..., 1]
            img[..., 2] = chan[2][..., 2]
            img[..., 3] = 255.0
            disp = QPixmap.fromImage(_np_to_qimage(img))
            crop = disp.scaled(src.width(), src.height(),
                               Qt.AspectRatioMode.IgnoreAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
        ow = min(sw, max(1, crop.width() - m))
        oh = min(sh, max(1, crop.height() - m))
        out = crop.copy(m, m, ow, oh)
        out.setDevicePixelRatio(bd_scale)
    except Exception:
        import traceback
        traceback.print_exc()   # 材质失败必须留痕(曾静默回退三版)
        out = QPixmap(max(4, int(widget.width() * bd_scale)),
                      max(4, int(widget.height() * bd_scale)))
        out.setDevicePixelRatio(bd_scale)
        out.fill(QColor(250, 248, 252, 235))
    widget._glass_mat_key = key
    widget._glass_mat = out
    return out


class GlassCanvas(QWidget):
    """主窗口中央画布:玻璃主题画整面壁纸(动态模式按帧漂移),其余主题按主题底色填充。"""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings or {}
        self._tick = 0
        # 全局 QSS 对 QWidget 的透明背景规则不得盖掉这里的自绘
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(_ANIM_INTERVAL_MS)
        self._anim_timer.timeout.connect(self._tick_anim)

    def _tick_anim(self):
        """动态壁纸心跳:推进一帧;画布每帧重绘,玻璃面板每 3 帧同步。"""
        from ui_qt import theme
        if not (theme.current(self._settings).get("wallpaper")
                and glass_params(self._settings).get("animated")
                and self.isVisible() and not self.window().isMinimized()):
            self._anim_timer.stop()
            return
        next_frame()
        self.update()
        self._tick += 1
        # 面板材质低频同步(1Hz):磨砂下背景漂移缓慢,1 秒刷一次无感,
        # 却把持续 CPU 从 ~100% 降到 ~15%
        if self._tick % 10 == 0:
            for w in self.window().findChildren(QWidget):
                if hasattr(w, "_glass_mat_key"):
                    w._glass_mat_key = None
                    w.update()

    def _ensure_anim(self):
        """按需启停动画心跳(条件不满足时自动停止,不烧 CPU)。"""
        from ui_qt import theme
        want = (theme.current(self._settings).get("wallpaper")
                and glass_params(self._settings).get("animated")
                and self.isVisible() and not self.window().isMinimized())
        if want and not self._anim_timer.isActive():
            self._anim_timer.start()
        elif not want and self._anim_timer.isActive():
            self._anim_timer.stop()

    def paintEvent(self, ev):
        from ui_qt import theme
        t = theme.current(self._settings)
        p = QPainter(self)
        if t.get("wallpaper"):
            animated = bool(glass_params(self._settings).get("animated"))
            p.drawPixmap(self.rect(),
                         wallpaper(self.size(), self.devicePixelRatioF() * 0.75,
                                   settings=self._settings,
                                   frame=(_FRAME if animated else None)))
            self._ensure_anim()
        else:
            p.fillRect(self.rect(), QColor(t["bg"]))
            if self._anim_timer.isActive():
                self._anim_timer.stop()
        p.end()


def _paint_glass(widget, p, radius=None, tint_alpha=None, gloss=True):
    """把 material() 画到 widget:圆角裁剪 + 透明度 + 轻白染 + 高光棱边。

    radius=None 时取调参面板的圆角(被短边一半 clamp,胶囊自然成立);
    透明度 = 材质绘制不透明度(越低,壁纸透出越清晰);菲涅尔 = 棱边
    高光 alpha 倍率。
    """
    from ui_qt import theme
    t = theme.current(widget._settings)
    gp = glass_params(widget._settings)
    if radius is None:
        radius = gp["radius"]
    if tint_alpha is None:
        tint_alpha = gp["tint"]
    rect = QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
    rad = min(radius, min(widget.width(), widget.height()) / 2 - 1)
    path = QPainterPath()
    path.addRoundedRect(rect, max(0.0, rad), max(0.0, rad))
    p.save()
    p.setClipPath(path)
    try:
        pm = material(widget, rad)
        p.setOpacity(gp["opacity"])
        p.drawPixmap(QRect(0, 0, widget.width(), widget.height()), pm)
        p.setOpacity(1.0)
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
        fr = gp["fresnel"]

        def _fa(a):
            return max(0, min(255, int(a * fr)))

        rim1 = QLinearGradient(rect.topLeft(), rect.bottomRight())
        rim1.setColorAt(0.0, QColor(255, 255, 255, _fa(150)))
        rim1.setColorAt(0.5, QColor(255, 255, 255, _fa(55)))
        rim1.setColorAt(1.0, QColor(255, 255, 255, _fa(120)))
        p.setPen(QPen(QBrush(rim1), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.75, 0.75, -0.75, -0.75),
                          max(0.0, rad - 1), max(0.0, rad - 1))
        rim2 = QLinearGradient(rect.topLeft(), rect.bottomRight())
        rim2.setColorAt(0.0, QColor(255, 255, 255, _fa(210)))
        rim2.setColorAt(0.5, QColor(255, 255, 255, _fa(70)))
        rim2.setColorAt(1.0, QColor(255, 255, 255, _fa(150)))
        p.setPen(QPen(QBrush(rim2), 1.0))
        p.drawRoundedRect(rect.adjusted(0.4, 0.4, -0.4, -0.4),
                          max(0.0, rad - 0.6), max(0.0, rad - 0.6))
        top = QLinearGradient(0, 0, 0, 6)
        top.setColorAt(0.0, QColor(255, 255, 255, _fa(130)))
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
            # 显式 radius(侧栏 0)优先;None → 调参面板圆角
            _paint_glass(self, p, self._radius)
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
        _paint_glass(self, p)   # 调参圆角(≥短边一半即胶囊)
        p.end()
