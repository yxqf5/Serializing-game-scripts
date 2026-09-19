# 液态玻璃 GUI 实现文档

> 适用版本:2026-09-19(v11,悬浮小球 + 六参数调参面板 + 背景三模式)
> 参照目标:rdev/liquid-glass-react(MIT)的观感 + Apple iOS 26 Liquid Glass 设计语言
> 运行环境:PySide6 6.11.2 / numpy 2.3.4(软依赖)/ Windows 10 2004+

---

## 1. 一句话总结

**Qt Widgets 没有 CSS `backdrop-filter` 那样的"模糊控件背后真实内容"的能力,所以整套液态玻璃是靠"自绘伪 backdrop 管线"实现的:窗口最底层铺一张自绘壁纸,每个玻璃控件在自己被绘制时,取下自己脚下那块壁纸,做 模糊 → 提饱和 → 全域透镜位移(折射) → 三通道色差,再叠上白染、菲涅尔棱边高光、内发光和投影——看起来就像一块真玻璃浮在壁纸上。**

因为背景永远是"我们自己的壁纸"(静态、可复现),这个采样-加工过程可以离线计算并缓存,性能开销完全可控。这是 Qt Widgets 路线能做到"以假乱真"的前提。

---

## 2. 文件与职责地图

| 文件 | 职责 |
|---|---|
| `ui_qt/glass.py`(约 537 行) | 核心:壁纸绘制 `wallpaper()`、玻璃材质 `material()`、绘制叠加 `_paint_glass()`、参数层 `glass_params()`、三个控件类 `GlassCanvas`/`GlassCard`/`GlassPanel` |
| `ui_qt/glass_tune.py`(约 227 行) | 交互层:`GlassBall`(右下角悬浮小球)、`GlassTunePanel`(六滑杆调参面板) |
| `ui_qt/theme.py` | "液态玻璃"主题色板 + 全局 QSS(含玻璃专属的容器透明化/胶囊导航/iOS 滑块覆盖块) |
| `ui_qt/app.py` | 装配:GlassCanvas 中央画布、侧栏/队列卡/运行条的接入、小球定位与显隐、`_on_glass_changed()` 失效重绘管线 |
| `ui_qt/widgets.py` | `CornerCard`(主页头卡基类)的玻璃绘制分支与角标 |
| `ui_qt/home_page.py` | HeroCard/队列卡接入 + 投影参数 |
| `tests/test_glass_material.py` | 材质/壁纸/参数单测(5 项) |
| `settings.json → "glass"` | 全部调参的持久化位置 |

---

## 3. 渲染管线详解

### 3.1 第 0 层:壁纸 `wallpaper(size, dpr, settings)`(glass.py)

主窗口的中央部件是 `GlassCanvas`,它在 `paintEvent` 里整面绘制壁纸。壁纸有三种来源,由 `settings["glass"]["wp"]` 决定:

| `wp` | 来源 | 说明 |
|---|---|---|
| 极光 / 落日金 / 青雾 | `_PALETTES` 预设色板 | 五层绘制:①天空竖向渐变(上 45%)②6-7 枚大半径径向柔光色斑 ③地平线剪影带(两层 cubicTo 弧形,上缘清晰下缘渐隐,恰好横穿头卡底缘/队列卡顶缘——给折射提供高对比内容)④下景雾化渐变 ⑤中央径向白光提亮 |
| 图片 | `settings["glass"]["custom"]` 路径 | QImage 按 **cover** 方式(KeepAspectRatioByExpanding)缩放后居中裁剪铺满;加载失败回退"极光" |
| 纯色 | `settings["glass"]["solid"]` 色值 | 直接 `QPixmap.fill(color)`——下游材质管线对纯色图原样工作,无需特判 |

关键设计:**壁纸永远铺满整个窗口、且在玻璃控件"脚下"真实存在**。这是整套方案的地基——玻璃控件采样的是自己脚下那块壁纸,如果壁纸被不透明容器挡住(曾经踩过的坑,见 §8),玻璃就等于照着一张白纸。

缓存:静态模式按 `(宽, 高, dpr, 变体, 自定义键, _VERSION)` 存入模块级 `_CACHE`(上限 8,满则整体清空)。自定义图的键含文件 mtime,换图即时失效。

