# -*- coding: utf-8 -*-
"""液态玻璃壁纸与材质：局部磨砂、边缘折射、非对称镜面高光。

玻璃用于导航和浮动操作；列表与日志采用清晰的内容层。材质在半分辨率
采样背景并缓存，窗口调整与参数变化时重新计算。无 numpy 时回退为磨砂层。
"""
import math
import os

from app_paths import resource_path

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import QFrame, QWidget

try:
    import numpy as _np
except Exception:   # 无 numpy 时退化为无位移的模糊玻璃
    _np = None

_CACHE = {}
_CACHE_MAX = 8
_WP_FRAME_CACHE = {}   # 动态帧壁纸 memo:同一帧内画布与多面材质共享,只留最近两帧
_VERSION = 0          # 调参版本号:面板每次改动 +1,材质缓存键随之失效
_FRAME = 0            # 动画帧计数(动态壁纸漂移相位)
_BUILTIN_SCALED = {}
_ANIM_INTERVAL_MS = 700  # 准动态步进:全窗重绘 ~125ms,700ms 间隔占空比 ~18%,不卡交互


def _wp_cache_store(key, pm, animated):
    """壁纸缓存写入:静态进 _CACHE(容量淘汰),动态帧进帧级 memo。

    动态帧渲染是纯函数(同键同输出),同帧内的重复整窗渲染纯属性能
    浪费;memo 只保留最近两个帧号,旧帧整体丢弃。
    """
    if not animated:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[key] = pm
        return
    _WP_FRAME_CACHE[key] = pm
    if len(_WP_FRAME_CACHE) > 12:
        frames = sorted({k[-1] for k in _WP_FRAME_CACHE}, reverse=True)
        keep = set(frames[:2])
        for k in [k for k in _WP_FRAME_CACHE if k[-1] not in keep]:
            del _WP_FRAME_CACHE[k]

# 内置雕塑壁纸之外的轻量渐变预设。
_PALETTES = {
    "极光": {
        "sky": ((0.0, "#DAEBFB"), (0.34, "#D9E7F8"), (0.72, "#E7E6F7"), (1.0, "#F4F3FB")),
        "blobs": (
            (0.03, 0.10, 0.34, (78, 143, 224, 112)),
            (0.92, 0.20, 0.34, (168, 125, 219, 98)),
            (0.10, 0.93, 0.37, (102, 171, 221, 92)),
            (0.90, 0.92, 0.35, (185, 165, 230, 82)),
            (0.50, 0.50, 0.28, (255, 255, 255, 65)),
        ),
        "haze": (232, 238, 250),
    },
    "落日金": {
        "sky": ((0.0, "#DEEBF8"), (0.34, "#E1E7F4"), (0.72, "#F1E6E9"), (1.0, "#F8EDE1")),
        "blobs": (
            (0.06, 0.18, 0.36, (102, 158, 224, 100)),
            (0.93, 0.22, 0.35, (224, 148, 158, 108)),
            (0.04, 0.94, 0.36, (166, 145, 210, 68)),
            (0.89, 0.92, 0.36, (235, 173, 114, 95)),
            (0.52, 0.48, 0.28, (255, 244, 235, 58)),
        ),
        "haze": (249, 242, 235),
    },
    "青雾": {
        "sky": ((0.0, "#DCF1F4"), (0.34, "#D9EBF0"), (0.72, "#E5EEF5"), (1.0, "#F2F8FA")),
        "blobs": (
            (0.04, 0.14, 0.34, (87, 176, 184, 104)),
            (0.92, 0.18, 0.34, (104, 171, 213, 94)),
            (0.08, 0.92, 0.36, (100, 146, 187, 71)),
            (0.90, 0.92, 0.35, (126, 196, 193, 65)),
            (0.49, 0.48, 0.28, (255, 255, 255, 55)),
        ),
        "haze": (230, 244, 246),
    },
}

# 调参默认值(settings["glass"] 缺省/缺键时回退)
_GLASS_DEFAULTS = {
    "blur": 12.0,
    "saturate": 1.30,
    "magnify": 0.22,
    "aberration": 0.06,
    "tint": 16,
    "opacity": 0.72,
    "bright": 0.03,
    "fresnel": 0.86,
    "radius": 24,
    "wp": "落日金",      # 雕塑流光/极光/青雾/图片/纯色
    "custom": "",       # 图片背景路径
    "solid": "#DCE4F5", # 纯色背景色值
    "animated": True,   # 动态壁纸:柔光色斑缓慢漂移
    "material_version": 2,
}
_WP_VARIANTS = ("极光", "落日金", "青雾", "图片", "纯色")


