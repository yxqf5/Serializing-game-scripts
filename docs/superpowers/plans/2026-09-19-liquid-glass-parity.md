# 液态玻璃对齐 rdev/liquid-glass-react 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 Qt 版"液态玻璃"主题达到 rdev/liquid-glass-react 的实际观感：全幅富色彩结构壁纸可见、玻璃卡透出被模糊/提饱和/放大的背景、全域线性位移透镜、rdev 式高光棱边与中性投影。

**Architecture:** 保留现有 `GlassCanvas`/`GlassCard`/`GlassPanel` 自绘架构与半分辨率+缓存策略，但按 rdev 源码修正四件事：(1) 壁纸必须全幅可见（中间容器透明化）；(2) 材质=足迹内模糊+饱和+全域线性斜坡位移（rdev standard 贴图的等价物），margin 只服务模糊出血；(3) 棱边/投影按 rdev 参数复刻；(4) 修复队列卡 NameError 使最大卡面真正接入玻璃。

**Tech Stack:** PySide6 6.11.2、numpy 2.3.4（软依赖）、PyInstaller 打包（build_exe_qt.bat）。

**Spec:** 三份评审报告（本计划的事实依据）：
- Agent A《液态玻璃效果现状技术报告》——现有管线逐步描述 + 15 条弱点（含队列卡 NameError、margin 压扁、模糊缩水、壁纸被遮）。
- Agent B《rdev/liquid-glass-react 技术报告》——backdrop 链 `blur((4|12)+blurAmount*32)px saturate(sat%)`、全域线性斜坡位移贴图（负 scale=向内放大、边缘 clamp）、1.5px 双层高光环、`0 12px 40px rgba(0,0,0,.25)` 投影。
- Agent C《视觉差距实拍分析》——现 exe：壁纸仅侧栏可见、头卡为不透明渐变横幅、队列卡白板、零投影零棱边。

## Global Constraints

- 不破坏非玻璃主题（纸上工作台/夜间游戏台/四套复刻）：所有改动必须以 `t.get("wallpaper")` 分支隔离，非玻璃路径走原 QSS。
- PySide6 的 QColor 不解析 rgba() 字符串；凡被 QColor/QPen 消费的主题键必须走 `theme.qcolor()` 或保持 `#RRGGBB`。
- numpy 为软依赖：所有 numpy 代码路径必须有非 numpy 降级（材质退化为纯模糊），不允许异常逃出 paintEvent。
- 材质/壁纸必须缓存；paintEvent 内禁止逐帧重算。
- 每个任务完成即跑 `python run_tests.py`（261 项基线）+ 指定离屏渲染目视检查。
- 最终验收：提权关旧 exe → `build_exe_qt.bat` 重打包 → 启动新 exe → 截图目视对比 rdev 的 card.png/button.png。
- 主题键 QColor 消费约束下的键（bg/gold/dim_bg/sub/accent/on_accent/log_*）保持不透明 hex。

---

### Task 1: 壁纸全幅可见——中间容器透明化

**Files:**
- Modify: `ui_qt/theme.py`（qss() 末尾的 wallpaper 覆盖块，约 550-587 行）

**Interfaces:**
- Consumes: 现有 glass 覆盖块结构。
- Produces: 玻璃主题下所有普通 QWidget 容器透明，壁纸从 GlassCanvas 全幅透出；QMainWindow/QDialog 保持不透明。

- [ ] **Step 1: 在 wallpaper 覆盖块开头追加全局透明规则**

在 `theme.py` 的 `if t.get("wallpaper"):` 块内（现有 nav 胶囊规则之前）插入：

```python
    /* ---- 液态玻璃:壁纸全幅可见(中间容器全部透明) ---- */
    QWidget {{ background: transparent; }}
    QMainWindow {{ background: {t['bg']}; }}
    QDialog {{ background: {t.get('dialog_bg', t['bg'])}; }}
    QMenu {{ background: {popup_bg}; }}
    QToolTip {{ background: {popup_bg}; color: {t['fg']}; }}
```

说明：追加在文件末尾的同特异性规则会覆盖此前的 `QWidget { background: {t['bg']} }` 与早先的 QMainWindow/QDialog 规则，因此这里必须重新声明 QMainWindow/QDialog 不透明；`QPlainTextEdit#logview`、`QComboBox QAbstractItemView`、`QPushButton[class=…]` 等 ID/属性选择器特异性更高，不受影响。

- [ ] **Step 2: 离屏验证壁纸全幅可见**

