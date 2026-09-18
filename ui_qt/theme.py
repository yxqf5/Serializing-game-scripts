# -*- coding: utf-8 -*-
"""主题与字体:七套色板 + 全局 QSS。

2026-09 UI 重设计:技术极简双模式(纸上工作台·浅 / 夜间游戏台·深);
随后复刻 tkinter 版四套主题(橙黑/绝区零/英伦/极简,色板取自旧版原文),
并新增「液态玻璃」(Apple Liquid Glass:GlassCanvas 壁纸 + 半透明玻璃面板 +
顶部受光高光 + 1px 半透明描边,大圆角,面板为白色薄染渐变)。
主题差异通过 radius(圆角)与 accent_bg/accent_bg_hover/input_bg/popup_bg/
dialog_bg/splitter_bg 等可选键进入 QSS;未提供的键按原行为回退。
注意:QColor 不解析 rgba() 字符串(会得到黑色),凡被 QColor 消费的键
(bg/gold/dim_bg/sub/accent/on_accent 及全部 log_*)必须保持不透明 #RRGGBB;
line 可为 rgba(自绘开关经 theme.qcolor 解析);card/hover_bg/各 *_soft 可用
rgba 或 qlineargradient,但用于顶层弹窗的值必须不透明(popup_bg/dialog_bg)。
字体:内置 Space Grotesk(OFL,assets/fonts)只接管拉丁/数字,中文回退用户字体。
"""
import os

from PySide6.QtGui import QFont

DISPLAY_FAMILY = "Space Grotesk"