def migrate_glass_settings(settings):
    """旧版极端调参不能直接沿用新光学模型；保留用户背景选择。"""
    if not isinstance(settings, dict):
        return False
    old = settings.get("glass")
    if not isinstance(old, dict) or old.get("material_version") == 2:
        return False
    preserved = {k: old[k] for k in ("wp", "custom", "solid", "animated") if k in old}
    settings["glass"] = dict(_GLASS_DEFAULTS, **preserved)
    return True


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
    """只有可漂移的预设背景需要动画心跳。"""
    gp = glass_params(settings)
    return bool(gp["animated"] and gp["wp"] not in ("图片", "纯色"))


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


def _sculpted_wallpaper(size, dpr, frame):
    """内置壁纸按 cover 裁切；轻微平移供玻璃边缘显示缓慢视差。"""
    path = resource_path("assets", "wallpapers", "liquid-glass-pearl.png")
    tw, th = max(1, int(size.width() * dpr)), max(1, int(size.height() * dpr))
    key = (tw, th)
    source = _BUILTIN_SCALED.get(key)
    if source is None:
        image = QImage(path)
        if image.isNull():
            return None
        scale = max(tw / image.width(), th / image.height()) * 1.045
        source = QPixmap.fromImage(image.scaled(
            int(image.width() * scale) + 1, int(image.height() * scale) + 1,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        if len(_BUILTIN_SCALED) >= 4:
            _BUILTIN_SCALED.clear()
        _BUILTIN_SCALED[key] = source
    dx = max(0, source.width() - tw)
    dy = max(0, source.height() - th)
    phase = float(frame or 0)
    x = int(dx * (0.5 + (0.25 * math.sin(phase * 0.012) if frame is not None else 0)))
    y = int(dy * (0.5 + (0.25 * math.cos(phase * 0.010) if frame is not None else 0)))
    pm = source.copy(x, y, tw, th)
    pm.setDevicePixelRatio(dpr)
    return pm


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
    模式:柔光色斑按多频正弦缓慢漂移(帧级 memo,只留最近两帧,同帧内
    画布与各玻璃面共享渲染);None 为静态模式(缓存键含变体/自定义图
    mtime/调参版本)。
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
    pm = (_CACHE if not animated else _WP_FRAME_CACHE).get(key)
    if pm is not None:
        return pm
    if variant == "纯色":
        c = QColor(gp["solid"])
        pm = QPixmap(int(size.width() * dpr), int(size.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(c)
        _wp_cache_store(key, pm, animated)
        return pm
    if variant == "图片" and custom:
        pm = _custom_image(custom, size, dpr)
        if pm is not None:
            _wp_cache_store(key, pm, animated)
            return pm
        variant = "极光"   # 图片加载失败回退
    if variant == "落日金":
        pm = _sculpted_wallpaper(size, dpr, frame)
        if pm is not None:
            _wp_cache_store(key, pm, animated)
            return pm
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
    haze.setColorAt(0.5, QColor(hz[0], hz[1], hz[2], 58))
    haze.setColorAt(1.0, QColor(hz[0], hz[1], hz[2], 104))
    p.fillRect(0, 0, w, h, haze)
    # 5) 中央轻提亮
    light = _blob_sprite((255, 255, 255, 36))
    lr = 0.40 * max(w, h)
    p.drawPixmap(QRectF(w * 0.5 - lr, h * 0.40 - lr, lr * 2, lr * 2),
                 light, QRectF(0, 0, light.width(), light.height()))
    p.end()
    _wp_cache_store(key, pm, animated)
    return pm


# 设置页主题卡迷你预览用的壁纸缩影。
MINI_QSS = ("qlineargradient(x1:0,y1:0,x2:1,y2:1,"
            "stop:0 #DDEBF8,stop:0.42 #E7E7F4,stop:0.75 #F0E8E8,stop:1 #F8F2E8)")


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
    # clip/astype 的产物必为 C 连续,直接把缓冲交给 QImage 再深拷一次
    data = arr.clip(0, 255).astype(_np.uint8)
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


def _bilinear_plane(img, X, Y, k):
    """单通道面采样:与 _bilinear(img, X, Y)[..., k] 逐位一致。

    算式与求和顺序原样保留,仅对第 k 个颜色面做 gather,供色散路径
    只采实际用到的 R/B 面使用(alpha 面恒被 255 覆盖,无需采样)。
    """
    h, w = img.shape[:2]
    X = X.reshape(X.shape[:2] if X.ndim == 3 else X.shape)
    Y = Y.reshape(Y.shape[:2] if Y.ndim == 3 else Y.shape)
    x0 = _np.clip(_np.floor(X).astype(_np.int32), 0, w - 2)
    y0 = _np.clip(_np.floor(Y).astype(_np.int32), 0, h - 2)
    fx = X - x0
    fy = Y - y0
    c00 = img[y0, x0, k]
    c10 = img[y0, x0 + 1, k]
    c01 = img[y0 + 1, x0, k]
    c11 = img[y0 + 1, x0 + 1, k]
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
_MIX_CACHE = {}   # 整窗"磨砂+原图"混合层(float32):一帧一窗一份,各面共享(只读)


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
           variant, ckey, gp["solid"], round(gp["blur"], 2),
           round(gp["saturate"], 2), round(gp["bright"], 3), _VERSION,
           int(frame) if animated else -1)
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
            # 高档位使用缓和曲线，滑到 24px 仍保留壁纸结构与玻璃层次。
            effective_blur = 6.0 + gp["blur"] * 0.5
            out = _blur_strong(wall, effective_blur * dpr * 0.5)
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


def _mixed_layer(win_size, dpr, settings):
    """material() 的整窗输入层:共享磨砂层与壁纸原图按 0.82/0.18 混合。

    输出只依赖窗口尺寸/DPR/帧号/调参版本,与具体玻璃面无关——同一帧
    的所有玻璃面共享一份 float32 数组(省去逐面的整窗 QPixmap→numpy
    转换与重复壁纸渲染)。返回数组视为只读,调用方不得就地修改。
    """
    gp = glass_params(settings)
    frame = _FRAME if animating(settings) else None
    ckey = ""
    if gp["wp"] == "图片" and gp.get("custom"):
        try:
            ckey = "%s:%d" % (os.path.abspath(gp["custom"]),
                              int(os.path.getmtime(gp["custom"])))
        except Exception:
            ckey = gp["custom"]
    key = (int(win_size.width()), int(win_size.height()), round(dpr, 2),
           gp["wp"], ckey, gp["solid"], round(gp["blur"], 2),
           round(gp["saturate"], 2), round(gp["bright"], 3), _VERSION,
           int(frame) if frame is not None else -1)
    hit = _MIX_CACHE.get(key)
    if hit is not None:
        return hit
    bd = backdrop(win_size, dpr, settings=settings, frame=frame)
    img = _qimage_to_np(bd.toImage())
    raw = _qimage_to_np(wallpaper(win_size, dpr * 0.5, settings=settings,
                                  frame=frame).toImage())
    # 保留少量真实背景细节，磨砂只承担文字可读性。整块只采样
    # 预先绘制的背景，不抓取子控件，因此不会产生递归渲染。
    if raw.shape == img.shape:
        img[..., :3] = img[..., :3] * 0.82 + raw[..., :3] * 0.18
    if len(_MIX_CACHE) >= 3:
        _MIX_CACHE.clear()
    _MIX_CACHE[key] = img
    return img


def material(widget, radius, magnify=None, aberration=None):
    """从共享磨砂层生成一块局部折射玻璃。

    iOS 式凸玻璃的中心基本不移动，折射集中在边缘带。旧实现把整块面板
    都向中心拉伸，文字后方的背景也随之变形，看起来更像有色塑料。本版
    以距边缘的平滑权重驱动位移，并把 RGB 色散限制在同一条边缘带内。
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
    key = ("mat2", _VERSION, _FRAME, gp["wp"], gx, gy,
           widget.width(), widget.height(), round(dpr, 2), int(radius),
           round(magnify, 3), round(aberration, 3), round(gp["blur"], 2),
           round(gp["saturate"], 2), round(gp["bright"], 3))
    pm = getattr(widget, "_glass_mat", None)
    if pm is not None and getattr(widget, "_glass_mat_key", None) == key:
        return pm
    try:
        sw = max(4, int(widget.width() * bd_scale))
        sh = max(4, int(widget.height() * bd_scale))
        if _np is not None and sw >= 16 and sh >= 16:
            img = _mixed_layer(win.size(), dpr, widget._settings)
            bh, bw = img.shape[:2]
            ys, xs = _np.mgrid[0:sh, 0:sw].astype(_np.float32)

            # 距四边越近权重越高；smoothstep 消掉边缘带与中心的接缝。
            edge_dist = _np.minimum.reduce(
                (xs, (sw - 1) - xs, ys, (sh - 1) - ys))
            band = max(3.0, min(sw, sh) * (0.12 + magnify * 0.10))
            edge = _np.clip(1.0 - edge_dist / band, 0.0, 1.0)
            edge = edge * edge * (3.0 - 2.0 * edge)

            # 径向向内采样形成凸透镜。位移上限按像素封顶，即使滑杆拉满
            # 也只增强边缘，不再把整块卡片压缩成一团。
            nx = ((sw - 1) * 0.5 - xs) / max(1.0, sw * 0.5)
            ny = ((sh - 1) * 0.5 - ys) / max(1.0, sh * 0.5)
            shift = (2.0 + 18.0 * magnify) * edge
            base_x = origin.x() * bd_scale + xs + nx * shift
            base_y = origin.y() * bd_scale + ys + ny * shift

            # 色散只改变边缘折射量，中心三个通道使用同一个采样点。
            # 逐通道面采样:中心 G 一面 + 色散 R/B 各一面(alpha 恒被 255
            # 覆盖,无需采样)。R/B 最终值取色散结果——必须先采样完再
            # 赋值,若中心面后写会把色散面覆盖掉(与旧 channels 组装等价)。
            # 组装 dtype 必须跟随采样结果(fx = float32-int32 按 NEP 50
            # 提升为 float64);强制 float32 会让 uint8 截断在边界值翻转。
            r_disp = b_disp = g_center = None
            for chroma in (-1.0, 0.0, 1.0):
                delta = chroma * aberration * 3.5 * edge
                X = _np.clip(base_x + nx * delta, 0, bw - 1.001)
                Y = _np.clip(base_y + ny * delta, 0, bh - 1.001)
                if chroma == 0.0:
                    g_center = _bilinear_plane(img, X, Y, 1)
                elif chroma < 0.0:
                    r_disp = _bilinear_plane(img, X, Y, 0)
                else:
                    b_disp = _bilinear_plane(img, X, Y, 2)
            sampled = _np.empty((sh, sw, 4), dtype=g_center.dtype)
            sampled[..., 0] = r_disp
            sampled[..., 1] = g_center
            sampled[..., 2] = b_disp
            sampled[..., 3] = 255.0
            out = QPixmap.fromImage(_np_to_qimage(sampled))
        else:
            bd = backdrop(win.size(), dpr, settings=widget._settings,
                          frame=(_FRAME if animating(widget._settings) else None))
            # 无 numpy 时按准确窗口坐标裁切；QPainter 会自动补齐越界区域。
            out = QPixmap(sw, sh)
            out.fill(Qt.GlobalColor.transparent)
            qp = QPainter(out)
            src = QRectF(origin.x() * bd_scale, origin.y() * bd_scale, sw, sh)
            qp.drawPixmap(QRectF(0, 0, sw, sh), bd, src)
            qp.end()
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
        """动态壁纸心跳:推进一帧;画布每帧重绘,玻璃面板每 10 帧同步。"""
        from ui_qt import theme
        if not (theme.current(self._settings).get("wallpaper")
                and animating(self._settings)
                and self.isVisible() and not self.window().isMinimized()):
            self._anim_timer.stop()
            return
        next_frame()
        self.update()
        self._tick += 1
        # 面板材质低频同步(700ms×10≈7 秒一次):磨砂下背景漂移缓慢,
        # 低频刷新无感,却把持续 CPU 从 ~100% 降到 ~15%
        if self._tick % 10 == 0:
            for w in self.window().findChildren(QWidget):
                if hasattr(w, "_glass_mat_key"):
                    w._glass_mat_key = None
                    w.update()

    def _ensure_anim(self):
        """按需启停动画心跳(条件不满足时自动停止,不烧 CPU)。"""
        from ui_qt import theme
        want = (theme.current(self._settings).get("wallpaper")
                and animating(self._settings)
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
            animated = animating(self._settings)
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
    """绘制 iOS 式玻璃：磨砂底、局部镜面、非对称亮边和内阴影。"""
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
        # 即使滑到 100%，仍保留一部分原壁纸透光，避免成为不透明色块。
        p.setOpacity(0.72 + 0.24 * gp["opacity"])
        p.drawPixmap(QRect(0, 0, widget.width(), widget.height()), pm)
        p.setOpacity(1.0)
    except Exception:
        p.fillRect(widget.rect(), QColor(250, 248, 252, 235))   # 兜底乳白
    # 中性薄膜：白染只统一材质，不覆盖壁纸颜色。
    # Regular 玻璃让字在彩色背景上稳定清晰；大侧栏和弹出设置板略厚。
    role = widget.objectName()
    veil = (125 if role == "sidebar" else 145 if role == "glassTunePanel" else 82)
    veil += max(0, min(64, int(tint_alpha)))
    p.fillRect(widget.rect(), QColor(255, 255, 255, min(180, veil)))
    if gloss:
        # 顶部受光面 + 左上角镜面闪光，强度随高度快速衰减。
        sheen = QLinearGradient(0, 0, 0, max(24, widget.height() * 0.58))
        sheen.setColorAt(0.0, QColor(255, 255, 255, 62))
        sheen.setColorAt(0.18, QColor(255, 255, 255, 24))
        sheen.setColorAt(0.65, QColor(255, 255, 255, 3))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillPath(path, QBrush(sheen))
        sparkle = QRadialGradient(rect.left() + rect.width() * 0.16,
                                  rect.top() + 2, rect.width() * 0.48)
        sparkle.setColorAt(0.0, QColor(255, 255, 255, 42))
        sparkle.setColorAt(0.42, QColor(255, 255, 255, 8))
        sparkle.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillPath(path, QBrush(sparkle))

        # 底部的极薄内阴影赋予厚度，但不再使用旧版紫黑脏边。
        depth = QLinearGradient(0, rect.bottom() - 9, 0, rect.bottom())
        depth.setColorAt(0.0, QColor(25, 35, 60, 0))
        depth.setColorAt(1.0, QColor(25, 35, 60, 24))
        p.fillRect(QRectF(rect.left(), rect.bottom() - 9,
                          rect.width(), 9), depth)
    p.restore()

    # 棱边不是一圈均匀白线：左上受光最强，右下带轻微冷色暗边。
    if rad > 0:
        fr = gp["fresnel"]

        def _fa(a):
            return max(0, min(230, int(a * min(fr, 1.6))))

        rim = QConicalGradient(rect.center(), 36)
        rim.setColorAt(0.00, QColor(255, 255, 255, _fa(72)))
        rim.setColorAt(0.18, QColor(255, 255, 255, _fa(188)))
        rim.setColorAt(0.42, QColor(255, 255, 255, _fa(112)))
        rim.setColorAt(0.68, QColor(190, 210, 235, _fa(32)))
        rim.setColorAt(0.88, QColor(255, 255, 255, _fa(96)))
        rim.setColorAt(1.00, QColor(255, 255, 255, _fa(72)))
        p.setPen(QPen(QBrush(rim), 1.35))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.8, 0.8, -0.8, -0.8),
                          max(0.0, rad - 0.8), max(0.0, rad - 0.8))

        # 外轮廓用低对比冷灰收口，确保浅色壁纸上仍看得见玻璃形状。
        p.setPen(QPen(QColor(60, 72, 100, 32), 0.8))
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


class ContentCard(QFrame):
    """内容层使用安静的标准材质，让上方玻璃控件显出层次。"""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self.setAttribute(Qt.WA_StyledBackground, False)

    def paintEvent(self, event):
        from ui_qt import theme
        if not theme.current(self._settings).get("wallpaper"):
            super().paintEvent(event)
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        p.setPen(QPen(QColor(67, 90, 117, 24), 1))
        p.setBrush(QColor(249, 252, 255, 247))
        p.drawRoundedRect(rect, 22, 22)
        p.end()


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
