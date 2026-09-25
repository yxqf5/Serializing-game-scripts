# 液态玻璃 v12:共享磨砂烘焙层 + 亮调壁纸 v4 + 性能修复 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 解决"巨卡顿"(动画每帧 40-80ms 全在 UI 线程)与"脏带/不够磨砂"(有效模糊仅 3-5px、壁纸地平线硬边暗带),把观感对齐参考图四(重度磨砂、奶白金亮调玻璃、柔和色彩场)。

**Architecture:** 把"模糊+饱和+提亮"从**每玻璃面各做一遍**改为**整窗一次烘焙成共享磨砂层 backdrop()**,玻璃面退化为"从 backdrop 裁剪 + 每面小位移色散"(1-3ms);壁纸删除硬边地平线带,改为亮调渐变 + 大柔光 + 枚数 ≤2 的软暗斑(模糊后只是柔和暗晕);画布按 0.75 分辨率绘制,动画降 10fps。

**Tech Stack:** PySide6 6.11.2、numpy 2.3.4(软依赖)、PyInstaller(build_exe_qt.bat)。

**Spec:** 2026-09-19 用户评审通过的分析:①重度模糊是玻璃质感本体;②硬边暗带是错误;③深字体系要求磨砂恒亮;④卡顿根因=每帧 4 面×全管线。

## Global Constraints

- 不破坏非玻璃主题:所有新逻辑以 `t.get("wallpaper")` / `glass_params` 分支隔离。
- numpy 软依赖:无 numpy 时 backdrop 退化为纯缩放模糊(不提饱和/提亮),material 退化为纯裁剪;**不允许异常逃出 paintEvent**;回退路径必须 `traceback.print_exc()` 留痕(上轮 QTimer 静默回退教训)。
- 动画单帧总耗时(UI 线程)目标 <20ms;静态模式(动画关)零每帧开销。
- QColor 不解析 rgba():涉及 QColor 的新颜色一律 `#RRGGBB`。
- 每任务完成跑 `python run_tests.py`(当前基线 269 项全过)+ 指定离屏检查;最终按既定流程验收:提权关旧 exe → build_exe_qt.bat → 启动 → 真机截图。
- 保留既有调参面板六滑杆语义;新增"亮度"滑杆(bright 0-20%)。

---

### Task 1: 共享磨砂烘焙层 backdrop()

**Files:**
- Modify: `ui_qt/glass.py`(在 `_blur` 之后新增 `_blur_strong` 与 `backdrop`)
- Test: `tests/test_glass_material.py`

**Interfaces:**
- Produces: `backdrop(size, dpr, settings=None, frame=None) -> QPixmap`——整窗磨砂层,物理像素 = size × (dpr*0.5),`setDevicePixelRatio(dpr*0.5)`;`_blur_strong(pm, radius_px) -> QPixmap`(3 组 ping-pong);`_BACKDROP_CACHE`(模块级,≤3 条)。

- [ ] **Step 1: 写失败测试**

在 `tests/test_glass_material.py` 的 `TestGlassParams` 类内追加:

```python
    def test_backdrop_shared_cache_and_softening(self):
        import numpy as np
        from PySide6.QtCore import QSize
        s = {"theme": "液态玻璃", "glass": {"wp": "极光", "bright": 0.08}}
        self.glass._CACHE.clear()
        self.glass._BACKDROP_CACHE.clear()
        wall = self.glass.wallpaper(QSize(600, 400), 1.0, settings=s)   # 600×400 物理
        bd1 = self.glass.backdrop(QSize(600, 400), 1.0, settings=s)
        bd2 = self.glass.backdrop(QSize(600, 400), 1.0, settings=s)
        self.assertIs(bd1, bd2)                    # 共享缓存命中
        self.assertEqual(bd1.width(), 300)         # 0.5 分辨率烘焙
        wa = np.asarray(wall.toImage().constBits(), dtype=np.uint8)\
            .reshape(wall.toImage().bytesPerLine(), -1)[:, :600*4].reshape(400, 600, 4).astype(float)
        ba = np.asarray(bd1.toImage().constBits(), dtype=np.uint8)\
            .reshape(bd1.toImage().bytesPerLine(), -1)[:, :300*4].reshape(200, 300, 4).astype(float)
        # 模糊:backdrop 局部方差显著小于壁纸(同区域,尺寸减半)
        w_std = wa[150:250, 250:350, :3].std()
        b_std = ba[75:125, 125:175, :3].std()
        self.assertLess(b_std, w_std * 0.6)
        # 提亮:backdrop 同点亮度 >= 壁纸
        wl = wa[200, 300, :3] @ (0.299, 0.587, 0.114)
        bl = ba[100, 150, :3] @ (0.299, 0.587, 0.114)
        self.assertGreaterEqual(bl, wl - 1.0)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest tests.test_glass_material.TestGlassParams.test_backdrop_shared_cache_and_softening -v`