```bash
cd /e/Games/py/游戏助手 && python - <<'EOF'
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.getcwd())
from PySide6.QtWidgets import QApplication
app = QApplication.instance() or QApplication([])
from ui_qt.app import MainWindow
win = MainWindow()
win.save_settings_soon = lambda: None
win.settings["theme"] = "液态玻璃"
win.apply_theme_and_rebuild()
win.resize(1400, 800)
win.show()
app.processEvents(); app.processEvents()
win.grab().save("_refs/t1_home.png")
win.close()
EOF
```

用 Read 查看 `_refs/t1_home.png`：预期主内容区（头卡与队列卡之间的空隙、标题周围）能直接看到彩色壁纸，而不是 `#F3EFF7` 平涂。若头卡/队列卡自身区域也被壁纸透出属正常（它们有自己的材质）。

- [ ] **Step 3: 回归全量测试**

Run: `python run_tests.py`
Expected: 261 项全部通过（测试用 offscreen 平台，透明容器不影响任何断言）。

- [ ] **Step 4: Commit**

```bash
git add ui_qt/theme.py && git commit -m "feat(glass): 玻璃主题下中间容器透明化,壁纸全幅可见"
```

---

### Task 2: 修复队列卡 NameError——最大卡面接入玻璃

**Files:**
- Modify: `ui_qt/home_page.py:355-358`（_build_queue_pane 内）
- Modify: `ui_qt/home_page.py` `_apply_hero_shadow`（约 372-382 行，追加队列卡投影）

**Interfaces:**
- Consumes: `ui_qt.glass.GlassCard(settings, radius=None)`；`self._settings()`（HomePage 方法，返回 settings dict）。
- Produces: `self._queue_shadow`（QGraphicsDropShadowEffect），供 `_apply_hero_shadow` 统一调参。

- [ ] **Step 1: 修复作用域错误并挂投影**

将 home_page.py `_build_queue_pane` 中：

```python
        try:
            from ui_qt.glass import GlassCard
            self._queue_card = GlassCard(home._settings())   # 液态玻璃:材质自绘
        except Exception:
            self._queue_card = QFrame()
        self._queue_card.setObjectName("queueCard")
```

改为（`home` 在此作用域不存在，应为 `self._settings()`；同时挂投影）：

```python
        from ui_qt.glass import GlassCard
        self._queue_card = GlassCard(self._settings())   # 液态玻璃:材质自绘
        self._queue_card.setObjectName("queueCard")
        self._queue_shadow = QGraphicsDropShadowEffect(self)
        self._queue_card.setGraphicsEffect(self._queue_shadow)
```

（不再 try/except——GlassCard 导入失败是必须暴露的编程错误；QFrame 分支删除。）

- [ ] **Step 2: 投影随主题统一调参**

`_apply_hero_shadow`（HomePage 方法）追加：

```python
        qs = getattr(self, "_queue_shadow", None)
        if qs is not None:
            if t.get("wallpaper"):
                qs.setBlurRadius(40)
                qs.setOffset(0, 12)
                qs.setColor(QColor(0, 0, 0, 64))
            else:
                qs.setBlurRadius(14)
                qs.setOffset(0, 2)
                qs.setColor(QColor(0, 0, 0, 38))
```

同时把 hero 投影的玻璃分支改为中性黑 `QColor(0, 0, 0, 64)`（原 (40,24,70,70) 偏紫，rdev 用 rgba(0,0,0,.25)）。

- [ ] **Step 3: 验证队列卡走玻璃材质**

Run: `python - <<'EOF'`（Task 1 的离屏脚本，输出名改为 `_refs/t2_home.png`）
用 Read 查看：队列卡区域应呈现磨砂玻璃（透出壁纸色彩、边缘有位移痕迹），不再是白色平板；卡下方应有柔和落影。
另跑：`python -c "import ast; ast.parse(open('ui_qt/home_page.py', encoding='utf-8').read())"` 确认无语法错误。

- [ ] **Step 4: 回归全量测试 + Commit**

Run: `python run_tests.py`（预期 261 项通过）

```bash
git add ui_qt/home_page.py && git commit -m "fix(glass): 修复队列卡 NameError,最大卡面接入玻璃材质与投影"
```

---

### Task 3: 壁纸 v2——带暗色地平线结构的全幅流光（供折射弯折）

**Files:**
- Modify: `ui_qt/glass.py`（wallpaper() 与 _BLOBS 常量）