THEMES = {
    "纸上工作台": {
        "dark": False,
        "bg": "#F7F7F5",          # paper 页面底
        "card": "#FFFFFF",        # 卡片
        "panel": "#FFFFFF",       # (旧键,等同 card)
        "line": "#DBDBD5",        # 发丝线
        "fg": "#1E211F",
        "sub": "#6F7570",
        "accent": "#1A3C2B",      # forest 品牌绿
        "accent_hover": "#24503A",
        "on_accent": "#FFFFFF",
        "ok": "#1F7A46",
        "warn": "#A8541C",
        "err": "#C2410C",
        "mint": "#9EFFBF",
        "coral": "#FF8C69",
        "gold": "#F4D35E",
        "info": "#475569",        # ⇉并行 等中性徽标
        "info_soft": "rgba(71,85,105,10%)",
        "ok_soft": "rgba(26,60,43,9%)",
        "warn_soft": "rgba(168,84,28,10%)",
        "err_soft": "rgba(194,65,12,9%)",
        "hover_bg": "#FAFBF9",
        "dim_bg": "#EFEFEA",      # 输入框/分段控件底
        # 日志终端(明暗两模式都保持深色终端观感)
        "log_bg": "#101312",
        "log_bar": "#171C19",
        "log_line": "#242B26",
        "log_fg": "#E9EDEA",
        "log_sub": "#8B948E",
        "log_accent": "#9EFFBF",
        "log_gold": "#F4D35E",
        "log_blue": "#7FB2FF",
        "radius": 2,
    },
    "夜间游戏台": {
        "dark": True,
        "bg": "#101312",
        "card": "#171C19",
        "panel": "#171C19",
        "line": "#2A332E",
        "fg": "#E9EDEA",
        "sub": "#8B948E",
        "accent": "#9EFFBF",      # 深色下主强调 = mint
        "accent_hover": "#C4FFDC",
        "on_accent": "#0B3B24",
        "ok": "#9EFFBF",
        "warn": "#FFA07E",
        "err": "#F87171",
        "mint": "#9EFFBF",
        "coral": "#FFA07E",
        "gold": "#F4D35E",
        "info": "#B7C2CE",
        "info_soft": "rgba(148,163,184,14%)",
        "ok_soft": "rgba(158,255,191,11%)",
        "warn_soft": "rgba(255,160,126,11%)",
        "err_soft": "rgba(248,113,113,11%)",
        "hover_bg": "#1C231F",
        "dim_bg": "#131714",
        "log_bg": "#0C0F0E",
        "log_bar": "#141916",
        "log_line": "#212823",
        "log_fg": "#E9EDEA",
        "log_sub": "#79837D",
        "log_accent": "#9EFFBF",
        "log_gold": "#F4D35E",
        "log_blue": "#7FB2FF",
        "radius": 2,
    },
    "液态玻璃": {
        "dark": False,
        # 亮色液态玻璃(Tahoe 风):明亮流光壁纸(GlassCanvas)+ 乳白半透明玻璃
        # 面板,白色集中在顶部受光与棱边高光;文字深色。玻璃面板用
        # card/hover_bg 的乳白渐变,壁纸透过透明容器映出色彩。
        "wallpaper": True,
        "bg": "#F3EFF7",         # 亮紫白:DWM 判亮标题栏、回退底色
        "card": "qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                "stop:0 rgba(255,255,255,0.72),stop:0.05 rgba(255,255,255,0.50),"
                "stop:0.92 rgba(255,255,255,0.42),stop:1 rgba(255,255,255,0.62))",
        "panel": "qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                 "stop:0 rgba(255,255,255,0.72),stop:0.05 rgba(255,255,255,0.50),"
                 "stop:0.92 rgba(255,255,255,0.42),stop:1 rgba(255,255,255,0.62))",
        "line": "rgba(255,255,255,0.85)",   # 玻璃棱边高光描边(自绘开关经 qcolor 解析)
        "fg": "#26243C",
        "sub": "#6A6884",
        "accent": "#0A84FF",      # iOS 蓝(亮色模式)
        "accent_hover": "#3395FF",
        "accent_bg": "qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                     "stop:0 #6FB6FF,stop:0.5 #2E96FF,stop:1 #0774E6)",
        "accent_bg_hover": "qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                           "stop:0 #8AC3FF,stop:0.5 #4AA4FF,stop:1 #1F84F0)",
        "on_accent": "#FFFFFF",
        "ok": "#34A853",
        "warn": "#E08A00",
        "err": "#E5484D",
        "mint": "#4EC98F",
        "coral": "#F08A78",
        "gold": "#DE9B00",        # QColor 消费,保持不透明
        "info": "#5F6480",
        "info_soft": "rgba(95,100,128,10%)",
        "ok_soft": "rgba(52,168,83,14%)",
        "warn_soft": "rgba(224,138,0,14%)",
        "err_soft": "rgba(229,72,77,12%)",
        "hover_bg": "qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                    "stop:0 rgba(255,255,255,0.80),stop:0.05 rgba(255,255,255,0.58),"
                    "stop:1 rgba(255,255,255,0.50))",
        "dim_bg": "#E9E4F0",      # QColor 消费,保持不透明
        "input_bg": "rgba(255,255,255,0.55)",   # 输入框:乳白磨砂
        "dialog_bg": "#F6F3FA",   # QDialog 顶层弹窗必须不透明
        "splitter_bg": "transparent",
        "popup_bg": "#F7F4FB",    # 菜单/下拉/ToolTip 顶层弹窗,必须不透明
        "log_bg": "#141225",
        "log_bar": "#1A182E",
        "log_line": "#2A2742",
        "log_fg": "#EEECF8",
        "log_sub": "#8D8AA8",
        "log_accent": "#6FB6FF",
        "log_gold": "#FFD75E",
        "log_blue": "#6FD6FF",
        "radius": 12,
    },
    # ---- 以下四套复刻自 tkinter 版(游戏助手.pyw THEMES 原文) ----
    "橙黑": {
        "dark": True,
        "bg": "#0d0d0f",
        "card": "#17171b",
        "panel": "#17171b",
        "line": "#2b2b32",
        "fg": "#f3f3f5",
        "sub": "#8b8b93",
        "accent": "#ff7a18",
        "accent_hover": "#ff9647",
        "on_accent": "#000000",
        "ok": "#3ad07f",
        "warn": "#ffc24b",
        "err": "#ff5b5b",
        "mint": "#3ad07f",
        "coral": "#ff9d6f",
        "gold": "#ffd700",
        "info": "#9ca1ad",
        "info_soft": "rgba(139,139,147,14%)",
        "ok_soft": "rgba(58,208,127,11%)",
        "warn_soft": "rgba(255,194,75,11%)",
        "err_soft": "rgba(255,91,91,11%)",
        "hover_bg": "#1d1d22",
        "dim_bg": "#101014",
        "log_bg": "#0a0a0c",
        "log_bar": "#121217",
        "log_line": "#1f1f26",
        "log_fg": "#d8d8de",
        "log_sub": "#7f7f89",
        "log_accent": "#ff9647",
        "log_gold": "#ffd700",
        "log_blue": "#4da6ff",
        "radius": 2,
    },
    "绝区零": {
        "dark": True,
        "bg": "#101012",
        "card": "#1b1b1f",
        "panel": "#1b1b1f",
        "line": "#2f2f35",
        "fg": "#ffffff",
        "sub": "#8a8a8a",
        "accent": "#ffe200",
        "accent_hover": "#fff066",
        "on_accent": "#000000",
        "ok": "#5be37a",
        "warn": "#ffd23f",
        "err": "#ff5252",
        "mint": "#5be37a",
        "coral": "#ff8a5c",
        "gold": "#ffe200",
        "info": "#a9a9b2",
        "info_soft": "rgba(138,138,138,15%)",
        "ok_soft": "rgba(91,227,122,11%)",
        "warn_soft": "rgba(255,210,63,11%)",
        "err_soft": "rgba(255,82,82,11%)",
        "hover_bg": "#232329",
        "dim_bg": "#141417",
        "log_bg": "#0b0b0d",
        "log_bar": "#101013",
        "log_line": "#1d1d22",
        "log_fg": "#e6e6e6",
        "log_sub": "#818187",
        "log_accent": "#ffe200",
        "log_gold": "#ffd700",
        "log_blue": "#4da6ff",
        "radius": 2,
    },
    "英伦": {
        "dark": True,
        "bg": "#0f2240",
        "card": "#16304f",
        "panel": "#16304f",
        "line": "#27466e",
        "fg": "#f3ecd8",
        "sub": "#a8b4cc",
        "accent": "#d11a2a",
        "accent_hover": "#e63b4b",
        "on_accent": "#ffffff",
        "ok": "#5bc88a",
        "warn": "#e6b800",
        "err": "#ff6b6b",
        "mint": "#5bc88a",
        "coral": "#ff8f6b",
        "gold": "#e3c15c",
        "info": "#93a8c8",
        "info_soft": "rgba(143,165,197,15%)",
        "ok_soft": "rgba(91,200,138,12%)",
        "warn_soft": "rgba(230,184,0,12%)",
        "err_soft": "rgba(255,107,107,11%)",
        "hover_bg": "#1b3a5e",
        "dim_bg": "#122846",
        "log_bg": "#0b1a32",
        "log_bar": "#0e2140",
        "log_line": "#1b3557",
        "log_fg": "#e8e2cf",
        "log_sub": "#7e92b2",
        "log_accent": "#e3c15c",
        "log_gold": "#e3c15c",
        "log_blue": "#6fb3ff",
        "radius": 2,
    },
    "极简": {
        "dark": False,
        "bg": "#f4f4f6",
        "card": "#ffffff",
        "panel": "#ffffff",
        "line": "#e4e4ea",
        "fg": "#1d1d1f",
        "sub": "#86868b",
        "accent": "#0a84ff",
        "accent_hover": "#3395ff",
        "on_accent": "#ffffff",
        "ok": "#1aa34a",
        "warn": "#c77700",
        "err": "#d83a3a",
        "mint": "#34c783",
        "coral": "#f97066",
        "gold": "#e8a800",
        "info": "#6e6e78",
        "info_soft": "rgba(110,110,120,10%)",
        "ok_soft": "rgba(26,163,74,10%)",
        "warn_soft": "rgba(199,119,0,10%)",
        "err_soft": "rgba(216,58,58,9%)",
        "hover_bg": "#f7f7fa",
        "dim_bg": "#ececf1",
        # 复刻:旧版极简是浅色日志区(其余主题保持深色终端)
        "log_bg": "#fbfbfd",
        "log_bar": "#f1f1f5",
        "log_line": "#e4e4ea",
        "log_fg": "#33333a",
        "log_sub": "#86868b",
        "log_accent": "#0a84ff",
        "log_gold": "#8a6d00",
        "log_blue": "#0066cc",
        "radius": 2,
    },
}