Expected: FAIL/ERROR(AttributeError: no attribute 'backdrop')

- [ ] **Step 3: 实现 `_blur_strong` 与 `backdrop`**

在 glass.py `_blur` 之后插入:

```python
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
```

同文件 `_GLASS_DEFAULTS` 增加一行 `"bright": 0.08,`(注释:磨砂提亮,玻璃恒比背景亮一档);`glass_params()` 的 try 块内加强转 `gp["bright"] = max(0.0, min(0.2, float(gp["bright"])))`。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m unittest tests.test_glass_material -v`
Expected: 全部 PASS(含旧 3+2 项)

- [ ] **Step 5: Commit**

```bash
git add ui_qt/glass.py tests/test_glass_material.py
git commit -m "feat(glass): 整窗共享磨砂烘焙层 backdrop(重模糊+饱和+提亮,一次烘焙多处取用)"
```

---

### Task 2: material() 重写为"裁剪 + 每面位移"

**Files:**
- Modify: `ui_qt/glass.py:336-420`(整个 material 函数体)
- Test: `tests/test_glass_material.py`

**Interfaces:**
- Consumes: Task 1 的 `backdrop(size, dpr, settings, frame)`。
- Produces: `material(widget, radius, magnify=None, aberration=None) -> QPixmap`(签名变化:blur_px/saturate 参数删除——已烘焙进 backdrop;输出尺寸/DPR 语义不变,物理 = widget × dpr×0.5)。

- [ ] **Step 1: 更新/新增测试**

`TestGlassMaterial.test_material_no_exception_and_opaque` 与 `test_material_cache_hit`、`TestGlassParams.test_material_respects_settings_params` 保持不改(输出尺寸断言 `int(300*0.5)` 仍成立)。在 `TestGlassParams` 追加:

```python
    def test_material_pulls_from_shared_backdrop(self):
        s = {"theme": "液态玻璃", "glass": {"wp": "极光", "animated": False}}
        self.glass._CACHE.clear()
        self.glass._BACKDROP_CACHE.clear()
        bd = self.glass.backdrop(QSize(800, 600), 1.0, settings=s)
        panel = QWidget(self.host)
        panel._settings = s
        panel.setGeometry(100, 100, 300, 200)
        self.host.show()
        self.app.processEvents()
        mat = self.glass.material(panel, 12).toImage()
        # 材质中心应来自 backdrop 中心同区域(位移小,颜色接近)
        # backdrop 半分辨率:窗口逻辑 (250,200) → backdrop 物理像素 (125,100)
        b = bd.toImage().pixelColor(125, 100).getRgb()[:3]
        m = mat.pixelColor(mat.width() // 2, mat.height() // 2).getRgb()[:3]
        self.assertLessEqual(sum(abs(a - c) for a, c in zip(b, m)), 60)
```

(需在文件顶部 import 里确保 `from PySide6.QtCore import QSize, Qt` 可用。)

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest tests.test_glass_material -v`
Expected: 新测试 FAIL(material 仍是旧管线,颜色差可能超限/签名不符),旧测试 PASS

- [ ] **Step 3: 重写 material()**

将 glass.py 的 `material` 整函数替换为:

```python
def material(widget, radius, magnify=None, aberration=None):
    """面板玻璃材质 = 从共享磨砂层 backdrop() 裁剪 + 每面透镜位移/色散。

    模糊/饱和/提亮已整窗烘焙(Task 1),本函数只做:
    1. 在 backdrop 上裁出面板足迹(含位移出血 margin);
    2. 全域线性斜坡位移(rdev standard 等价)+ RGB 三通道色散;
    3. 半分辨率输出,按几何缓存。无 numpy 时退化为纯裁剪。
    """
    gp = glass_params(getattr(widget, "_settings", None))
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
        m = int(min(max(min(sw, sh) * gp["magnify"], 8.0), 40.0)) + 2
        sx0 = int(origin.x() * bd_scale) - m
        sy0 = int(origin.y() * bd_scale) - m
        src = QRect(sx0, sy0, sw + 2 * m, sh + 2 * m).intersected(bd.rect())
        crop = bd.copy(src)
        if _np is not None and crop.width() >= 16 and crop.height() >= 16:
            img = _qimage_to_np(crop.toImage())
            hh, ww = img.shape[:2]
            ys, xs = _np.mgrid[0:hh, 0:ww].astype(_np.float32)
            s = _np.clip(min(ww, hh) * magnify, 8, 40)
            ramp_x = (0.5 - xs / ww) * 2.0
            ramp_y = (0.5 - ys / hh) * 2.0
            chan = []
            for k in (0.0, 0.5, 1.0):
                f = s * (1.0 - aberration * k)
                sx = _np.clip(xs + ramp_x * f, 0, ww - 1.001)
                sy = _np.clip(ys + ramp_y * f, 0, hh - 1.001)
                chan.append(_bilinear(img, sx, sy))
            img[..., 0] = chan[0][..., 0]
            img[..., 1] = chan[1][..., 1]
            img[..., 2] = chan[2][..., 2]
            img[..., 3] = 255.0
            crop = QPixmap.fromImage(_np_to_qimage(img))
        ow = min(sw, max(1, crop.width() - m))
        oh = min(sh, max(1, crop.height() - m))
        out = crop.copy(m, m, ow, oh)
        out.setDevicePixelRatio(bd_scale)
    except Exception:
        import traceback
        traceback.print_exc()
        out = QPixmap(int(widget.width() * bd_scale),
                      int(widget.height() * bd_scale))
        out.setDevicePixelRatio(bd_scale)
        out.fill(QColor(250, 248, 252, 235))
    widget._glass_mat_key = key
    widget._glass_mat = out
    return out
```

- [ ] **Step 4: 跑全部材质测试 + 全量**

Run: `python -m unittest tests.test_glass_material -v` → 全 PASS
Run: `python run_tests.py` → 269+ 项全 PASS

- [ ] **Step 5: 离屏目视**

跑既有离屏脚本(主页 1400×800)存 `_refs/p2_home.png` 并 Read:预期玻璃面已呈重度磨砂(壁纸结构被摊平,只剩柔和色晕),无条纹。

- [ ] **Step 6: Commit**

```bash
git add ui_qt/glass.py tests/test_glass_material.py
git commit -m "refactor(glass): material 重写为共享磨砂层裁剪+每面位移,单帧成本从全管线降为裁剪"
```

---

### Task 3: 壁纸 v4——去硬边地平线带,亮调柔光 + 软暗斑

**Files:**
- Modify: `ui_qt/glass.py`(`_PALETTES` 三个变体、`wallpaper()` 删地平线绘制段)
- Test: `tests/test_glass_material.py`

**Interfaces:**
- Produces: 壁纸无任何硬边;色板结构 `{sky, blobs, haze}`(**删除 `horizon` 键**);每个变体 blobs 含 2 枚软暗斑(暗紫 alpha ≤120,径向渐变自然过渡)。

- [ ] **Step 1: 写失败测试(硬边检测)**

```python
    def test_wallpaper_no_hard_edges(self):
        import numpy as np
        from PySide6.QtCore import QSize
        s = {"theme": "液态玻璃", "glass": {"wp": "极光"}}
        for wp in ("极光", "落日金", "青雾"):
            s["glass"]["wp"] = wp
            self.glass._CACHE.clear()
            img = self.glass.wallpaper(QSize(400, 300), 1.0, settings=s).toImage()
            a = np.asarray(img.constBits(), dtype=np.uint8)\
                .reshape(img.bytesPerLine(), -1)[:, :400*4].reshape(300, 400, 4).astype(float)
            lum = a[..., :3] @ (0.299, 0.587, 0.114)
            dy = np.abs(np.diff(lum, axis=0))           # 垂直梯度
            self.assertLess(dy.max(), 12.0,
                            "%s 存在硬边(最大行间亮度跳变 %.1f)" % (wp, dy.max()))
```

Run: `python -m unittest tests.test_glass_material.TestGlassParams.test_wallpaper_no_hard_edges -v`
Expected: FAIL(现地平线带上缘行间跳变 >50)

- [ ] **Step 2: 改色板 + 删地平线段**

`_PALETTES` 三个变体整体替换为(删除 horizon 键;blobs 末尾两枚软暗斑):

```python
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
```

`wallpaper()` 中删除整段 `# 3) 地平线剪影带 … drawPath(band_path)` 循环与 `hz = pal["haze"]` 之上的 horizon 引用(haze 渐变保留)。`TestGlassParams.test_wallpaper_variants_differ_and_cache` 仍应通过(变体间颜色仍不同)。

- [ ] **Step 3: 跑测试**

Run: `python -m unittest tests.test_glass_material -v` → 全 PASS(含新硬边检测)
Run: `python run_tests.py` → 全 PASS

- [ ] **Step 4: 离屏目视**

存 `_refs/p3_home.png` 并 Read:无暗带;队列卡区域玻璃呈奶白金磨砂,行文字可读。

- [ ] **Step 5: Commit**

```bash
git add ui_qt/glass.py tests/test_glass_material.py
git commit -m "feat(glass): 壁纸 v4——删除硬边地平线带,亮调四段天空+软暗斑(模糊后柔和暗晕)"
```

---

### Task 4: 面板新增"亮度"滑轮(bright)

**Files:**
- Modify: `ui_qt/glass_tune.py`(rows 元组 + `_to_slider`/`_from_slider`)

**Interfaces:**
- Consumes: Task 1 的 `gp["bright"]`(0-0.2)。
- Produces: 面板第七根滑杆"亮度 0-20%"。

- [ ] **Step 1: rows 增加一行**

```python
            ("圆角", 0, 36, "radius", lambda x: "%d px" % x),
            ("亮度", 0, 20, "bright", lambda x: "%d%%" % x),
```

- [ ] **Step 2: `_to_slider`/`_from_slider` 增加 bright 分支**

`_to_slider` 在 `if key in ("fresnel", "magnify", "aberration"):` 分支并列处加 `if key == "bright": return int(round(v * 100))`;`_from_slider` 对 `"bright"` 返回 `x / 100.0`(与 fresnel 等同一路径即可——确认 `x / 100.0` 已覆盖,只需 _to_slider 分支)。

- [ ] **Step 3: 手动验证 + 全量测试**

Run: `python run_tests.py` → 全 PASS;离屏打开面板(调 `_toggle_glass_tune`)截图确认第七根滑杆存在且默认 8%。

- [ ] **Step 4: Commit**

```bash
git add ui_qt/glass_tune.py
git commit -m "feat(glass): 调参面板新增亮度滑杆(bright 0-20%,烘焙于共享磨砂层)"
```

---

### Task 5: 性能——画布 0.75 分辨率 + 动画 10fps + 帧耗时实测

**Files:**
- Modify: `ui_qt/glass.py`(`_ANIM_INTERVAL_MS`;`GlassCanvas.paintEvent` 绘制密度;`_tick_anim` 面板同步降为每 2 帧)
- Test: 临时探针脚本(不入库)

**Interfaces:**
- Produces: `_ANIM_INTERVAL_MS = 100`;画布壁纸按 `dpr*0.75` 绘制。

- [ ] **Step 1: 改常量与画布绘制**

```python
_ANIM_INTERVAL_MS = 100   # 10fps(漂移缓慢,足够顺滑;单帧 <20ms 的预算基础)
```

`GlassCanvas.paintEvent` 玻璃分支改为:

```python
            p.drawPixmap(self.rect(),
                         wallpaper(self.size(), self.devicePixelRatioF() * 0.75,
                                   settings=self._settings,
                                   frame=(_FRAME if animated else None)))
```

`_tick_anim` 中 `if self._tick % 3 == 0:` 改为 `if self._tick % 2 == 0:`(10fps 下每 5 帧即 0.5s 同步面板,观感足够)。

- [ ] **Step 2: 帧耗时探针(临时脚本,跑完删除)**

```python
import os, sys, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.getcwd())
from PySide6.QtWidgets import QApplication
app = QApplication([])
from ui_qt.app import MainWindow
from ui_qt import glass
win = MainWindow()
win.save_settings_soon = lambda: None
win.settings["theme"] = "液态玻璃"
win.apply_theme_and_rebuild()
win.resize(1600, 900)
win.show()
app.processEvents()
# 丢弃前 3 帧(首帧含编译/分配),测后续 10 帧
import statistics
costs = []
for _ in range(13):
    t0 = time.perf_counter()
    f0 = glass.current_frame()
    end = time.time() + 1.0
    while glass.current_frame() == f0 and time.time() < end:
        app.processEvents()
    costs.append((time.perf_counter() - t0) * 1000)
print("per-frame ms: median=%.1f max=%.1f" % (statistics.median(costs[3:]), max(costs[3:])))
assert statistics.median(costs[3:]) < 20.0, "单帧中位耗时超标"
win.close()
```

Expected: `median < 20ms`(对照旧实现 40-80ms)。

- [ ] **Step 3: 全量测试 + Commit**

Run: `python run_tests.py` → 全 PASS

```bash
git add ui_qt/glass.py
git commit -m "perf(glass): 画布 0.75 分辨率绘制+动画 10fps+面板每 2 帧同步,单帧中位 <20ms"
```

---

### Task 6: 端到端验收(离屏三页 + 打包 + 真机截图)

- [ ] **Step 1: 离屏三页截图目视**(主页/部署向导/设置,各存 `_refs/v12_*.png` 并 Read):
  - 无硬边暗带;玻璃面重度磨砂、恒比背景亮;三页行文字全部可读;参考图四气质(奶白金/柔彩)。
  - 任一不达标 → 回对应 Task 调参(bright/blur 上限、软暗斑 alpha)重跑本步。

- [ ] **Step 2: 全量测试**

Run: `python run_tests.py` → 全 PASS

- [ ] **Step 3: 关旧 exe → 打包 → 启动**

```bash
powershell -NoProfile -Command "Start-Process cmd -ArgumentList '/c taskkill /F /IM 一键长草助手Qt.exe' -Verb RunAs -Wait"
cmd //c "build_exe_qt.bat" < /dev/null
powershell -NoProfile -Command "Start-Process -FilePath 'E:\Games\py\游戏助手\一键长草助手Qt\一键长草助手Qt.exe' -WorkingDirectory 'E:\Games\py\游戏助手\一键长草助手Qt'"
```

- [ ] **Step 4: 真机截图验收**(AppActivate + CopyFromScreen,Read 检查;若前台是用户内容则不抢,提示用户自行查看),`rm -rf _refs` 清理。

- [ ] **Step 5: CHANGELOG v12 + 提交**

在 CHANGELOG.md 顶部(2026-09-17 条目之前)插入"液态玻璃 v12(共享磨砂烘焙层+壁纸 v4+性能修复)"小节:记录四项根因(有效模糊仅 3-5px/硬边暗带/深字要求恒亮/每帧 4 面全管线 40-80ms)与对应修复、帧耗时实测数据、测试计数。

```bash
git add CHANGELOG.md && git commit -m "docs: 液态玻璃 v12 实施记录"
```