**Interfaces:**
- Produces: `wallpaper(size, dpr) -> QPixmap`（签名不变）；新壁纸 = 上部亮天空 + 中部一条深紫地平线剪影带（y≈0.30-0.42，横贯全宽）+ 下部雾状浅紫 + 彩色柔光。头卡底缘/队列卡顶缘恰好横穿地平线 → 折射有高对比结构可弯折。

- [ ] **Step 1: 重写 wallpaper()**

```python
def wallpaper(size, dpr, vivid=True):
    """全幅流光壁纸:亮天空 + 深紫地平线带 + 雾状下景(rdev card.png 的
    '亮背景+暗色剪影横穿玻璃边缘'结构,让位移折射有高对比内容可弯折)。"""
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
    for y0, amp, color in ((0.34, 0.025, (58, 46, 94, 235)),
                           (0.40, 0.018, (88, 70, 130, 160))):
        path = QPainterPath()
        path.moveTo(-0.02 * w, y0 * h)
        path.cubicTo(0.30 * w, (y0 - amp) * h, 0.65 * w, (y0 + amp) * h, 1.02 * w, (y0 - amp * 0.5) * h)
        path.lineTo(1.02 * w, (y0 + 0.16) * h)
        path.lineTo(-0.02 * w, (y0 + 0.16) * h)
        path.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(*color))
        p.drawPath(path)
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
    p.drawEllipse(QRectF(-w * 0.25, -h * 0.25, w * 1.5, h * 1.5))
    p.end()
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[key] = pm
    return pm
```

同时把 `_BLOBS` 调整为分散全画面的柔光（保留现有 7 枚即可，可删去 `_SPOTS`/`_wave` 残留代码与定义）。

- [ ] **Step 2: 目视检查壁纸与文字对比**

先单独渲染壁纸查看（`glass.wallpaper(QSize(1400,800),1.0).save("_refs/t3_wall.png")`），确认：地平线带清晰但柔和、下景回到中亮度、无条纹。再跑 Task 1 的整页离屏脚本输出 `_refs/t3_home.png`，确认：页面标题（深色文字）在亮天空上清晰；地平线带恰好横穿头卡底缘与队列卡顶缘。

- [ ] **Step 3: 回归全量测试 + Commit**

Run: `python run_tests.py`（261 项通过）

```bash
git add ui_qt/glass.py && git commit -m "feat(glass): 壁纸加暗色地平线结构,为折射提供高对比内容"
```

---

### Task 4: material v2——rdev 对齐（真高斯级模糊 + 全域线性透镜 + 色散）

**Files:**
- Modify: `ui_qt/glass.py`（material() 与 _blur()）

**Interfaces:**
- Consumes: `wallpaper(size, dpr)`。
- Produces: `material(widget, radius, blur_px=12.0, saturate=1.4, magnify=0.55, aberration=0.12) -> QPixmap`（签名变化：magnify/aberration 替代 band_frac/strength_frac；brighten 删除——rdev 无 brightness，亮度来自模糊摊平亮背景）。`_paint_glass` 调用点同步更新。

- [ ] **Step 1: 重写 _blur() 为双程平滑模糊**

```python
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
```

- [ ] **Step 2: 重写 material() 核心几何**

关键修正（对照 Agent A 弱点 2/4/5 与 Agent B §C/D）：