DEFAULT_THEME = "纸上工作台"

# 旧四套主题名已作为正式主题回归(见上),不再是「待迁移的遗留名」;
# 这里只保留真正已消失的名字,防止更早期的 settings 取值落到默认主题。
LEGACY_THEME_MAP = {}

FONT_SCALES = {"小": 0.9, "中": 1.0, "大": 1.15, "特大": 1.3}

MONO_FAMILY = "Consolas"


def qcolor(t: dict, key: str) -> "QColor":
    """主题色 → QColor。#hex 直接解析;rgba()/透明值(液态玻璃 line)降级为
    混合到主题底色后的不透明色,供 QPainter(QPen/QBrush)消费。"""
    from PySide6.QtGui import QColor
    v = str(t.get(key, ""))
    c = QColor(v)
    if c.isValid():
        return c
    # rgba(r,g,b,a%) / rgba(r,g,b,a)
    v2 = v.strip()
    if v2.startswith("rgba(") and v2.endswith(")"):
        parts = [x.strip() for x in v2[5:-1].split(",")]
        r, g, b = (int(float(x)) for x in parts[:3])
        a = parts[3]
        alpha = int(float(a[:-1]) * 2.55) if a.endswith("%") else int(float(a) * 255)
        if not (0 <= alpha <= 255):
            alpha = max(0, min(255, alpha))
        return QColor(r, g, b, alpha)
    return QColor(t["bg"])  # 兜底:按底色不透明处理,避免得到黑色