**动态模式**(`settings["glass"]["animated"]`,默认开启):柔光色斑按多频正弦缓慢漂移(每枚独立相位/频率,周期约 10-20 秒,幅度 ±5%),由 `GlassCanvas` 内置的 80ms 心跳定时器驱动——每 tick `glass.next_frame()` 推进帧计数并重绘画布,玻璃面板材质每 3 帧同步一次(磨砂低频同步无观感差异,CPU 减半);条件不满足(非玻璃主题/开关关/窗口隐藏/最小化)自动停表。动画帧不走缓存(每帧直接绘制,7 枚径向渐变 ≈2-3ms),面板材质缓存键含帧号,动画模式跳过 numpy 提饱和步骤(色相已在绘制时烘入,每帧省一次全图浮点运算)。

### 3.2 玻璃材质 `material(widget, radius)`(glass.py)——核心

这是对 CSS `backdrop-filter: blur() saturate()` + SVG `feDisplacementMap` 的 CPU 等价实现。输入是"widget 在窗口中的位置+尺寸",输出是一张**半分辨率、已设 DPR 的 QPixmap**。五步:

```
壁纸(整窗 QPixmap)
   │ ①足迹采样:widget 物理矩形外扩 margin(= blur*0.5+2 px,只作模糊出血,
   │    防止高斯边缘发黑;修正过"含 margin 压扁导致背景错位"的 bug)
   ▼
②模糊 _blur():两次"下采样→上采样"ping-pong(SmoothTransformation),
   等效高斯,默认 blur_px=10(dpr=1 时实际下采样因子 f = 10*0.5/3 ≈ 2)
   │ ③提饱和 numpy:arr = luma + (arr-luma)*saturate(默认 1.4)
   │    —— rdev 只有 blur+saturate 两项,没有 brightness;玻璃"更亮"
   │      的观感来自模糊把亮背景摊平,不叠白
   ▼
④全域线性透镜位移 + 色差(numpy 双线性采样 _bilinear()):
   位移场 = 线性斜坡 ramp_x = (0.5 - x/w)*2,  ramp_y 同理
   采样坐标 = 当前坐标 + ramp * s,其中 s = clamp(短边*magnify, 8, 40)
   → 负号等价于 rdev standard 贴图的负 scale:采样坐标向中心收敛 = 
     均匀"放大透镜",边缘因 clamp 到图内而弯折壁纸结构(折射可见处)
   三通道色差:R/G/B 分别用 f = s*(1 - aberration*k),k = 0/0.5/1
   → 通道间最大错位 ≈ s*aberration,高对比边缘出现细彩虹边
   │ ⑤裁出足迹(margin 不参与位移采样),设 DPR,按几何缓存
   ▼
QPixmap(半分辨率 dpr=0.5,绘制时被 ×2 平滑放大——材质本身是模糊的,无损观感)
```

**与 rdev 源码的对应关系**(这是调参手感的关键,读它的 MIT 源码得出的结论):

| rdev | 本实现 |
|---|---|
| `backdrop-filter: blur(4+blurAmount*32)px saturate(140%)` | `blur_px` 默认 10px、`saturate` 默认 1.4 |
| standard 贴图 = R255→0 / B255→0 的**线性斜坡**,作用于**全域**(它的"边缘掩码"其实是失效的死代码) | 全域线性 ramp 位移,非"边缘环带" |
| `feDisplacementMap` 负 scale → 采样向中心收敛(放大透镜) | ramp 同号等价,边缘 clamp 出弯折 |
| 三通道 scale 各乘 `(1 - aberration*0.05/0.1)` | 三通道 `s*(1-aberration*k)`,k=0/0.5/1 |

缓存:键 = `("mat", _VERSION, wp变体, 网格吸附x, 网格吸附y, w, h, dpr, radius)`,存为 widget 自身的 `_glass_mat`/`_glass_mat_key` 属性(单槽)。位置按 **8px 网格吸附**——列表滚动时分栏微动不至于每像素重算。`_VERSION` 是模块级调参版本号,面板每次改动 +1,全部缓存一键失效。

无 numpy 时:跳过 ③④,材质退化为纯模糊玻璃(功能不崩,效果降档)。