```python
def material(widget, radius, blur_px=12.0, saturate=1.4, magnify=0.55, aberration=0.12):
    """rdev standard 模式等价:足迹内模糊+提饱和,全域线性斜坡位移
    (向内放大透镜,边缘 clamp),三通道错位色散,半分辨率计算+缓存。"""
    win = widget.window()
    dpr = widget.devicePixelRatioF()
    origin = widget.mapTo(win, QPoint(0, 0))
    gx = origin.x() // 8 * 8
    gy = origin.y() // 8 * 8
    key = ("mat", gx, gy, widget.width(), widget.height(), round(dpr, 2), int(radius))
    pm = getattr(widget, "_glass_mat", None)
    if pm is not None and getattr(widget, "_glass_mat_key", None) == key:
        return pm

    scale = dpr * 0.5
    w = max(4, int(widget.width() * scale))
    h = max(4, int(widget.height() * scale))
    src = wallpaper(win.size(), dpr)
    m = int(blur_px * dpr * 0.5) + 2          # margin 只为模糊出血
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
    out = QPixmap.fromImage(_np_to_qimage(arr)) if arr is not None else region
    out = out.scaled(w + 2 * int(m * scale), h + 2 * int(m * scale),
                     Qt.AspectRatioMode.IgnoreAspectRatio,
                     Qt.TransformationMode.SmoothTransformation)
    # 裁出足迹(margin 只用于模糊出血,位移在足迹内采样并 clamp——与 rdev 一致)
    mo = int(m * scale)
    out = out.copy(mo, mo, w, h)

    if _np is not None and w >= 16 and h >= 16:
        img = _qimage_to_np(out.toImage())
        hh, ww = img.shape[:2]
        ys, xs = _np.mgrid[0:hh, 0:ww].astype(_np.float32)
        # rdev standard 贴图等价:线性斜坡,负 scale → 采样坐标向中心收敛(放大透镜)
        s = _np.clip(min(ww, hh) * magnify, 8, 40)      # 半程位移(半分辨率 px)
        off_x = s * (0.5 - xs / ww) * 2                 # x=0 → +s ; x=ww → -s
        off_y = s * (0.5 - ys / hh) * 2
        # 三通道色散(rdev: G/B scale 各乘 (1 - ab·0.05/0.1))
        chan = []
        for k in (0.0, 0.5, 1.0):                       # R/G/B 的相对位移系数
            f = s * (1 - aberration * k)
            sx = _np.clip(xs + off_x * (f / s) / 2, 0, ww - 1.001)
            sy = _np.clip(ys + off_y * (f / s) / 2, 0, hh - 1.001)
            chan.append(_bilinear(img, sx, sy))
        img[..., 0], img[..., 1], img[..., 2] = chan[0][..., 0], chan[1][..., 1], chan[2][..., 2]
        img[..., 3] = 255.0
        out = QPixmap.fromImage(_np_to_qimage(img))

    out.setDevicePixelRatio(scale)
    widget._glass_mat_key = key
    widget._glass_mat = out
    return out
```

- [ ] **Step 3: 单测位移几何**

新增 `tests/test_glass_material.py`：