def current(settings: dict) -> dict:
    """settings 里的主题名(含旧名)→ 当前主题字典。"""
    name = resolve(settings)
    return THEMES[name]


def resolve(settings: dict) -> str:
    name = (settings or {}).get("theme", DEFAULT_THEME)
    name = LEGACY_THEME_MAP.get(name, name)
    return name if name in THEMES else DEFAULT_THEME


def base_pt(size: int, settings: dict) -> int:
    """tkinter F(size) ≈ Qt point(size-1) × 字号档位,最小 8。"""
    scale = FONT_SCALES.get((settings or {}).get("font_size", "中"), 1.0)
    return max(8, int(round((size - 1) * scale)))


def load_bundled_fonts():
    """加载内置 Space Grotesk 三个字重;打包(exe)与源码运行都安全,失败静默降级。"""
    fams = []
    try:
        from PySide6.QtGui import QFontDatabase
        from app_paths import resource_path
        for w in ("Regular", "Medium", "Bold"):
            path = resource_path("assets", "fonts", "SpaceGrotesk-%s.ttf" % w)
            if os.path.isfile(path):
                fid = QFontDatabase.addApplicationFont(path)
                fams.extend(QFontDatabase.applicationFontFamilies(fid))
    except Exception:
        pass
    return fams


def font(settings: dict, size: int, bold=False) -> QFont:
    f = QFont((settings or {}).get("font_family", "微软雅黑"), base_pt(size, settings))
    f.setBold(bold)
    return f


def font_display(settings: dict, size: int, bold=False, tracking=0.0) -> QFont:
    """展示字体:拉丁/数字走内置 Space Grotesk,中文经字体回退链落到用户字体。"""
    f = QFont()
    f.setFamilies([DISPLAY_FAMILY, (settings or {}).get("font_family", "微软雅黑")])
    f.setPointSize(base_pt(size, settings))
    f.setBold(bold)
    if tracking:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, tracking)
    return f