### 3.3 绘制叠加 `_paint_glass(widget, p, radius=None, tint_alpha=None, gloss=True)`(glass.py)

所有玻璃表面的统一出口。从底到顶:

1. **圆角路径裁剪**:`rad = min(radius, min(w,h)/2 - 1)`。`radius=None` 时取调参面板的 `radius`(0-36,拉满自动成胶囊);侧栏显式传 0(方角)。
2. **材质**:以 `p.setOpacity(gp["opacity"])` 绘制 material() 结果——**玻璃透明度**就落在这一笔(0.30-1.0,越低壁纸透得越清晰);异常时兜底画不透明乳白(绝不允许异常逃出 paintEvent,曾因此吃过暗亏,见 §8)。
3. **白染**:整面 `rgba(255,255,255,tint)`(默认 30),轻微统一亮度。
4. **gloss 纵向渐变**:顶部白 a90 → 0.3 处透明 → 底部白 a40(顶部受光)。
5. **菲涅尔棱边**(rad>0,所有高光 alpha 乘 `gp["fresnel"]` 0-2.0):
   - 1.5px 渐变环(左上 a150 → 中 a55 → 右下 a120),内缩 0.75px;
   - 1.0px 亮环(a210/a70/a150),内缩 0.4px——两层叠加出"镜面棱边";
   - 顶缘 6px 内发光带(白 a130→0,裁剪在圆角内);
   - 底缘 5px 内暗线(紫黑 a46→0,玻璃厚度感);
   - 外缘 1px 暗紫细线(a50),把玻璃从壁纸上"立"出来。
6. rad==0(侧栏):只画右缘 1px 白 a120 发丝分隔线。

### 3.4 投影(浮起感)

`QGraphicsDropShadowEffect` 挂在宿主上,随主题挂载/调参:

| 表面 | 玻璃主题参数 | 其他主题 |
|---|---|---|
| 主页头卡 | blur 40, offset (0,12), 黑 a64 | blur 14, (0,2), 黑 a38 |
| 队列卡 | 同上 | 同左 |
| 底部运行条 | blur 30, (0,8), 黑 a64 | 无投影(平板+顶线) |
| 侧栏 | blur 24, offset (6,0)(右缘落影), 紫黑 a40 | 无 |

---

## 4. 各玻璃表面的接入方式

| 表面 | 类 | 玻璃参数 | 备注 |
|---|---|---|---|
| 中央壁纸画布 | `GlassCanvas`(app.py `_build_shell`) | 整面 `wallpaper()` | 非玻璃主题填 `t["bg"]` 纯色 |
| 左侧栏 | `GlassCard(radius=0)` | 方角磨砂 + 右缘发丝线 | 显式 radius 优先于调参值 |
| 主页头卡 | `HeroCard(CornerCard)` | 调参圆角 + 白色四角 L 角标(玻璃模式角标改白,避免误读为蓝色选中框) | 非玻璃走 QSS + accent 角标 |
| 队列卡 | `GlassCard` | 调参圆角 + 大软投影 | 曾因 `home` NameError 被静默吞掉而从未接入(已修) |
| 底部运行条 | `GlassPanel` | 调参圆角(≥32 即胶囊)+ 离边悬浮(外边距 14,2,14,12) | 非玻璃回退平板;主页隐藏 |
| 调参入口 | `GlassBall`(glass_tune.py) | 48px 圆球(半径 clamp 成圆)+ 三道滑杆图标 | 固定窗口右下角 |
| 调参面板 | `GlassTunePanel(GlassCard)` | radius=14 | 玻璃主题专用 |
| 设置页分区卡 | `GlassCard` | 调参圆角 | 玻璃模式跳过 QSS 重刷 |

非玻璃主题(纸上工作台/夜间游戏台/四套复刻)全部回退:GlassCard/GlassPanel 走 `super().paintEvent()` + 全局 QSS,`_refresh_glass_button()` 隐藏小球并收起面板。

---

## 5. 主题系统集成(theme.py)

全局 QSS 在玻璃主题下追加了四组关键规则:

