# -*- coding: utf-8 -*-
"""设置页:锚点导航 + 分区卡片(外观/字体/助手路径/日志/定时任务)。

2026-09 UI 重设计:左侧 mono 序号锚点导航 + 右侧分区卡片;外观改为
「纸上工作台(浅)/夜间游戏台(深)」双模式卡(旧四主题经 theme.LEGACY_THEME_MAP
自动迁移)。全部设置键与写回逻辑与旧版一致:主题/字体即时生效并记忆,
助手根目录、日志保留策略、定时任务变化立即写盘并重算调度(schedule_core)。
"""
import os

import log_saver
import notify_core
import preset_resolver
import run_stats
import schedule_core

import ui_qt.core_glue as glue
from ui_qt import theme
try:
    from ui_qt.glass import GlassCard
except Exception:
    GlassCard = None
from ui_qt.widgets import SegmentedControl, Switch

from PySide6.QtCore import Qt, QTime, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox, QTimeEdit,
    QVBoxLayout, QWidget,
)

# 照抄旧版 FONT_FAMILIES
FONT_FAMILIES = ["微软雅黑", "Microsoft YaHei UI", "黑体", "等线", "宋体", "Arial"]


def _theme_of(settings):
    return theme.current(settings)


class _ModeCard(QFrame):
    """外观模式卡:迷你界面预览(色块条)+ 名称/使用中徽标,整卡可点击。"""

    clicked = Signal(str)

    def __init__(self, name, th, selected, settings):
        super().__init__()
        self._name = name
        self._settings = settings
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        t = _theme_of(settings)
        border = ("2px solid %s" % t["accent"]) if selected else ("1px solid %s" % t["line"])
        self.setObjectName("modeCard")
        self.setStyleSheet("QFrame#modeCard { background:%s; border:%s; border-radius:%spx; }"
                           % (t["card"], border, t.get("radius", 2)))

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # 迷你预览:该模式的页面底色 + 主色条 + 卡片块(圆角跟随该主题)
        prev = QFrame()
        prev.setFixedHeight(64)
        prev.setObjectName("modePrev")
        # QSS 圆角不裁剪子控件:预览区是卡片顶部色块,需自带上圆角贴住卡壳
        prev_bg = th["bg"]
        if th.get("wallpaper"):   # 玻璃主题:预览用壁纸缩影渐变
            try:
                from ui_qt.glass import MINI_QSS
                prev_bg = MINI_QSS
            except Exception:
                pass
        prev.setStyleSheet("QFrame#modePrev { background:%s; border:none;"
                           "border-top-left-radius:%spx; border-top-right-radius:%spx; }"
                           % (prev_bg, t.get("radius", 2), t.get("radius", 2)))
        pv = QVBoxLayout(prev)
        pv.setContentsMargins(14, 12, 14, 12)
        pv.setSpacing(6)
        bar = QFrame()
        bar.setFixedHeight(6)
        bar.setFixedWidth(120)
        bar.setStyleSheet("background:%s;border:none;border-radius:3px;" % th["accent"])
        pv.addWidget(bar)
        block = QFrame()
        block.setFixedHeight(24)
        block.setStyleSheet("background:%s;border:1px solid %s;border-radius:%spx;"
                            % (th["card"], th["line"], th.get("radius", 2)))
        pv.addWidget(block)
        pv.addStretch(1)
        v.addWidget(prev)

        # 名称 + 使用中徽标
        info = QHBoxLayout()
        info.setContentsMargins(14, 9, 12, 9)
        name_lbl = QLabel(name)
        name_lbl.setFont(theme.font(settings, 11, True))
        name_lbl.setStyleSheet("color:%s;border:none;background:transparent;" % t["fg"])
        info.addWidget(name_lbl)
        info.addStretch(1)
        mark = "● 使用中" if selected else "点击应用"
        mark_color = t["ok"] if selected else t["sub"]
        mark_lbl = QLabel(mark)
        mark_lbl.setFont(theme.font(settings, 9))
        mark_lbl.setStyleSheet("color:%s;border:none;background:transparent;" % mark_color)
        info.addWidget(mark_lbl)
        v.addLayout(info)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._name)
        super().mouseReleaseEvent(ev)


