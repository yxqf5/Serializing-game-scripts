# -*- coding: utf-8 -*-
"""帮助页:QTextBrowser 富文本排版(章节标题/彩色强调/可点链接),主题切换时 refresh() 重刷。"""
from PySide6.QtWidgets import QLabel, QTextBrowser, QVBoxLayout, QWidget

import preset_catalog as pc
from ui_qt import theme


def _esc(text):
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _help_html(t):
    """从向导共用的预设生成帮助，保持程序名和链接一致。"""
    fg, sub, ok, warn = t["fg"], t["sub"], t["ok"], t["warn"]
    accent, link, line = t["accent"], t["log_blue"], t["line"]

    def h(title):
        return ('<h3 style="color:%s; margin-top:20px; margin-bottom:4px;">'
                '<span style="color:%s; font-size:11pt; font-weight:600;">%s</span></h3>'
                % (accent, accent, title))

    def p(text):
        return '<p style="color:%s; margin:3px 0;">%s</p>' % (fg, text)

    def li(text):
        return ('<p style="color:%s; margin:2px 0 2px 14px;">• %s</p>' % (fg, text))

    def dim(text):
        return '<p style="color:%s; margin:3px 0;">%s</p>' % (sub, text)

    def mono(text):
        return '<span style="font-family:Consolas, monospace;">%s</span>' % _esc(text)

    def a(url, label=None):
        return '<a href="%s" style="color:%s;">%s</a>' % (url, link, label or _esc(url))

    out = []
    out.append(h("第一次使用"))
    out.append(p("把已经装好的游戏助手加入队列，按顺序执行日常。游戏、账号登录和日常内容由你在各自的助手里配置。"))
    out.append(li("准备好脚本。展开「部署向导」里的游戏卡片，从项目发布页下载安装，先独立运行一次。"))
    out.append(li("选择文件。以原神为例，选 " + mono("BetterGI.exe") + "。多款助手放在一起时，点「扫描文件夹」选择上级目录。"))
    out.append(li("核对路径。多个版本需手动选定。只勾选想用的助手，点「确认导入」。导入本身不会修改外部脚本。"))
    out.append(li("检查配置。展开卡片查看待办。关闭对应脚本后可用「一键配置」调整启动或退出设置，再点「重新检查」。"))
    out.append(li("单独试跑。在主页只打开一款，点「开始今日挂机」，检查日志中的领奖和退出情况。通过后再安排每日定时。"))
    out.append(dim("仅使用你信任的程序。第三方脚本可能违反游戏用户协议，存在账号风险。完整说明见 DISCLAIMER.md。"))
    out.append(h("找不到文件或脚本搬家了？"))
    out.append(p("「自动查找」会检查常见路径和本机磁盘。没有找到时，用「选择文件」直接指定下方对应的程序。"))
    out.append(p("旧路径失效时点「修复路径」。原路径仍可用时，展开卡片点「更换路径」。自定义日志路径会保留，请核对是否需要调整。"))
    out.append(p("列表外的游戏可用「自定义脚本」。要为同一款助手添加第二套任务，请用主页的「添加游戏」。"))

    out.append(h("运行日志"))
    out.append(li("拖动游戏队列与日志之间的分隔条，可自由调整日志高度。"))
    out.append(li("点「专注」让日志铺满右侧内容区；再次点击返回。"))
    out.append(li("每次运行结束自动保存到 %s（一天多次运行用分割线隔开），"
                  "设置页可调整保留时长：最近一周 / 最近一个月 / 不清理。" % mono("logs\\YYYY-MM-DD.md")))
    out.append(li("「历史」可在软件内按天回顾过去的运行日志。"))
    out.append(li("向上滚动会暂停自动跟随，点「跟随最新」即可恢复。"))
    out.append(li("支持复制、清空和导出；界面最多保留最近 2000 行。"))

    out.append(h("定时任务（每天到点自动开始）"))
    out.append(li("开机自启动可让助手在登录 Windows 后驻留托盘。每日运行需另行开启，已错过的任务请手动补跑。"))
    out.append(p("设置页 →「定时任务」：开启后设定每天几点开始、倒计时多少秒。"))
    out.append(p("定时默认运行全部游戏。也可在该分区自选游戏并点击「应用」。"
                 "主页勾选用于手动运行。"))
    out.append(p("到点时会弹出确认框并开始倒计时："))
    out.append(li("点「立即运行」或等倒计时归零 → 按定时游戏清单执行；"))
    out.append(li("点「跳过本次」（或按 Esc）→ 本次不运行，明天同一时刻再询问。"))
    out.append(p("运行前检查发现的警告（如非管理员）会记入日志并自动通过，不会卡住挂机；"
                 "到点时若已有任务在运行，或定时清单为空，则本次自动跳过。"))
    out.append(p("睡眠与锁屏（重要）："))
    out.append(li("电脑睡眠（待机）时脚本无法运行。默认「阻止自动睡眠」开启——"
                  "等待定时期间电脑不会自动睡；关闭它则改用「睡眠 + 唤醒计时器」："
                  "到点由系统自动唤醒，但需电源计划「允许使用唤醒计时器」"
                  "（台式机默认允许，笔记本用电池时常被禁用）。"))
    out.append(li("锁屏状态下脚本截不到画面、也模拟不了鼠标，Windows 也没有"
                  "正规接口自动解锁——到点检测到锁屏会跳过本次并写日志。"
                  "定时挂机请保持不锁屏：显示器可以关，但别按 Win+L、"
                  "也别把「屏幕保护程序」设成「恢复时显示登录屏幕」。"))
    out.append(li("任务运行期间助手会保持电脑和显示器常亮（脚本要截屏）；"
                  "结束后若长时间无人操作（约 5 分钟），会自动关闭显示器——"
                  "即使模拟器等残留进程顶住了系统的空闲关屏也会关，动一下鼠标即亮。"))
    out.append(dim("注意：需要助手保持开启（可以最小化），关掉助手就不会定时运行了。"))

    out.append(h("托盘与后台运行（防误关）"))
    out.append(p("点主窗口右上角的 X，默认只是「最小化到托盘」——助手继续运行，"
                 "定时任务照常生效。"))
    out.append(li("任务栏右下角（可能收在 ^ 折叠区里）有助手图标，双击显示主窗口。"))
    out.append(li("右键托盘图标：显示主窗口 / 开始运行 / 停止运行 / 退出；"
                  "菜单里还会显示下次定时的时间。"))
    out.append(li("到点弹倒计时确认框时，如果窗口正藏在托盘里，会自动带回前台。"))
    out.append(li("想让 X 直接退出程序：设置 → 外观 →「关闭主窗口时」选「退出程序」。"))

    out.append(h("每款游戏该选哪个程序？"))
    try:
        games = pc.list_games()
    except (OSError, ValueError):
        games = []
        out.append(dim("未能读取预设，请检查安装包中的 presets/catalog.json。"))
    for game in games:
        for script in game.get("scripts", []):
            title = _esc(game["name"] + " · " + script["name"])
            out.append(p("<b>%s</b>　%s" % (title, mono(script["launcher_filename"]))))
            out.append(li(_esc(script.get("summary", ""))))
            out.append(li(_esc(script.get("first_step", ""))))
            links = [a(game[k], label) for k, label in
                     (("download_url", "项目下载页"), ("doc_url", "使用文档")) if game.get(k)]
            out.append(dim("　·　".join(links)))

    out.append(h("暂未接入串行 · 有知名脚本但无法稳定「跑完退出」"))
    out.append(li("碧蓝航线 Alas — 7×24 调度 + Python 环境，无简单 one-shot CLI　"
                  + a("https://github.com/LmeSzinc/AzurLaneAutoScript")))
    out.append(li("阴阳师 OAS — GUI/Server 调度，无标准跑完退出命令　"
                  + a("https://github.com/runhey/OnmyojiAutoScript")))
    out.append(li("尘白禁区 SAA — 支持 --auto 但助手进程不会自动退出　"
                  + a("https://github.com/LaoZhuJackson/SnowbreakAutoAssistant")))
    out.append(dim("若上述项目日后提供「任务完成自动退出」CLI，可在 catalog 中扩展。"))

    out.append(h("脚本侧待办（卡片黄色提示）"))
    out.append(p("未完成可能影响脚本运行或无法自动切换下一个。开始运行后，日志会以黄色输出"
                 "具体待办项与修改方法（编辑页按说明设置 → 勾选待办）。"))

    out.append(h("运行前自检"))
    out.append(p("开始运行前会检查：是否勾选游戏、管理员权限、路径是否存在、进程是否已在运行。"))
    out.append(p("警告不会阻止保存，但建议按提示处理后再跑。"))

    out.append(h("设置（左下角）"))
    out.append(p("可切换明暗外观、修改字体与字号；点击设置页底部「应用」后生效。"))

    out.append(h("小提示"))
    out.append(li("建议以管理员身份运行（首次会 UAC 提示），部分脚本需要管理员权限。"))
    out.append(li("助手默认禁止多开：重复启动只会唤醒已在运行的窗口；"
                  "需要多开可在 设置 → 通用 关闭「仅允许同时运行一个助手」。"))
    out.append(li("运行中可随时点「■ 结束」；切换页面不会中断运行。"))
    out.append(li("编辑页可展开「高级选项」手动改进程名与启动参数。"))
    out.append(li("长路径会自动省略，鼠标停在路径或游戏名上可查看完整内容。"))
    out.append(li("粘贴填充见「粘贴填充」弹窗内样例。"))

    body = "\n".join(out)
    return ('<div style="color:%s;">%s</div>' % (fg, body))