1. **容器全透明**(壁纸可见的前提,`QWidget#glassBody/glassBarWrap/glassPane/glassHead/glassScroll/glassPage` + `QStackedWidget`/`QSplitter`/`QScrollArea` 及其子层)。页面根、body、bar_wrap、pane、head、滚动容器都显式 `setObjectName("glass*")`。
2. **顶层弹窗不透明兜底**:`QMainWindow`(防 resize 闪黑)、`QDialog`、`QMenu`/下拉列表/`QToolTip` 用 `popup_bg`/`dialog_bg` 不透明色——半透明顶层窗口在 Windows 会渲染成黑底。
3. **胶囊导航**:nav/锚点按钮从"极简左线条"改为乳白受光胶囊。
4. **iOS 式滑块/进度条**:灰轨道 + 白圆头黑描边。

色板约束(踩坑结论):**PySide6 的 QColor 不解析 `rgba()` 字符串**(实测返回黑色)。凡被 QColor/QPen 消费的主题键(bg/gold/dim_bg/sub/accent/on_accent/log_*)必须保持不透明 `#RRGGBB`;半透明值只允许出现在 QSS 字符串或经 `theme.qcolor()`(支持 `rgba(r,g,b,a%)`)解析的路径(如 `line`、自绘开关)。

DWM 深色标题栏:按 `bg` 亮度阈值调 `DwmSetWindowAttribute(hwnd, 20, ...)`,亮色玻璃主题自动获得浅色标题栏。

---

## 6. 调参面板与持久化(glass_tune.py)

### 6.1 悬浮小球 `GlassBall`

- 48×48 的 `QAbstractButton`,`paintEvent` 直接调 `glass._paint_glass(self, p)`(方形 + 半径 clamp = 圆),再画三道"滑杆"图标(颜色随主题前景)。
- parent 是中央画布(GlassCanvas),因此**不随页面切换/列表滚动移动**;定位逻辑 `_place_glass_ball()`:运行条可见时贴其上方(lift 78px),主页隐藏运行条时贴底(16px),x 恒为右缘内缩 18px。
- 重定位触发点:`resizeEvent`、页面切换 `go()`、主题切换 `_apply_bar_float() → _refresh_glass_button()`。
- 仅玻璃主题创建/显示;切走主题自动隐藏并收起面板。

### 6.2 参数面板 `GlassTunePanel`

六根滑杆 + 背景行 + ✕ 关闭 + "恢复默认"。所有值实时写入 `self._main.settings["glass"]`(同一个 dict 对象被全部玻璃控件共享,所以 paint 时读到的是最新值),120ms 防抖后 `_apply()`:

```
_apply() → main.save_settings_soon()               ← 持久化到 settings.json
         → changed 信号 → main._on_glass_changed():
               glass.bump_version()                ← _VERSION += 1
               遍历 findChildren(QWidget):
                   清 _glass_mat_key(材质缓存失效)
                   w.update()                      ← 全量重绘
```

### 6.3 参数表(settings["glass"])

| 键 | 范围(clamp) | 默认 | 作用点 |
|---|---|---|---|
| `blur` | 2.0-24.0 | 10.0 | material 模糊 |
| `saturate` | 1.0-2.2 | 1.4 | material 提饱和 |
| `magnify` | 0-0.6 | 0.30 | 透镜位移强度(占短边比例) |
| `aberration` | 0-0.3 | 0.12 | 色差通道错位 |
| `tint` | 0-80 | 30 | 白染 alpha |
| `opacity` | 0.30-1.0 | 1.0 | 材质绘制不透明度(玻璃透明度) |
| `fresnel` | 0-2.0 | 1.0 | 棱边高光 alpha 倍率 |
| `radius` | 0-36 | 12 | 所有玻璃卡圆角(≥短边一半即胶囊) |
| `wp` | 极光/落日金/青雾/图片/纯色 | 极光 | 背景模式(旧值"自定义"自动迁移为"图片") |
| `custom` | 路径 | "" | 图片背景文件 |
| `solid` | #RRGGBB | #DCE4F5 | 纯色背景色值 |

---

## 7. 性能设计