```python
import os, sys
import unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtCore import Qt

class TestGlassMaterial(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from ui_qt import glass
        cls.glass = glass
        cls.host = QWidget()
        cls.host.resize(800, 600)
        cls.host.setAttribute(Qt.WA_StyledBackground, False)

    def test_material_no_exception_and_opaque(self):
        panel = QWidget(self.host)
        panel._settings = {"theme": "液态玻璃"}
        panel.setGeometry(100, 100, 300, 120)
        self.host.show()
        self.app.processEvents()
        mat = self.glass.material(panel, 12)
        img = mat.toImage()
        self.assertEqual(img.width(), int(300 * 0.5))
        c = img.pixelColor(img.width() // 2, img.height() // 2)
        self.assertEqual(c.alpha(), 255)

    def test_material_cache_hit(self):
        panel = QWidget(self.host)
        panel._settings = {"theme": "液态玻璃"}
        panel.setGeometry(50, 50, 200, 100)
        self.host.show()
        self.app.processEvents()
        m1 = self.glass.material(panel, 12)
        m2 = self.glass.material(panel, 12)
        self.assertIs(m1, m2)

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 4: 跑新单测 + 全量测试**

Run: `python -m unittest tests.test_glass_material -v`（预期 2 项通过）
Run: `python run_tests.py`（预期 261+2 项通过）

- [ ] **Step 5: 离屏目视检查**

跑 Task 1 的整页离屏脚本输出 `_refs/t4_home.png`：预期头卡/队列卡内部呈现"均匀放大的磨砂背景"，地平线带在卡内被放大弯曲、边缘无撕裂条纹。

- [ ] **Step 6: Commit**

```bash
git add ui_qt/glass.py tests/test_glass_material.py && git commit -m "feat(glass): material 对齐 rdev——真模糊+全域线性透镜位移+色散+单测"
```

---

### Task 5: rdev 式棱边与投影

**Files:**
- Modify: `ui_qt/glass.py`（_paint_glass 的棱边与叠加层）
- Modify: `ui_qt/widgets.py`（CornerCard._paint_corners：玻璃模式下停用蓝色角标）

**Interfaces:**
- Consumes: Task 4 的 material()。
- Produces: `_paint_glass(widget, p, radius, tint_alpha=30, gloss=True)`（tint 默认 30）。

- [ ] **Step 1: 棱边按 rdev 复刻（双层环 + 内高光 + 外暗线）**

替换 `_paint_glass` 中现有棱边段（rad>0 分支）：

```python
    if rad > 0:
        # rdev: 1.5px 环带两层渐变(screen α.2 + overlay α.32)+ inset 白/暗线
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
        # inset: 顶缘内白线 + 底缘内暗线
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
```

并把 `_paint_glass` 默认 `tint_alpha=26` 改为 `30`，gloss 顶部 a64 改 a90（对应 rdev 顶部内发光带）。

- [ ] **Step 2: 玻璃模式下停用头卡蓝色角标**

`widgets.py` `CornerCard.paintEvent` 玻璃分支中，`self._paint_corners()` 改为 `self._paint_corners(glass=True)`；`_paint_corners(self, glass=False)` 在 glass=True 时把 pen 色从 `t["accent"]` 改为 `QColor(255, 255, 255, 160)`（白角标，消除"蓝色选中框"观感）。

- [ ] **Step 3: 侧栏投影**

`app.py` `_build_sidebar` 末尾：玻璃主题下给侧栏挂 `QGraphicsDropShadowEffect(blur 24, offset (6,0), QColor(60,40,90,40))`（右侧落影，体现侧栏浮在壁纸上）；非玻璃不挂。挂载/更新逻辑放进 `_apply_bar_float` 同级新方法 `_apply_sidebar_shadow()`，并在 `apply_theme_and_rebuild` 中调用。

- [ ] **Step 4: 离屏目视 + 回归测试**

跑 Task 1 离屏脚本输出 `_refs/t5_home.png`：预期每张玻璃卡顶部有 1-2px 白亮棱边、边缘有细微色散彩边、卡片下方有弥散落影、头卡不再有蓝色选中框观感。
Run: `python run_tests.py`（全部通过）

- [ ] **Step 5: Commit**

```bash
git add ui_qt/glass.py ui_qt/widgets.py ui_qt/app.py && git commit -m "feat(glass): rdev 式双层高光棱边/内发光/中性投影,玻璃模式停用蓝色角标"
```

---

### Task 6: 设置页"假玻璃"统一

**Files:**
- Modify: `ui_qt/settings_page.py`（_section 的 secCard、_ModeCard）

**Interfaces:**
- Consumes: `ui_qt.glass.GlassCard`。
- Produces: 设置页分区卡在玻璃主题下使用真实玻璃材质，与其他页面观感一致。

- [ ] **Step 1: secCard 换 GlassCard**

`_section()`（settings_page.py 约 424-433 行）中 `card = QFrame()` 改为与 Task 2 相同的 GlassCard 分支（`GlassCard(self.main.settings)`，导入放文件顶部 try/except 处统一处理），玻璃模式下跳过 `card.setStyleSheet(...)`（_refresh 内同点同步跳过）。

- [ ] **Step 2: 离屏目视 + 回归测试**

跑 Task 1 离屏脚本，`win.go("settings")` 后输出 `_refs/t6_settings.png`：预期设置页各分区卡为磨砂玻璃，与主页观感一致。
Run: `python run_tests.py`（全部通过）

- [ ] **Step 3: Commit**

```bash
git add ui_qt/settings_page.py && git commit -m "feat(glass): 设置页分区卡接入真实玻璃材质"
```

---

### Task 7: 端到端验收（打包 + 真机截图对比）

**Files:**
- 无代码修改（验收任务）

- [ ] **Step 1: 全量测试**

Run: `python run_tests.py`（全部通过）

- [ ] **Step 2: 关旧 exe → 打包 → 启动**

```bash
powershell -NoProfile -Command "Start-Process cmd -ArgumentList '/c taskkill /F /IM 一键长草助手Qt.exe' -Verb RunAs -Wait"
cmd //c "build_exe_qt.bat" < /dev/null
powershell -NoProfile -Command "Start-Process -FilePath 'E:\Games\py\游戏助手\一键长草助手Qt\一键长草助手Qt.exe' -WorkingDirectory 'E:\Games\py\游戏助手\一键长草助手Qt'"
```

- [ ] **Step 3: 真机截图对比 rdev card.png/button.png**

用 PowerShell CopyFromScreen 截全屏，Read 查看，逐项核对 Agent C 的五类差距清单：壁纸全幅可见 ✓、玻璃透出背景色且更亮更糊 ✓、边缘亮棱边+色散 ✓、卡片落影 ✓、无条纹/无蓝色选中框 ✓。任一项不达标回到对应任务微调参数（material 的 blur_px/magnify/aberration、壁纸 _BLOBS）后重复本任务。

- [ ] **Step 4: Commit（如有参数微调）+ CHANGELOG**

```bash
git add -A ui_qt && git commit -m "tune(glass): 真机验收参数微调"
```

CHANGELOG 追加"液态玻璃 v9(多 agent 评审后对齐 rdev)"小节，记录三份报告要点与本计划任务映射。