def mono_font(settings: dict, size: int, bold=False) -> QFont:
    """等宽字体(序号/路径/技术标签)。"""
    f = QFont(MONO_FAMILY, base_pt(size, settings))
    f.setBold(bold)
    return f


def qss(theme_name: str, settings: dict) -> str:
    """全局 QSS:色值取自 THEMES;圆角与强调色按钮背景按主题可变。

    radius:控件圆角(技术极简 2px / 液态玻璃 10px);rs 为小控件半径。
    accent_bg / accent_bg_hover:强调按钮背景(QSS background 值),
    缺省回退到纯色 accent / accent_hover;input_bg 缺省回退 dim_bg;
    popup_bg(菜单/下拉/ToolTip 等顶层弹窗底色)缺省回退 card——弹窗不能透半透明。
    """
    t = THEMES.get(theme_name, THEMES[DEFAULT_THEME])
    pt_small = base_pt(9, settings)
    r = int(t.get("radius", 2))
    rs = max(2, r // 2)
    accent_bg = t.get("accent_bg", t["accent"])
    accent_bg_hover = t.get("accent_bg_hover", t["accent_hover"])
    input_bg = t.get("input_bg", t["dim_bg"])
    popup_bg = t.get("popup_bg", t["card"])
    qss = f"""
    QWidget {{
        background: {t['bg']}; color: {t['fg']};
        selection-background-color: {t['accent']}; selection-color: {t['on_accent']};
    }}
    QWidget:disabled {{ color: {t['sub']}; }}
    QLabel {{ background: transparent; }}
    /* 顶层窗口兜底:液态玻璃下 QWidget 全透明,窗口本体与 QDialog 必须不透明,
       否则弹窗会渲染成黑底;QMainWindow 深底防止 resize 瞬间闪黑 */
    QMainWindow {{ background: {t['bg']}; }}
    QDialog {{ background: {t.get('dialog_bg', t['bg'])}; }}
    QFrame#sidebar {{ background: {t['card']}; border-right: 1px solid {t['line']}; }}
    QFrame#runbar {{ background: {t['card']}; border-top: 1px solid {t['line']}; }}
    QFrame#queueCard {{ background: {t['card']}; border: 1px solid {t['line']}; }}

    /* ---- 输入类 ---- */
    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {{
        background: {input_bg}; color: {t['fg']};
        border: 1px solid {t['line']}; border-radius: {r}px; padding: 5px 8px;
    }}
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus,
    QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus {{
        border-color: {t['accent']};
    }}
    QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
        color: {t['sub']}; background: {t['dim_bg']};
    }}
    QPlainTextEdit#logview {{ background: {t['log_bg']}; color: {t['log_fg']}; border: none; }}
    QPlainTextEdit#logview:focus {{ border: none; }}

    /* ---- 下拉框(含下拉列表与箭头,配色统一) ---- */
    QComboBox::drop-down {{ border: none; width: 18px; }}
    QComboBox::down-arrow {{
        image: none; width: 0px; height: 0px;
        border-left: 4px solid transparent; border-right: 4px solid transparent;
        border-top: 5px solid {t['sub']}; margin-right: 6px;
    }}
    QComboBox QAbstractItemView {{
        background: {popup_bg}; color: {t['fg']};
        border: 1px solid {t['line']}; outline: none;
        selection-background-color: {t['accent']}; selection-color: {t['on_accent']};
    }}

    /* ---- 按钮:secondary(默认) / accent / danger(描边) / ghost / nav / anchor / seg ---- */
    QPushButton {{
        background: {t['card']}; color: {t['fg']};
        border: 1px solid {t['line']}; border-radius: {r}px; padding: 6px 14px;
    }}
    QPushButton:hover {{ background: {t['hover_bg']}; border-color: {t['sub']}; }}
    QPushButton[class="accent"] {{
        background: {accent_bg}; color: {t['on_accent']}; border: none; font-weight: bold;
    }}
    QPushButton[class="accent"]:hover {{ background: {accent_bg_hover}; border: none; }}
    QPushButton[class="accent"]:disabled {{ background: {t['dim_bg']}; color: {t['sub']}; border: none; }}
    QPushButton[class="danger"] {{
        background: transparent; color: {t['err']};
        border: 1px solid {t['err']}; font-weight: bold;
    }}
    QPushButton[class="danger"]:hover {{ background: {t['err_soft']}; border: 1px solid {t['err']}; }}
    QPushButton[class="danger"]:disabled {{
        background: transparent; color: {t['sub']}; border: 1px solid {t['line']};
    }}
    QPushButton[class="ghost"] {{
        background: transparent; color: {t['sub']}; border: none; padding: 4px 8px;
    }}
    QPushButton[class="ghost"]:hover {{ background: {t['hover_bg']}; color: {t['fg']}; }}
    QPushButton[class="ghost"]:disabled {{ color: {t['line']}; background: transparent; }}
    QPushButton[class="nav"] {{
        background: transparent; color: {t['fg']}; border: none;
        border-left: 2px solid transparent; border-radius: 0;
        padding: 9px 12px; text-align: left;
    }}
    QPushButton[class="nav"]:hover {{ color: {t['accent']}; }}
    QPushButton[class="nav"][navActive="true"] {{
        color: {t['accent']}; font-weight: bold;
        border-left: 2px solid {t['accent']}; background: {t['hover_bg']};
    }}
    QPushButton[class="anchor"] {{
        background: transparent; color: {t['sub']}; border: none;
        border-left: 2px solid transparent; border-radius: 0;
        padding: 7px 10px; text-align: left;
    }}
    QPushButton[class="anchor"]:hover {{ color: {t['fg']}; }}
    QPushButton[class="anchor"][navActive="true"] {{
        color: {t['accent']}; font-weight: bold;
        border-left: 2px solid {t['accent']}; background: {t['hover_bg']};
    }}
    QPushButton[class="seg"] {{
        background: {input_bg}; color: {t['sub']}; border: 1px solid {t['line']};
        border-radius: 0; padding: 5px 14px;
    }}
    QPushButton[class="seg"]:hover {{ color: {t['fg']}; }}
    QPushButton[class="seg"]:checked {{
        background: {accent_bg}; color: {t['on_accent']}; font-weight: bold; border: 1px solid {t['accent']};
    }}
    QPushButton:disabled {{
        color: {t['sub']}; background: {t['dim_bg']}; border-color: {t['line']};
    }}
    QLabel[navActive="true"] {{ color: {t['accent']}; font-weight: bold; }}
    QWidget[navActive="true"] {{ color: {t['accent']}; }}

    /* ---- 复选框指示器(add/edit 等页仍用) ---- */
    QCheckBox {{ background: transparent; spacing: 6px; }}
    QCheckBox::indicator {{
        width: 15px; height: 15px; border: 1px solid {t['line']};
        border-radius: {rs}px; background: {t['card']};
    }}
    QCheckBox::indicator:hover {{ border-color: {t['accent']}; }}
    QCheckBox::indicator:checked {{ background: {t['accent']}; border-color: {t['accent']}; }}
    QCheckBox::indicator:disabled {{
        background: {t['bg']}; border-color: {t['line']};
    }}

    /* ---- 进度条(全局运行条用) ---- */
    QProgressBar {{
        background: {t['dim_bg']}; border: none; border-radius: {rs}px;
        min-height: 6px; max-height: 6px; text-align: center;
        color: transparent; font-size: 1px;
    }}
    QProgressBar::chunk {{ background: {t['accent']}; border-radius: {rs}px; }}

    /* ---- 滚动条:细窄、无箭头、融入主题 ---- */
    QScrollBar:vertical {{
        background: transparent; width: 8px; border: none; margin: 0;
    }}
    QScrollBar::handle:vertical {{
        background: {t['line']}; border-radius: {rs}px; min-height: 24px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {t['sub']}; }}
    QScrollBar:horizontal {{
        background: transparent; height: 8px; border: none; margin: 0;
    }}
    QScrollBar::handle:horizontal {{
        background: {t['line']}; border-radius: {rs}px; min-width: 24px;
    }}
    QScrollBar::handle:horizontal:hover {{ background: {t['sub']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

    /* ---- 分隔条 ---- */
    QSplitter::handle {{ background: {t.get('splitter_bg', t['bg'])}; }}
    QSplitter::handle:horizontal {{ width: 6px; }}
    QSplitter::handle:vertical {{ height: 4px; }}
    QSplitter::handle:hover {{ background: {t['accent']}; }}

    /* ---- 菜单 ---- */
    QMenu {{
        background: {popup_bg}; color: {t['fg']};
        border: 1px solid {t['line']}; padding: 4px;
    }}
    QMenu::item {{ padding: 5px 18px 5px 10px; border-radius: {rs}px; background: transparent; }}
    QMenu::item:selected {{ background: {t['accent']}; color: {t['on_accent']}; }}
    QMenu::item:disabled {{ color: {t['sub']}; }}
    QMenu::separator {{ height: 1px; background: {t['line']}; margin: 4px 6px; }}

    QToolTip {{
        background: {popup_bg}; color: {t['fg']};
        border: 1px solid {t['accent']}; font-size: {pt_small}pt; padding: 3px 6px;
    }}
    """
    if t.get("wallpaper"):
        # 液态玻璃专属覆盖:中间容器透明让壁纸全幅可见;导航/锚点从「极简
        # 左线条」换成乳白受光胶囊;运行条交给 GlassPanel 自绘;滑块/进度
        # 条 iOS 亮色式。
        qss += f"""
    /* ---- 液态玻璃:中间容器透明,壁纸全幅可见 ---- */
    QWidget#glassBody, QWidget#glassBarWrap, QWidget#glassPane, QWidget#glassHead,
    QWidget#glassScroll, QWidget#glassPage, QStackedWidget, QSplitter,
    QScrollArea, QScrollArea > QWidget,
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    /* ---- 液态玻璃:胶囊导航 ---- */
    QPushButton[class="nav"] {{
        border-left: none; border-radius: 11px; margin: 1px 8px;
    }}
    QPushButton[class="nav"]:hover {{ background: rgba(255,255,255,0.45); }}
    QPushButton[class="nav"][navActive="true"] {{
        border: 1px solid rgba(255,255,255,0.95);
        background: qlineargradient(x1:0,y1:0,x2:0,y2:1,
            stop:0 rgba(255,255,255,0.85),stop:0.5 rgba(255,255,255,0.62),
            stop:1 rgba(255,255,255,0.70));
    }}
    QPushButton[class="anchor"] {{
        border-left: none; border-radius: 8px; margin: 0 6px;
    }}
    QPushButton[class="anchor"]:hover {{ background: rgba(255,255,255,0.40); }}
    QPushButton[class="anchor"][navActive="true"] {{
        border: 1px solid rgba(255,255,255,0.90);
        background: rgba(255,255,255,0.62);
    }}
    QFrame#runbar {{ background: transparent; border: none; }}
    /* ---- 液态玻璃:滑块/进度条 iOS 亮色式 ---- */
    QSlider::groove:horizontal {{
        background: rgba(38,36,60,0.16); border-radius: 2px; height: 4px;
    }}
    QSlider::sub-page:horizontal {{
        background: rgba(38,36,60,0.34); border-radius: 2px; height: 4px;
    }}
    QSlider::handle:horizontal {{
        background: #FFFFFF; width: 12px; height: 12px;
        margin: -5px 0; border-radius: 6px; border: 1px solid rgba(0,0,0,12%);
    }}
    QProgressBar {{ background: rgba(38,36,60,0.14); }}
    QProgressBar::chunk {{ background: {t['accent']}; }}
    """
    return qss