class HelpPage(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        s = main.settings

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 20)
        root.setSpacing(8)

        self._title = QLabel("使用帮助")
        self._title.setFont(theme.font_display(s, 21, True))
        from PySide6.QtWidgets import QHBoxLayout, QPushButton
        head = QHBoxLayout()
        head.addWidget(self._title, 1)
        start = QPushButton("打开部署向导")
        start.clicked.connect(lambda: main.go("first_run"))
        head.addWidget(start)
        root.addLayout(head)

        # 只读富文本框:章节排版 + 可点链接,随主题在 refresh() 重刷
        self._box = QTextBrowser()
        self._box.setReadOnly(True)
        self._box.setOpenExternalLinks(True)
        self._box.document().setDocumentMargin(18)
        root.addWidget(self._box, 1)
        self.refresh()

    def refresh(self):
        """主题/字号变化后重刷排版与配色(go('help') 时由主窗口调用)。"""
        s = self.main.settings
        t = theme.current(s)
        self._title.setFont(theme.font_display(s, 21, True))
        self._box.setFont(theme.font(s, 11))
        self._box.setStyleSheet(
            "QTextBrowser { background: %s; color: %s; border: 1px solid %s; }"
            % (t["card"], t["fg"], t["line"]))
        self._box.document().setDefaultStyleSheet(
            "a { color: %s; }" % t["log_blue"])
        self._box.setHtml(_help_html(t))