class SettingsPage(QWidget):
    # 测试邮件发送线程 → 主线程日志桥(Queued Connection 保证线程安全)
    notify_logged = Signal(str, str)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self._loading = True  # refresh() 同步控件时不触发写回
        self._mode_cards = []
        self._sections = {}   # key → (按钮, 分区卡)
        self._anchor_active = None
        self._styled_sections = []   # (分区卡, 描述, 标题):主题切换后重刷内联配色
        self.notify_logged.connect(self._log_line)

        page = QVBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)

        # ---- 页头(固定) + 左锚点导航 + 右滚动分区 ----
        header = QWidget()
        hl = QVBoxLayout(header)
        hl.setContentsMargins(22, 16, 22, 10)
        hl.setSpacing(2)
        title = QLabel("设置")
        title.setFont(theme.font_display(main.settings, 21, True))
        hl.addWidget(title)
        self._desc = QLabel("改动会立即保存并自动记忆。")
        self._desc.setFont(theme.font(main.settings, 9))
        hl.addWidget(self._desc)
        page.addWidget(header)

        content = QHBoxLayout()
        content.setContentsMargins(22, 0, 22, 18)
        content.setSpacing(16)
        page.addLayout(content, 1)

        nav_box = QWidget()
        nav_box.setFixedWidth(150)
        nav = QVBoxLayout(nav_box)
        nav.setContentsMargins(0, 2, 0, 0)
        nav.setSpacing(2)
        self._anchors = {}
        for key, label in (("appearance", "外观"), ("font", "字体"),
                           ("path", "助手路径"), ("log", "日志"),
                           ("display", "运行时分辨率"),
                           ("schedule", "定时任务"), ("runtime", "运行时长"),
                           ("notify", "邮件通知"),
                           ("general", "通用")):
            btn = QPushButton(label)   # 文本在 _section() 里补 mono 序号
            btn.setProperty("class", "anchor")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFont(theme.font(main.settings, 11))
            btn.clicked.connect(lambda _=False, k=key: self._scroll_to(k))
            nav.addWidget(btn)
            self._anchors[key] = btn
        nav.addStretch(1)
        content.addWidget(nav_box, 0, Qt.AlignmentFlag.AlignTop)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        content.addWidget(self._scroll, 1)

        body = QWidget()
        body.setObjectName("glassScroll")   # 玻璃主题:透明
        self._scroll.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(0, 2, 8, 8)
        root.setSpacing(14)

        # ---- 01 外观 ----
        sec = self._section(root, "appearance", "01", "外观",
                            "选择一款主题，立即生效并自动记忆。")
        mode_host = QWidget()
        self._mode_grid = QGridLayout(mode_host)
        self._mode_grid.setContentsMargins(0, 2, 0, 2)
        self._mode_grid.setSpacing(10)
        sec.layout().addWidget(mode_host)
        crow = QHBoxLayout()
        crow.setSpacing(12)
        crow.addWidget(QLabel("关闭主窗口时"))
        self._close_combo = QComboBox()
        self._close_combo.addItem("最小化到托盘（助手继续运行，从托盘图标退出）", True)
        self._close_combo.addItem("退出程序", False)
        self._close_combo.currentIndexChanged.connect(self._on_close_changed)
        crow.addWidget(self._close_combo)
        crow.addStretch(1)
        sec.layout().addLayout(crow)

        # ---- 02 字体 ----
        sec = self._section(root, "font", "02", "字体",
                            "若觉得字体偏小或偏大，调整字号档位即可；高分屏已自动做清晰化处理。")
        frow = QHBoxLayout()
        frow.setSpacing(12)
        frow.addWidget(QLabel("界面字体"))
        self._font_combo = QComboBox()
        self._font_combo.addItems(FONT_FAMILIES)
        self._font_combo.setMinimumWidth(170)
        self._font_combo.currentTextChanged.connect(self._on_font_family)
        frow.addWidget(self._font_combo)
        frow.addSpacing(16)
        frow.addWidget(QLabel("字号档位"))
        self._size_seg = SegmentedControl([(k, k) for k in theme.FONT_SCALES])
        self._size_seg.changed.connect(self._on_size_changed)
        frow.addWidget(self._size_seg)
        frow.addStretch(1)
        sec.layout().addLayout(frow)
        self._font_preview = QLabel("预览：绝区零 · OneDragon    ✓ 就绪    E:\\Games\\py\\BetterGI")
        sec.layout().addWidget(self._font_preview)

        # ---- 03 助手路径 ----
        sec = self._section(root, "path", "03", "助手安装根目录",
                            "自动搜索启动器时优先扫描这个目录（部署向导里也可以设置）；"
                            "留空则扫描所有固定硬盘的常见位置。")
        srow = QHBoxLayout()
        srow.setSpacing(8)
        self._root_edit = QLineEdit()
        self._root_edit.setReadOnly(True)
        srow.addWidget(self._root_edit, 1)
        btn_pick = QPushButton("选择目录…")
        btn_pick.clicked.connect(self._pick_root)
        srow.addWidget(btn_pick)
        self._btn_clear_root = QPushButton("清除")
        self._btn_clear_root.setProperty("class", "ghost")
        self._btn_clear_root.clicked.connect(self._clear_root)
        srow.addWidget(self._btn_clear_root)
        btn_clear_cache = QPushButton("清除缓存")
        btn_clear_cache.setProperty("class", "ghost")
        btn_clear_cache.setToolTip("清空启动器路径缓存(path_cache)，下次重新探测。")
        btn_clear_cache.clicked.connect(self._clear_path_cache)
        srow.addWidget(btn_clear_cache)
        sec.layout().addLayout(srow)

        # ---- 04 日志 ----
        sec = self._section(root, "log", "04", "日志自动保存",
                            "每次运行结束自动保存到 logs\\YYYY-MM-DD.md，一天多次运行用分割线隔开；"
                            "超过保留期的旧日志在启动/保存时自动清理。")
        rrow = QHBoxLayout()
        rrow.setSpacing(12)
        self._retention_seg = SegmentedControl([("week", "保留最近一周"),
                                                ("month", "保留最近一个月"),
                                                ("forever", "一直保存")])
        self._retention_seg.changed.connect(self._on_retention_changed)
        rrow.addWidget(self._retention_seg)
        rrow.addStretch(1)
        btn_logs = QPushButton("打开日志目录")
        btn_logs.setProperty("class", "ghost")
        btn_logs.clicked.connect(self._open_log_dir)
        rrow.addWidget(btn_logs)
        sec.layout().addLayout(rrow)

        # ---- 05 运行时分辨率 ----
        sec = self._section(root, "display", "05", "运行时分辨率",
                            "开源脚本普遍只支持 16:9（1080P/2K）。开启后，开始运行时自动"
                            "切到所选分辨率，运行结束/停止自动恢复；程序意外退出时下次"
                            "启动也会自动恢复。仅对主显示器生效。开跑前还会把原神"
                            "游戏内的分辨率暂同步成该值（防止游戏把桌面顶回非 16:9），"
                            "结束后自动还原。")
        resrow = QHBoxLayout()
        resrow.setSpacing(12)
        resrow.addWidget(QLabel("跑脚本时切换到："))
        self._res_combo = QComboBox()
        self._res_combo.addItem("不切换（保持当前分辨率）", "off")
        self._res_combo.addItem("1920 × 1080", "1920x1080")
        self._res_combo.addItem("2560 × 1440", "2560x1440")
        resrow.addWidget(self._res_combo)
        resrow.addStretch(1)
        self._res_combo.currentIndexChanged.connect(self._on_res_changed)
        sec.layout().addLayout(resrow)

        # ---- 06 定时任务 ----
        sec = self._section(root, "schedule", "06", "定时任务",
                            "每天到点后弹出倒计时确认框：点「立即运行」或等倒计时归零自动开始；"
                            "点「跳过」则本次不运行。需要助手保持开启（可以最小化）。"
                            "睡眠中的电脑会被「唤醒计时器」唤醒（需电源计划允许）；"
                            "锁屏下脚本无法截屏/模拟鼠标、会跳过本次——请保持不锁屏"
                            "（显示器可以关闭）。")
        head_row = QHBoxLayout()
        head_row.setSpacing(12)
        self._next_lbl = QLabel("")
        self._next_lbl.setFont(theme.mono_font(main.settings, 9))
        head_row.addWidget(self._next_lbl)
        head_row.addStretch(1)
        head_row.addWidget(QLabel("启用每日定时运行"))
        self._sched_switch = Switch(main.settings)
        self._sched_switch.toggled.connect(self._on_sched_changed)
        head_row.addWidget(self._sched_switch)
        sec.layout().addLayout(head_row)
        drow = QHBoxLayout()
        drow.setSpacing(8)
        drow.addWidget(QLabel("每天"))
        self._sched_time = QTimeEdit()
        self._sched_time.setDisplayFormat("HH:mm")
        self._sched_time.timeChanged.connect(self._on_sched_changed)
        drow.addWidget(self._sched_time)
        drow.addWidget(QLabel("开始，确认倒计时"))
        self._sched_count = QSpinBox()
        self._sched_count.setRange(schedule_core.COUNTDOWN_MIN,
                                   schedule_core.COUNTDOWN_MAX)
        self._sched_count.setSuffix(" 秒")
        self._sched_count.setToolTip("到点后弹窗倒计时的秒数；倒计时归零自动开始，"
                                     "期间可随时点「跳过本次」。")
        self._sched_count.valueChanged.connect(self._on_sched_changed)
        drow.addWidget(self._sched_count)
        drow.addStretch(1)
        sec.layout().addLayout(drow)
        prow = QHBoxLayout()
        prow.setSpacing(8)
        prow.addWidget(QLabel("等待定时期间"))
        self._sched_keep_awake = Switch(main.settings)
        self._sched_keep_awake.toggled.connect(self._on_sched_changed)
        prow.addWidget(self._sched_keep_awake)
        prow.addWidget(QLabel("阻止电脑自动睡眠（长时间无操作约 5 分钟会自动关闭"
                              "显示器；关闭本项改为「睡眠 + 唤醒计时器」时，请确保"
                              "电源计划允许唤醒计时器）"))
        prow.addStretch(1)
        sec.layout().addLayout(prow)

        # ---- 07 运行时长 ----
        sec = self._section(root, "runtime", "07", "单轮运行时长上限",
                            "整轮任务（含并行）从开始到结束超过该时长仍未跑完，多半是"
                            "卡在了某个游戏/脚本里：自动结束本轮，关闭仍在运行的脚本和"
                            "游戏，剩余任务不再启动；日志照常保存、邮件照常发送。"
                            "「重置为平均值」按日志里正常完整运行（全部完成）的平均"
                            "耗时自动填入。设为 0 表示不限制。")
        cap_row = QHBoxLayout()
        cap_row.setSpacing(8)
        cap_row.addWidget(QLabel("单轮最长运行"))
        self._cap_spin = QSpinBox()
        self._cap_spin.setRange(run_stats.OFF_VALUE, run_stats.MAX_TIMEOUT_MIN)
        self._cap_spin.setSuffix(" 分钟")
        self._cap_spin.setSpecialValueText("不限制")
        self._cap_spin.setToolTip("从本轮开始运行到全部任务结束的总时长，到点强制收尾。"
                                  "0 = 不限制。")
        self._cap_spin.valueChanged.connect(self._on_cap_changed)
        cap_row.addWidget(self._cap_spin)
        self._btn_cap_reset = QPushButton("重置为平均值")
        self._btn_cap_reset.setProperty("class", "ghost")
        self._btn_cap_reset.setToolTip("按日志统计的「正常完整运行平均耗时」填入；"
                                       "无可用统计时回退默认 %d 分钟。"
                                       % run_stats.FALLBACK_TIMEOUT_MIN)
        self._btn_cap_reset.clicked.connect(self._on_cap_reset)
        cap_row.addWidget(self._btn_cap_reset)
        cap_row.addStretch(1)
        sec.layout().addLayout(cap_row)
        self._cap_hint = QLabel("")
        self._cap_hint.setFont(theme.mono_font(main.settings, 9))
        self._cap_hint.setWordWrap(True)
        sec.layout().addWidget(self._cap_hint)

        # 每个任务单独的时长上限:展开区,动态按当前已配置的任务生成
        # (配了几个任务就显示几行),值写入各插件 json 的 max_run_min
        self._task_cap_check = QCheckBox("▸ 展开设置每个任务的时长上限")
        self._task_cap_check.setFont(theme.font(main.settings, 11, True))
        self._task_cap_check.setChecked(False)
        self._task_cap_check.toggled.connect(self._on_task_cap_toggle)
        sec.layout().addWidget(self._task_cap_check)

        self._task_cap_frame = QWidget()
        tv = QVBoxLayout(self._task_cap_frame)
        tv.setContentsMargins(0, 6, 0, 4)
        tv.setSpacing(8)
        self._task_cap_hint = QLabel(
            "0（自动）= 按该游戏历史成功耗时统计设定（约正常耗时 2 倍余量）；"
            "填正数 = 手动硬上限：该任务从开始到结束超过即判定卡住，自动关闭"
            "游戏与助手并继续下一个任务。单任务上限不能超过上面的单轮总时长，"
            "改小总时长后各行会自动跟着收紧。")
        self._task_cap_hint.setFont(theme.font(main.settings, 9))
        self._task_cap_hint.setWordWrap(True)
        tv.addWidget(self._task_cap_hint)
        self._task_cap_rows_v = QVBoxLayout()
        self._task_cap_rows_v.setSpacing(8)   # 行距与其他设置行一致,不再挤成一团
        tv.addLayout(self._task_cap_rows_v)
        sec.layout().addWidget(self._task_cap_frame)
        self._task_cap_frame.setVisible(False)
        self._task_cap_rows = []   # [(plugin dict, QSpinBox)]

        # ---- 08 邮件通知 ----
        sec = self._section(root, "notify", "08", "邮件通知",
                            "任务队列跑完后，自动把「每日奖励完成情况汇总」发到你的"
                            "邮箱。手机上装QQ邮箱APP、或在微信开启「QQ邮箱提醒」"
                            "公众号，即可像消息一样收到推送。用的是邮箱官方免费的 "
                            "SMTP 发信功能，不产生任何费用。首次使用：登录QQ邮箱"
                            "网页版 → 设置 → 账号 → 开启「IMAP/SMTP服务」并生成"
                            "「授权码」（163邮箱在 设置 → POP3/SMTP/IMAP 里开启）。"
                            "注意填的是授权码，不是邮箱登录密码。")
        nrow = QHBoxLayout()
        nrow.setSpacing(12)
        nrow.addWidget(QLabel("任务结束后发送汇总邮件"))
        self._notify_switch = Switch(main.settings)
        self._notify_switch.toggled.connect(self._on_notify_changed)
        nrow.addWidget(self._notify_switch)
        nrow.addStretch(1)
        sec.layout().addLayout(nrow)
        prow2 = QHBoxLayout()
        prow2.setSpacing(8)
        prow2.addWidget(QLabel("邮箱类型"))
        self._notify_provider = QComboBox()
        self._notify_provider.addItem("QQ邮箱（smtp.qq.com）", "qq")
        self._notify_provider.addItem("163邮箱（smtp.163.com）", "163")
        self._notify_provider.addItem("自定义", "custom")
        self._notify_provider.currentIndexChanged.connect(
            self._on_notify_provider_changed)
        prow2.addWidget(self._notify_provider)
        self._notify_host_lbl = QLabel("SMTP服务器")
        prow2.addWidget(self._notify_host_lbl)
        self._notify_host = QLineEdit()
        self._notify_host.setPlaceholderText("如 smtp.qq.com")
        self._notify_host.setFixedWidth(150)
        self._notify_host.editingFinished.connect(self._on_notify_changed)
        prow2.addWidget(self._notify_host)
        self._notify_port_lbl = QLabel("端口")
        prow2.addWidget(self._notify_port_lbl)
        self._notify_port = QSpinBox()
        self._notify_port.setRange(1, 65535)
        self._notify_port.valueChanged.connect(self._on_notify_changed)
        prow2.addWidget(self._notify_port)
        prow2.addStretch(1)
        sec.layout().addLayout(prow2)
        arow = QHBoxLayout()
        arow.setSpacing(8)
        arow.addWidget(QLabel("登录邮箱"))
        self._notify_user = QLineEdit()
        self._notify_user.setPlaceholderText("用于发件的邮箱，如 xxx@qq.com")
        self._notify_user.setMinimumWidth(190)
        self._notify_user.editingFinished.connect(self._on_notify_changed)
        arow.addWidget(self._notify_user)
        arow.addWidget(QLabel("授权码"))
        self._notify_code = QLineEdit()
        self._notify_code.setEchoMode(QLineEdit.EchoMode.Password)
        self._notify_code.setPlaceholderText("邮箱设置里生成的授权码")
        self._notify_code.setMinimumWidth(150)
        self._notify_code.editingFinished.connect(self._on_notify_changed)
        arow.addWidget(self._notify_code)
        arow.addStretch(1)
        sec.layout().addLayout(arow)
        rrow2 = QHBoxLayout()
        rrow2.setSpacing(8)
        rrow2.addWidget(QLabel("收件邮箱"))
        self._notify_receiver = QLineEdit()
        self._notify_receiver.setPlaceholderText("留空 = 发给登录邮箱自己")
        self._notify_receiver.setMinimumWidth(190)
        self._notify_receiver.editingFinished.connect(self._on_notify_changed)
        rrow2.addWidget(self._notify_receiver)
        self._btn_notify_test = QPushButton("发送测试邮件")
        self._btn_notify_test.setToolTip("用当前填写的内容发一封验证邮件，"
                                         "结果会显示在主页日志里。")
        self._btn_notify_test.clicked.connect(self._send_test_email)
        rrow2.addWidget(self._btn_notify_test)
        rrow2.addStretch(1)
        sec.layout().addLayout(rrow2)

        # ---- 09 通用 ----
        sec = self._section(root, "general", "09", "通用",
                            "程序行为设置；涉及进程的更改在下次启动助手后生效。")
        grow = QHBoxLayout()
        grow.setSpacing(12)
        grow.addWidget(QLabel("仅允许同时运行一个助手"))
        self._single_instance_switch = Switch(main.settings)
        self._single_instance_switch.toggled.connect(
            self._on_single_instance_changed)
        grow.addWidget(self._single_instance_switch)
        grow.addStretch(1)
        sec.layout().addLayout(grow)
        self._general_hint = QLabel(
            "开启后，重复启动助手只会把已在运行的窗口带到前台，不会出现第二个"
            "实例（防止两个助手同时抢鼠标、各自按定时重复跑队列）。"
            "更改在下次启动后生效。")
        self._general_hint.setFont(theme.font(main.settings, 9))
        self._general_hint.setWordWrap(True)
        sec.layout().addWidget(self._general_hint)

        self._scroll.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.refresh()
        self._loading = False

    # ---- 分区卡片 / 锚点 ----
    def _section(self, root, key, index, title, desc):
        t = _theme_of(self.main.settings)
        if GlassCard is not None and t.get("wallpaper"):
            card = GlassCard(self.main.settings)   # 液态玻璃:材质自绘
            card.setObjectName("secCard")
        else:
            card = QFrame()
            card.setObjectName("secCard")
            card.setStyleSheet("QFrame#secCard { background:%s; border:1px solid %s; }"
                               % (t["card"], t["line"]))
        v = QVBoxLayout(card)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(8)
        head = QLabel(title)
        head.setFont(theme.font_display(self.main.settings, 13, True))
        v.addWidget(head)
        d = QLabel(desc)
        d.setFont(theme.font(self.main.settings, 9))
        d.setStyleSheet("color:%s;" % t["sub"])
        d.setWordWrap(True)
        v.addWidget(d)
        root.addWidget(card)
        btn = self._anchors[key]
        btn.setText("  %s   %s" % (index, title))
        self._sections[key] = (btn, card)
        self._styled_sections.append((card, d, head))
        return card

    def _set_anchor(self, key):
        if key == self._anchor_active:
            return
        self._anchor_active = key
        for k, (btn, _sec) in self._sections.items():
            active = (k == key)
            if btn.property("navActive") != active:
                btn.setProperty("navActive", active)
                style = btn.style()
                style.unpolish(btn)
                style.polish(btn)

    def _scroll_to(self, key):
        _btn, card = self._sections[key]
        value = card.pos().y() - 4
        self._scroll.verticalScrollBar().setValue(max(0, value))
        self._set_anchor(key)

    def _on_scrolled(self, value):
        current = None
        for key, (_btn, card) in self._sections.items():
            if card.pos().y() <= value + 60:
                current = key
        self._set_anchor(current or "appearance")

    # ---- 小工具 ----
    def _log_line(self, text, level="info"):
        """往主页日志面板补一行(尽力而为)。"""
        try:
            self.main.append_log(text, level)
        except Exception:
            print(text)

    # ---- 行为 ----
    def refresh(self):
        """重读设置并同步所有控件。"""
        s = self.main.settings
        t = _theme_of(s)
        self._loading = True

        # 分区卡内联配色随主题重刷(切主题后不再残留旧色)
        for card, d, head in self._styled_sections:
            if not (GlassCard is not None and isinstance(card, GlassCard)):
                card.setStyleSheet("QFrame#secCard { background:%s; border:1px solid %s; }"
                                   % (t["card"], t["line"]))
            d.setStyleSheet("color:%s;" % t["sub"])
            head.setFont(theme.font_display(s, 13, True))

        # 外观双模式卡(重建,刷新「使用中」徽标与配色)
        while self._mode_grid.count():
            item = self._mode_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._mode_cards = []
        cur = theme.resolve(s)
        for i, (name, th) in enumerate(theme.THEMES.items()):
            card = _ModeCard(name, th, selected=(name == cur), settings=s)
            card.clicked.connect(self._apply_theme)
            self._mode_grid.addWidget(card, i // 2, i % 2)

        # 字体
        family = s.get("font_family", "微软雅黑")
        if family not in FONT_FAMILIES:
            family = "微软雅黑"
        self._font_combo.blockSignals(True)
        self._font_combo.setCurrentText(family)
        self._font_combo.blockSignals(False)
        self._size_seg.blockSignals(True)
        self._size_seg.set_value(s.get("font_size", "中"))
        self._size_seg.blockSignals(False)
        self._font_preview.setFont(theme.font(s, 11))
        self._font_preview.setStyleSheet("color:%s;" % t["sub"])

        # 关闭主窗口时的行为
        self._close_combo.blockSignals(True)
        self._close_combo.setCurrentIndex(
            0 if bool(s.get("close_to_tray", True)) else 1)
        self._close_combo.blockSignals(False)

        # 助手根目录
        root_dir = preset_resolver.get_assistants_root(s)
        self._root_edit.setText(root_dir)
        self._btn_clear_root.setVisible(bool(root_dir))

        # 日志保留
        retention = s.get("log_retention", "month")
        self._retention_seg.blockSignals(True)
        self._retention_seg.set_value(retention)
        self._retention_seg.blockSignals(False)

        # 运行时分辨率
        idx = self._res_combo.findData(s.get("run_resolution", "off") or "off")
        self._res_combo.blockSignals(True)
        self._res_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._res_combo.blockSignals(False)

        # 定时任务
        self._sched_switch.blockSignals(True)
        self._sched_keep_awake.blockSignals(True)
        self._sched_switch.setChecked(bool(s.get("schedule_enabled", False)))
        self._sched_keep_awake.setChecked(bool(
            s.get("schedule_keep_awake", schedule_core.DEFAULT_KEEP_AWAKE)))
        tt = QTime.fromString(str(s.get("schedule_time", schedule_core.DEFAULT_TIME)),
                              "HH:mm")
        if not tt.isValid():
            tt = QTime.fromString(schedule_core.DEFAULT_TIME, "HH:mm")
        self._sched_time.setTime(tt)
        self._sched_count.setValue(schedule_core.countdown_bounds(
            s.get("schedule_countdown_sec", schedule_core.DEFAULT_COUNTDOWN_SEC)))
        self._sched_keep_awake.blockSignals(False)
        self._sched_switch.blockSignals(False)

        # 单轮运行时长上限(设置值优先,否则按日志统计;提示栏给出现有统计)
        cap = run_stats.resolve_queue_timeout_min(s, glue.LOG_DIR)
        self._cap_spin.blockSignals(True)
        self._cap_spin.setValue(cap)
        self._cap_spin.blockSignals(False)
        self._cap_hint.setText(run_stats.describe_estimate(
            run_stats.estimate_stats(glue.LOG_DIR)))
        self._cap_hint.setStyleSheet("color:%s;" % t["sub"])
        # 每任务时长行按当前任务列表重建(动态:配几个任务就几行)
        self._rebuild_task_cap_rows()

        # 通用:单实例
        self._single_instance_switch.blockSignals(True)
        self._single_instance_switch.setChecked(
            bool(s.get("single_instance", True)))
        self._single_instance_switch.blockSignals(False)
        self._general_hint.setStyleSheet("color:%s;" % t["sub"])

        # 邮件通知
        provider = str(s.get("notify_provider", "qq") or "qq")
        p_idx = self._notify_provider.findData(provider)
        self._notify_provider.blockSignals(True)
        self._notify_provider.setCurrentIndex(p_idx if p_idx >= 0 else 0)
        self._notify_provider.blockSignals(False)
        self._notify_user.setText(str(s.get("notify_username", "") or ""))
        self._notify_code.setText(str(s.get("notify_auth_code", "") or ""))
        self._notify_receiver.setText(str(s.get("notify_receiver", "") or ""))
        host = str(s.get("notify_smtp_host", "") or "")
        if not host and provider in notify_core.PROVIDERS:
            host = notify_core.PROVIDERS[provider][0]
        self._notify_host.setText(host)
        try:
            port = int(s.get("notify_smtp_port", 0) or 0)
        except (TypeError, ValueError):
            port = 0
        if not port and provider in notify_core.PROVIDERS:
            port = notify_core.PROVIDERS[provider][1]
        self._notify_port.blockSignals(True)
        self._notify_port.setValue(port or 465)
        self._notify_port.blockSignals(False)
        self._notify_switch.blockSignals(True)
        self._notify_switch.setChecked(bool(s.get("notify_enabled", False)))
        self._notify_switch.blockSignals(False)
        self._update_notify_custom_row()

        self._update_next_badge()
        self._set_anchor("appearance")
        self._scroll.verticalScrollBar().setValue(0)

        self._loading = False

    def _update_next_badge(self):
        """「下次运行」提示:跟主窗口的调度状态同步。"""
        t = _theme_of(self.main.settings)
        sched_next = getattr(self.main, "_sched_next", None)
        if self.main.settings.get("schedule_enabled", False) and sched_next is not None:
            self._next_lbl.setText("● 下次运行 %s" % sched_next.strftime("%m-%d %H:%M"))
            self._next_lbl.setStyleSheet("color:%s;background:%s;border-radius:9px;"
                                         "padding:3px 10px;" % (t["ok"], t["ok_soft"]))
        else:
            self._next_lbl.setText("○ 未启用")
            self._next_lbl.setStyleSheet("color:%s;background:%s;border-radius:9px;"
                                         "padding:3px 10px;" % (t["sub"], t["dim_bg"]))

    def _apply_theme(self, name):
        if name not in theme.THEMES or self._loading:
            return
        self.main.settings["theme"] = name
        self.main.save_settings_soon()
        self.main.apply_theme_and_rebuild()
        self.refresh()

    def _on_close_changed(self, index):
        """关闭主窗口时的行为变化:写回设置(下一次点 X 生效)。"""
        if self._loading:
            return
        self.main.settings["close_to_tray"] = bool(self._close_combo.currentData())
        self.main.save_settings_soon()

    def _on_font_family(self, family):
        if self._loading:
            return
        self.main.settings["font_family"] = family
        self.main.save_settings_soon()
        self.main.apply_theme_and_rebuild()
        self.refresh()

    def _on_size_changed(self, key):
        if self._loading:
            return
        self.main.settings["font_size"] = key
        self.main.save_settings_soon()
        self.main.apply_theme_and_rebuild()
        self.refresh()

    def _pick_root(self):
        d = QFileDialog.getExistingDirectory(self, "选择助手安装根目录")
        if not d:
            return
        self.main.settings["assistants_root"] = os.path.normpath(d)
        self.main.save_settings_soon()
        self.refresh()

    def _clear_root(self):
        self.main.settings["assistants_root"] = ""
        self.main.save_settings_soon()
        self.refresh()

    def _clear_path_cache(self):
        self.main.settings["path_cache"] = {}
        self.main.save_settings_soon()

    def _on_retention_changed(self, value):
        if self._loading:
            return
        self.main.settings["log_retention"] = value
        self.main.save_settings_soon()
        removed = log_saver.cleanup_old_logs(
            glue.LOG_DIR, log_saver.retention_days(value))
        if removed:
            self._log_line("已按新保留策略清理 %d 个过期日志文件。" % removed, level="info")

    def _on_res_changed(self, index):
        """运行时分辨率下拉变化:写回 settings(RunController 在开跑时应用)。"""
        if self._loading:
            return
        self.main.settings["run_resolution"] = self._res_combo.itemData(index) or "off"
        self.main.save_settings_soon()

    def _on_sched_changed(self, *_):
        """定时任务任一控件变化:写回设置并让主窗口重算下次触发时刻。"""
        if self._loading:
            return
        s = self.main.settings
        s["schedule_enabled"] = self._sched_switch.isChecked()
        s["schedule_keep_awake"] = self._sched_keep_awake.isChecked()
        s["schedule_time"] = self._sched_time.time().toString("HH:mm")
        s["schedule_countdown_sec"] = self._sched_count.value()
        self.main.save_settings_soon()
        self.main.schedule_resync()
        self._update_next_badge()

    def _on_single_instance_changed(self, checked):
        """单实例开关:写回设置(下次启动助手后生效)。"""
        if self._loading:
            return
        self.main.settings["single_instance"] = bool(checked)
        self.main.save_settings_soon()

    # ---- 单轮运行时长上限 ----
    def _on_cap_changed(self, value):
        """时长上限变化:写回设置(0 = 不限制)。"""
        if self._loading:
            return
        self.main.settings[run_stats.QUEUE_TIMEOUT_KEY] = int(value)
        self.main.save_settings_soon()
        self._apply_task_cap_limits()   # 单任务上限不能超过新的总时长

    def _on_cap_reset(self):
        """重置为日志统计的正常完整运行平均耗时(无数据回退默认)。"""
        value = run_stats.suggest_timeout_min(glue.LOG_DIR)
        if value is None:
            value = run_stats.FALLBACK_TIMEOUT_MIN
        # setValue 触发 valueChanged → _on_cap_changed 写回设置
        self._cap_spin.setValue(run_stats.normalize_timeout_min(value))

    # ---- 每个任务的时长上限(展开区,动态按当前任务数生成) ----
    def _task_cap_limit(self):
        """单任务时长行的取值上限:不超过单轮总时长;总时长 0(不限制)时
        用全局上限,保证永远填不出比整轮还大的单任务上限。"""
        cap = int(self._cap_spin.value())
        return cap if cap > 0 else run_stats.MAX_TIMEOUT_MIN

    def _rebuild_task_cap_rows(self):
        """按当前已配置的任务重建单任务时长行(任务增删/改名后自动跟进)。

        只列任务、不管启用开关:关着的任务也可能要预留时长。值直接读写
        各插件 json 的 max_run_min,与运行时(runner_core._task_budget 的
        manual 分支)同一存储。
        """
        for _p, spin in getattr(self, "_task_cap_rows", []):
            try:
                spin.valueChanged.disconnect()
            except TypeError:
                pass
        while self._task_cap_rows_v.count():
            item = self._task_cap_rows_v.takeAt(0)
            w = item.widget()
            if w is not None:
                # 行是容器 QWidget(见下):整个删掉,旧控件不再残留绘制
                w.hide()
                w.deleteLater()
        self._task_cap_rows = []
        limit = self._task_cap_limit()
        # 列宽按当前字体度量自适应(用户可把界面字体调大到 12pt+,定宽
        # 320/110 会在大字体下把最长任务名和「xx 分钟」后缀裁掉):
        # 任务名列取最宽任务名的实际宽度(封顶防溢出),超宽行用省略号+
        # 悬停提示;调节框宽度按「888 分钟」这类最宽内容计算
        name_font = theme.font(self.main.settings, 10)
        nfm = QFontMetrics(name_font)
        names = [p.get("name", p.get("id", "未知")) for p in self.main.plugins]
        name_col = min(max((nfm.horizontalAdvance(n) for n in names), default=0) + 12,
                       480)
        spin_font = theme.font(self.main.settings, 10)
        sfm = QFontMetrics(spin_font)
        spin_w = max(sfm.horizontalAdvance("自动"),
                     sfm.horizontalAdvance("888 分钟")) + 48   # 箭头按钮+边距
        for p in self.main.plugins:
            # 行用容器 QWidget 而不是裸 QHBoxLayout:布局项 takeAt 后
            # item.widget() 是 None,旧行控件不会被删、滞留原位反复叠影
            # (2026-10-18 实测重影 bug);容器能随 deleteLater 整体销毁
            host = QWidget()
            row = QHBoxLayout(host)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            full_name = p.get("name", p.get("id", "未知"))
            name = QLabel(nfm.elidedText(full_name, Qt.TextElideMode.ElideRight,
                                         name_col - 4)
                          if nfm.horizontalAdvance(full_name) > name_col else full_name)
            name.setFont(name_font)
            name.setFixedWidth(name_col)
            if name.text() != full_name:
                name.setToolTip(full_name)   # 省略号行悬停看全名
            spin = QSpinBox()
            spin.setRange(0, limit)
            spin.setSuffix(" 分钟")
            spin.setSpecialValueText("自动")
            spin.setMinimumWidth(spin_w)
            spin.setFont(spin_font)
            try:
                cur = int(float(p.get("max_run_min", 0) or 0))
            except (TypeError, ValueError):
                cur = 0
            spin.blockSignals(True)
            spin.setValue(max(0, min(limit, cur)))
            spin.blockSignals(False)
            spin.valueChanged.connect(lambda _v, pp=p: self._on_task_cap_changed(pp))
            row.addWidget(name)
            row.addWidget(spin)
            row.addStretch(1)
            self._task_cap_rows_v.addWidget(host)
            self._task_cap_rows.append((p, spin))

    def _apply_task_cap_limits(self):
        """单轮总时长变化后,各任务行的上限跟着变(QSpinBox 自动夹住当前值)。"""
        limit = self._task_cap_limit()
        for _p, spin in getattr(self, "_task_cap_rows", []):
            spin.setMaximum(limit)

    def _on_task_cap_toggle(self, checked):
        self._task_cap_check.setText("▾ 收起每个任务的时长上限" if checked
                                     else "▸ 展开设置每个任务的时长上限")
        self._task_cap_frame.setVisible(checked)
        if checked:
            self._rebuild_task_cap_rows()   # 展开时按最新任务列表重建

    def _on_task_cap_changed(self, plugin):
        """某个任务的时长被修改:写回该插件 json(0=自动,清除手动值)。"""
        if self._loading:
            return
        row = next(((p, s) for p, s in self._task_cap_rows if p is plugin), None)
        if row is None:
            return
        _p, spin = row
        value = int(spin.value())
        if value > 0:
            plugin["max_run_min"] = value
        else:
            plugin.pop("max_run_min", None)   # 0=自动:清除手动值,改用统计预算
        try:
            glue.save_plugin(plugin)
        except Exception:
            pass

    # ---- 邮件通知 ----
    def _notify_writeback(self):
        """把邮件通知控件当前值写回设置(调用方保证非 _loading)。"""
        s = self.main.settings
        s["notify_enabled"] = self._notify_switch.isChecked()
        s["notify_provider"] = self._notify_provider.currentData() or "qq"
        s["notify_smtp_host"] = self._notify_host.text().strip()
        s["notify_smtp_port"] = self._notify_port.value()
        s["notify_username"] = self._notify_user.text().strip()
        s["notify_auth_code"] = self._notify_code.text().strip()
        s["notify_receiver"] = self._notify_receiver.text().strip()
        self.main.save_settings_soon()

    def _on_notify_changed(self, *_):
        if self._loading:
            return
        self._notify_writeback()

    def _on_notify_provider_changed(self, *_):
        """邮箱类型切换:预设商自动填服务器/端口;自定义则展开手填控件。"""
        if self._loading:
            return
        provider = self._notify_provider.currentData() or "qq"
        if provider in notify_core.PROVIDERS:
            host, port = notify_core.PROVIDERS[provider]
            self._notify_host.setText(host)
            self._notify_port.setValue(port)
        self._update_notify_custom_row()
        self._notify_writeback()

    def _update_notify_custom_row(self):
        custom = (self._notify_provider.currentData() == "custom")
        for w in (self._notify_host_lbl, self._notify_host,
                  self._notify_port_lbl, self._notify_port):
            w.setVisible(custom)

    def _send_test_email(self):
        """先落盘当前输入,再用它发一封验证邮件(异步,结果走信号桥)。"""
        if not self._loading:
            self._notify_writeback()
        cfg = notify_core.notify_config(self.main.settings)
        if not cfg["username"] or not cfg["auth_code"]:
            self._log_line("[警告] 请先填写登录邮箱和授权码（设置 → 邮件通知）。",
                           level="warn")
            return
        self._log_line("正在发送测试邮件到 %s …" % cfg["receiver"])
        notify_core.send_test_email(cfg, log=self._emit_notify_log)

    def _emit_notify_log(self, msg, level=None):
        """发送线程回调:经信号转回主线程再写日志面板。"""
        self.notify_logged.emit(str(msg), str(level or "info"))

    def _open_log_dir(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(glue.LOG_DIR))