- **半分辨率计算**:材质按 `dpr*0.5` 计算(玻璃是模糊的,×2 放大无观感损失),计算量减 75%。
- **两级缓存**:壁纸按 `(尺寸,dpr,变体,mtime,版本)` 模块级缓存;材质按 `(版本,变体,8px 吸附位置,尺寸,radius)` 每-widget 单槽缓存。拖滑杆只在松手后(120ms 防抖)触发一次全量重算,拖动过程零开销(滑杆只写 settings)。
- **首帧成本**:实测 1400×800 离屏首帧全部玻璃面 ≈230ms(3 个玻璃面),之后滚动/切页零重算(缓存命中),换壁纸/调参触发一次全量重算。
- **打包注意**:numpy 是软依赖,PyInstaller 会按 import 自动收集;若无 numpy 效果静默降级为纯模糊玻璃(不崩)。

---

## 8. 踩过的坑(给后来者的提醒)

这些全部是真实发生过的问题,改动渲染管线前先读一遍:

1. **QColor 不解析 rgba() 字符串**——返回黑色。所有进 QColor/QPen 的颜色必须 `#RRGGBB` 或走 `theme.qcolor()`。
2. **顶层弹窗(QMenu/QDialog/QToolTip)不能透明**——Windows 上渲染成黑底;必须用不透明 popup_bg/dialog_bg 兜底。
3. **paintEvent 里不允许异常逃逸**——一次 `drawPixmap` 的 ValueError 会打断 Qt 整个绘制 flush,表现为"别的地方整块消失"(头卡消失 bug)。所有采样代码 try/except + 兜底填充;但兜底本身也曾掩盖 bug(材质形状不匹配静默回退了三个版本才被发现)——**兜底要打日志**。
4. **全局 QSS 会给普通 QWidget 涂不透明底色**——壁纸因此被中间容器遮死过;需要透明的地方必须显式 objectName + QSS 规则(或 `WA_StyledBackground=False`)。
5. **采样区含 margin 时不能直接压扁到控件尺寸**——背景整体错位;margin 只能作模糊出血,位移在足迹内采样并 clamp。
6. **rdev 的"边缘掩码"是死代码**——位移贴图作用于全域(线性斜坡=均匀放大透镜);按"仅边缘"理解去调参会系统性偏差。
7. **位移过强会把壁纸结构拉成条带**——strength 必须 clamp(现为短边的 0-0.6 且上限 40 半分辨率 px)。
8. **变量作用域错误被 try/except 吞掉**——队列卡因此三个版本没接入玻璃;接入新玻璃面时不要套 try/except 包 import。

---

## 9. 已知局限与演进方向

- **玻璃后面只能是我们自己的壁纸**:Widgets 拿不到"控件背后真实合成的内容"。若要"列表滚动时玻璃实时折射下方内容",需要每帧 `grab()` + 模糊,开销大——那是 QML(`MultiEffect` + `ShaderEffectSource` + 自定义 GLSL)的主场,或混合方案(`QQuickWidget` 局部嵌入)。
- **Windows 原生 backdrop(DWM Mica/Acrylic)只能作用于整窗**,无法按控件局部使用,对本需求无帮助。
- 壁纸缓存上限 8,超过整体清空(非 LRU);极端频繁 resize 会反复重绘壁纸(可感知场景有限)。
- 纯色/深色自定义壁纸下,浅色主题文字对比度会下降——这是"亮玻璃+深色文字"体系的固有权衡,可用透明度/白染滑杆补偿。

## 10. 如何扩展

- **新增壁纸预设**:在 `_PALETTES` 加一个条目(`sky` 三段渐变 / `blobs` 柔光组 / `horizon` 两层弧带 / `haze` 雾色),面板下拉自动出现(列表来自 `_PALETTES.keys()`),持久化零改动。
- **新增玻璃参数**:`_GLASS_DEFAULTS` 加默认值与 clamp → 在作用点(material/_paint_glass)读 `gp` → 面板加一行滑杆(照抄 rows 元组)→ 缓存键如受影响记得纳入。
- **新增玻璃表面**:优先继承/使用 `GlassCard`;透明容器记得 objectName + QSS;投影挂宿主并在 `_apply_hero_shadow` 同款方法里随主题调参。

---

*本文档与代码同步于 2026-09-19;历史演进见 CHANGELOG.md(v1→v11 各版本条目),实施计划见 `docs/superpowers/plans/2026-09-19-liquid-glass-parity.md`。*
