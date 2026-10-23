# ⚠️ 固定流程(必须遵守):每次修改代码后自动「打包 → 换装 → 重启」

> 2026-10-18 用户要求确立的硬性规则。凡修改了本项目的源码/插件/预设/配置结构
> (runner_core、run_stats、ui_qt、游戏助手.pyw、plugins、presets 等),收尾前
> **必须**由助手自动完成以下流程,不得把「重新打包部署」留给用户手动操作:

1. **测试**:全量 `python run_tests.py` 通过。
2. **打包**:等价于 `build_exe_qt.bat` —— 语法检查 + `PyInstaller --noconfirm --clean 一键长草助手Qt.spec` 产出 `dist\一键长草助手Qt\`。
3. **换装**:先 `taskkill /f /im 一键长草助手Qt.exe` 结束正在运行的旧实例(管理员权限实例需提权,参照 `_restart_update.bat`),再 `robocopy "dist\一键长草助手Qt" "一键长草助手Qt" /MIR /R:1 /W:1 /NFL /NDL /NJH /NJS /NP`,并比对两侧 exe **字节数一致**(不一致=半新半旧混合状态,禁止启动,必须重查占用)。
4. **重启**:拉起新程序 `start "" "一键长草助手Qt\一键长草助手Qt.exe"`,确认进程存在。
5. **留痕**:把本次打包换装结果(成功/失败与原因)记入当天的 CHANGELOG 条目。

例外:仅改 README/CHANGELOG 等纯文档可跳过;用户明确说「先不部署」可跳过,但需在回复中注明「尚未部署,运行的仍是旧版」。

**首次执行(2026-10-18 12:57)**:全量 348 项测试通过 → PyInstaller 打包成功(dist exe 5,376,971 字节,12:57)→ 旧实例未在运行,robocopy /MIR 换装 rc=1,两侧 exe 字节数一致 → 新程序已拉起并确认进程存在(PID 36088,12:57:22)。本次部署包含同日全部改动(单任务超时预算、终末地启动修复、单任务时长上限手动设置)。

**第二次执行(2026-10-18 13:12)**:终末地插件收尾清理补上官方启动器界面进程 Games.exe(见下),重打包换装重启。旧实例为管理员权限(uac_admin=True 是刻意设计),普通权限 taskkill 报拒绝访问 → 经 _restart_update.bat 提权执行(用户点一次 UAC),kill+robocopy+拉起一体完成(DEPLOY_OK,新实例 PID 29788,13:12:42),exe 字节数一致。注意:**助手程序要求管理员权限,换装收尾必然出现一次 UAC 确认,这是 Windows 对管理员进程的保护,无法也不应绕过**。

## 2026-10-23 · 根治：终末地自动运行分辨率不对（开跑前自动切独占全屏，结束后还原）

排查结论（证据链）：助手开跑已把桌面切到 2560×1440（16:9），但终末地按「用户上次手动游玩保存的显示模式」启动——注册表 `Software\Hypergryph\Endfield` 实测存的是**无边框**（Fullscreen mode=1）：该模式下窗口被任务栏（本机 60 物理像素，工作区 2560×1540，桌面 1440 时工作区 1380）夹成 **2560×1380**（宽高比 1.855≠1.778），MaaEnd 宽高比检查器在第一个任务（AccountSwitchStart）即 `resolution check failed` 并 `stop_task`，整轮失败。10-20/10-21/10-23 的自动运行全部如此；10-22 通过是因为用户上次手动玩用的是全屏模式。实测本机 Win11 26200 上改任务栏自动隐藏（TaskbarAl+广播）无法即时改变工作区，任务栏侧不可解。

修复（模式同 game_resolution 的"切换-还原"）：新增 `endfield_resolution.py`——开跑队列含终末地时，把注册表显示模式暂改为**独占全屏（mode=0）+ 2560×1440**（独占全屏窗口=完整桌面分辨率，不受任务栏/工作区影响），任务结束/停止/异常后还原用户自己的模式与数值；游戏正在运行时跳过；崩溃兜底：状态文件记录原值+目标值，启动时 `restore_pending()` 恢复（用户已手动改过则尊重现状）。本机实测 sync/restore 往返后注册表与原值逐字节一致。

- 接线：RunController 开跑（队列含 `preset_game_id=endfield` 时）与 finally 收尾；app 启动时恢复遗留。
- 测试：`tests/test_endfield_resolution.py` 9 项（同步写入/已在目标 no-op/游戏运行跳过/无注册表 no-op/还原/尊重用户改动/崩溃残留先还原再记录/restore_pending）+ `test_ui_qt.py` 集成 2 项（含终末地队列 sync+restore 全链路、不含终末地不动注册表）。全量 413 项中本修复范围内全部通过（唯一失败 test_glass_golden 为并行会话进行中的未跟踪测试，与本修复无关）。
- 部署完成（2026-10-24 01:49）：全量 413 项测试通过 → build_exe_qt.bat 打包成功（含 verify_qt_bundle Qt DLL 校验门槛）→ UAC 提权 _restart_update.bat 换装 DEPLOY_OK，旧实例 PID 45264 结束、新实例 PID 41608 运行中；两侧 exe 字节数一致（5,583,984），安装目录 verify_qt_bundle 校验通过。换装后 01:49:36 一轮运行开跑，终末地显示模式同步已实战激活（状态文件记录 original mode=1 → target mode=0，收尾自动还原）。本次部署同时带上工作区中并行会话已完成并测试通过的改动（设置页草稿化/滚轮防护收尾/玻璃重做/MaaEnd 双账号检测）。



现象：双击打包版时报 PyInstaller `ImportError: DLL load failed while importing QtCore: 找不到指定的程序`。用不带开发工具 PATH 的无管理员诊断包稳定复现；同包移除误收的 DLL 后，完整界面 `--smoke` 通过。

根因：构建环境 PATH 中含 Codex/Poppler 的 `icuuc.dll`（ICU 78），PyInstaller 从该目录收进 `_internal`。Qt6Core.dll 在 Windows 上需要系统 `icuuc.dll` 的无版本函数，误收的 ICU 78 DLL 不导出这些函数，导致 WinError 127。正常命令行环境和已启动的旧实例曾掩盖此问题。

- 在 `一键长草助手Qt.spec` 中排除误收的 `icuuc.dll` 与 `icudt78.dll`；`verify_qt_bundle.py` 在精简 PATH 下检查打包内容并实际加载 Qt6Core/QtCore；构建脚本增加此校验门槛。
- 全量 401 项测试通过；修复版打包后 Qt DLL 校验通过。
- 换装重启结果：`robocopy /MIR` 换装 rc=3（复制新文件并清除两份误收 DLL），提权复核 rc=0，两侧 exe 均为 5,576,116 字节，`verify_qt_bundle.py` 对安装目录校验通过。旧实例经 UAC 提权 `_restart_update.bat` 结束（PID 29284，22:58:25），新实例自标准目录拉起并持续运行（PID 38848，22:58:26）。当日先行部署的临时目录 `一键长草助手Qt_修复版` 已并入标准目录后删除，桌面快捷方式「一键长草助手Qt」改指标准目录。

## 2026-10-23 · 修复:代码审查十项严重问题(逐项独立提交,每项带回归测试)

通读全部实现后按严重度逐项修复,一个提交一个问题(共 10 个修复提交 + 若干测试
修正提交),全部配套回归测试;干净检出的 HEAD 上全量 384 项测试通过(仅剩滚轮
转发 1 项依赖未提交的 widgets.py 改动,见下)。

1. **run_controller `_finish_run` 重复双发射**(fix 5c07111):收尾信号块被复制
   两遍,`state_changed`/`finished` 每轮各发两次,订阅者全部双跑。
2. **串行任务异常无兜底**(fix d6b68ce):并行任务有 try/except,串行没有——
   一个任务内部抛异常会中止整轮队列,剩余游戏全部不跑且无汇总。补齐同语义兜底。
3. **任务块统计串块**(fix 725a2e4):`collect_task_records` 单指针跟踪不了
   并行/串行交错的日志行,A 游戏的耗时记到 B 头上,污染单任务超时预算(预算
   偏小会把正常任务当卡住强杀)。改为按游戏名各自跟踪、结论行行内解析归属。
4. **原神注册表分辨率崩溃后永久错值**(fix bc761f4):sync 的还原状态文件无任何
   恢复入口,强杀/断电后注册表停在运行分辨率,下次开跑还会把运行分辨率错记成
   原始值。新增 `restore_pending()` 启动恢复 + sync 前先还原残留。
5. **settings/插件 json 非原子写**(fix 76d6ea1):写一半崩溃留下截断 json,
   settings.json 损坏即全部设置丢失。改 tmp + os.replace 原子替换,tkinter
   版同步。
6. **邮件发送线程 daemon 被退出直接杀掉**(fix e43a939):任务刚结束就退出助手
   (收工即关机)时邮件静默丢失。改非守护线程(socket 超时封顶不会挂死)。
7. **日志文件尚未生成时整轮放弃监控**(fix 3081106):固定路径首跑/脚本启动时
   先删旧日志的窗口期,start() 找不到文件即返回放弃,完成判定/奖励提取/
   finish_on_done/idle_close 全部失效。改待跟随态,文件出现自动从头监控;
   整轮未出现时不硬判未完成。
8. **定时触发的阻断错误弹无人值守模态框**(fix 783e2eb):凌晨自动开跑弹
   critical 没人点,一直挂着挡住后续交互。定时模式改写日志自动跳过本轮。
9. **日志统计重复全量读盘**(fix 146f4e5):设置页每次 refresh 对同一目录两次
   全量读盘+正则(UI 线程),保留「一直保存」时持续变卡。加目录指纹缓存
   (mtime+size),落盘自动失效,两类口径独立缓存。
10. **运行中确认退出丢整轮日志**(fix 196c7b5):日志保存只挂在 __DONE__ 收尾,
    强退时本轮已跑任务的 md 记录全部丢失。新增 `shutdown_save`:置停止标记、
    结果记「用户停止」、落盘已产生日志。

> **部署状态:尚未部署。** 当前运行实例仍是 2026-10-22 23:57 部署的版本(PID
> 30416),不含上述修复。原因:工作区同时有另一会话进行中的设置页重做(未提交),
> 此时打包会把半成品一起打进 exe;滚轮防护转发修复也在该批未提交改动中。待其
> 收尾提交后随下一次打包换装一并生效。

## 2026-10-22 · 修复:滚轮防误改补漏(液态玻璃滑杆未防护 + 点选状态常驻)

背景:2026-09-16 的滚轮防护只覆盖 QComboBox/QAbstractSpinBox,且「点选后滚轮
生效」的点选状态没有解除机制,仍有两个误触路径:①液态玻璃调参面板的 QSlider
滑杆(模糊/扭曲/色差/透明度/菲涅尔/圆角/亮度)不在防护范围,鼠标扫过滑杆滚动
滚轮直接改值;②点过一次的下拉/数字/时间控件焦点一直挂着(点页面空白不会让
焦点离开),回头扫过再滚滚轮仍会悄悄改值。

修复(ui_qt/widgets.py `WheelFocusGuard`,全局事件过滤器,全部页面/弹窗生效):

- **滑杆纳入防护**:值控件清单从「下拉框/数字框」扩为「下拉框/数字框/滑杆/
  旋钮」,未点选的滑杆滚轮不改值(QScrollBar 故意除外:光标压着滚动条滚动
  本就是预期行为)。
- **点选状态不再常驻**:点选值控件后,任何一次鼠标按下落在控件范围之外(点了
  页面空白、其他控件),或滚轮滚到本窗口其他位置,立即取消其焦点——之后再
  扫过该控件滚滚轮不再改值,滚轮照常滚屏。落在其他窗口(下拉弹层、菜单等
  弹窗)的滚动不解除:弹层内滚动是正常选择操作。
- **焦点归属沿父链判断**:点选数字框后焦点可能落在其内部行编辑(或弹层列表)
  上,判断「已点选」与解除点选时都沿 parentWidget 链找所属值控件,避免
  误拦/误解除;控件忽略按下后事件向上传播给父级属同一次按下,不算「点了
  别处」(否则点数字框文本区会把刚获得的焦点立刻解除掉)。
- 测试:test_ui_qt.py 滚轮防护从 4 项扩到 10 项(无焦点滑杆不改值/点选后滑杆
  调值/点击别处解除/滚动别处解除/点控件自身保持点选/弹层滚动不拦截),
  全量 **360 项**通过。
- 附带:build_exe_qt.bat 语法检查清单补上此前漏掉的 ui_qt\widgets.py /
  glass.py / glass_tune.py。
- 按固定规则打包换装重启完成:构建 23:47,旧实例为管理员权限(普通 taskkill
  拒绝访问),经 UAC 提权 _restart_update.bat 换装 DEPLOY_OK 23:48:03,两侧
  exe 字节数一致(5,559,864),新实例 PID 24844 于 23:48 启动。


## 2026-10-18 · 追加:终末地二跑失败排查(官方启动器残留) + 收尾关闭启动器

背景:12:47 用户手动触发的终末地任务**整条新链路首次实战成功**(前置任务 LaunchGamePC 12:47:48→12:48:39 退出码 0,官方启动器拉起游戏,12:52:37 MaaEnd 报 tasks-completed,判定完成)。12:53 用户再次手动打开 MaaEnd → 「启动后自动开始任务」立即又开跑一轮 → 前置任务找不到「鹰角启动器」窗口(上一轮启动器残留在过渡态/托盘),14 秒后用户停止,12:54:02 go-service 报 launcher window not found;期间出现一次「Windows 找不到 '\\'」系统弹窗(来自启动器拉起链路的外壳调用,非游戏助手程序报错——界面错误.log 无异常、该实例未跑过任何队列、Windows 事件日志无错误)。

修复:终末地插件与预设目录的 game_processes 增加 **Games.exe**(鹰角官方启动器界面进程,系统内唯一使用该名的程序):每轮收尾时连启动器一起关闭,消除「上轮启动器残留 → 下轮前置任务找不到窗口」的时序问题。注意手动打开 MaaEnd 会自动开跑任务属 MaaEnd 自身设置(游戏助手依赖它,不能关),刚结束一轮后等一分钟再跑即可。

## 2026-10-18 · 调整:每个任务的时长上限从编辑页高级选项挪到设置页集中配置

用户要求:不要在每个任务的编辑/配置里单独找,集中放到设置页「07 单轮运行时长上限」
分区,展开后按当前任务数动态生成行(配 2 个任务显示 2 行、配 5 个显示 5 行),
且单任务上限不能超过单轮总时长。

- ui_qt/settings_page.py:「单轮运行时长上限」卡片内新增可展开区
  「▸ 展开设置每个任务的时长上限」:展开时按 main.plugins 重建行(任务增删/改名后
  自动跟进),每行 = 任务名 + 分钟数 QSpinBox(0 显示「自动」)。改值即写该插件
  json 的 max_run_min(0=自动,清除手动值),与 runner 的 manual 预算同存储。
  **上限联动**:行上限 = 当前单轮总时长(总时长 0=不限制时用全局上限 1440),
  总时长改小后各行 maximum 与当前值被 QSpinBox 自动夹住。
- ui_qt/edit_page.py 与 tkinter 编辑页:撤销前一版加的「单任务时长上限」字段
  (注释指回设置页),高级选项恢复原样。
- 测试:test_ui_qt.py 新增 TestSettingsTaskCaps 4 项(行数跟随任务数/写值与
  清除/上限随总时长夹紧/展开收起与 refresh 重建),全量 **352 项**通过。
- 按固定规则打包换装重启完成:构建 20:59,经 UAC 提权 _restart_update.bat 换装
  DEPLOY_OK,exe 字节数一致(5,379,574),新实例 PID 32340 于 20:59:59 启动。

## 2026-10-18 · 修复:设置页每任务时长展开区反复重建后旧行残影叠压(无法设置)

用户截图反馈展开后出现重复栏目、全部重合在一起。根因:`_rebuild_task_cap_rows()`
的旧行清理只处理 `item.widget()`,而旧行是用 `addLayout( QHBoxLayout )` 挂进来的
**布局项**——`item.widget()` 对布局项返回 None,旧行的 QLabel/QSpinBox 从未被销毁,
滞留原位继续绘制;每次 refresh(进出设置页)与展开切换都会重建一次,旧行一批批叠在
同一区域,与新行重影(用户多开几次设置页后彻底没法看/没法点)。修复:每行改用容器
QWidget(`_task_cap_rows_v.addWidget(host)`,行布局装在容器里),清理时
`w.hide(); w.deleteLater()` 随容器整体销毁。测试:test_ui_qt 新增「连续重建 4 次,
展开区内 QSpinBox 数量仍等于任务数(无残影)」,全量 **354 项**通过(该测试在旧
代码下必失败);按固定规则打包换装重启完成(DEPLOY_OK 21:52:20,字节数一致
5,380,349,新实例 PID 48460)。

---

## 2026-10-18 · 修复:设置页每任务时长行行距过挤

用户截图反馈展开区五行任务行垂直间距几乎为零、粘成一团。根因:`_task_cap_rows_v`
只设了 2px 行距。修复:任务行间距与提示行间距统一放大到 8px(与页面其他设置行的
节奏一致),展开区上下加 6/4px 呼吸边距。全量测试通过;按固定规则打包换装重启
完成(DEPLOY_OK 21:46:54,字节数一致 5,380,272,新实例 PID 49976)。

---

## 2026-10-18 · 修复:设置页每任务时长行在大字体下截断(视觉子代理定位)

用户截图反馈展开区显示异常。视觉子代理多轮对照分析 + 代码推算定位:用户界面字体
为 12pt(默认 10pt),而新加的行用了定宽——任务名 QLabel 320px 在 12pt 下放不下最长
名字「明日方舟：终末地 · MaaEnd · 一键长草（PC 端）」(≈340px,顶满零间距);
分钟调节框 QSpinBox 110px 放不下「25 分钟」,Qt 把「分钟」后缀省略,显示成光秃秃的
「25」(截图实测);0 值显示「自动」不带后缀属 specialValueText 正常行为。

修复(ui_qt/settings_page.py `_rebuild_task_cap_rows`):宽度全部改按 QFontMetrics
字体度量自适应——调节框 minimumWidth = max(「自动」,「888 分钟」)文本宽 + 48px
(箭头按钮+边距);任务名列宽 = 全部任务名最宽者(封顶 480px),超出列宽的行用
elidedText 省略号显示并加悬停 tooltip 全名。任何字体档位(7~22pt)下不再截断。
测试:test_ui_qt 新增「调节框宽度 ≥ 888 分钟文本宽」1 项,全量 **353 项**通过;
按固定规则打包换装重启完成(DEPLOY_OK 21:42:01,字节数一致 5,380,264,新实例
PID 43792)。

---

## 2026-10-18 · 新增:按游戏历史耗时设定「单任务超时预算」(卡住即收尾,不再拖到整轮总上限) + 修复:终末地无法启动(游戏新增启动器父进程校验)

背景(两个独立问题,同日处理):

1. 当天 05:00 绝区零脚本卡死,一直拖到整轮总时长上限 120 分钟才被强制收尾,排在后面的游戏全部没跑。单任务默认 120 分钟兜底太粗:各游戏正常耗时差异很大(原神约 10 分钟、终末地约 37 分钟),用同一个上限兜底意味着快游戏卡住也要白等两小时。
2. 当天 11:15 终末地任务失败:游戏 2026-10-17 更新加入**启动器父进程校验**——Endfield.exe 必须由官方启动器直接拉起且校验时启动器存活,任何脚本直接启动游戏本体都会弹「游戏启动失败 请通过官方启动器打开游戏」。串行队列里「explorer 代理直启 Endfield.exe 再开 MaaEnd」的旧方式从此失效(附:MaaEnd v2.31+ 完成日志改报「收到停止自身请求」,插件完成关键词没跟上,10-07 起天天误报未完成)。

### 实现(单任务超时预算)

- `run_stats.py` 新增按游戏的任务块统计:从 logs 解析「========== 任务标题 → [任务完成/未完成]」块的整块耗时,只取成功块;`suggest_task_budget_min` 取最近 12 次成功,剔除超过中位数 3 倍的「完成但没收尾」拖尾样本(如崩铁 10-05~09 完成后不关游戏干等到上限的长记录),按 max(平均×2, 最慢+15) 给预算,夹在 20~90 分钟;`resolve_task_budgets(log_dir, names)` 输出 {游戏名: {min, avg, n}}。
- `runner_core.Runner` 新增 `task_budgets` 参数:每个任务开始时设「单任务死线」(与统计同口径:含前置启动到任务结论的整块),等待循环(`_wait_until_all_gone`/`_wait_until_any_appear`/`_sleep_interruptible`)检查死线,到点返回 `task_timeout` → 关游戏+助手、任务报未完成、**队列继续跑后面的任务**(区别于整轮总上限的截断);任务开始与 run_all 开头各打一行预算日志。插件显式配置 `max_run_min` 的任务不套动态预算(手工指定优先)。
- 两个入口(tkinter `游戏助手.pyw` 与 Qt `ui_qt/run_controller.py`)开跑前均计算并注入预算。
- 当前真实日志的预算:MAA 44 / 崩铁 34 / 终末地 74 / 原神 29 / 绝区零 33 分钟。
- 测试:新增 tests/test_task_budget.py 共 19 项(解析串行/并行/跨午夜/无结论块、预算公式含拖尾剔除与上下限、runner 三种卡住形态收尾+继续队列、显式 max_run_min 优先、预算内正常结束不误杀),全量 **347 项**通过。

### 追加(同日):单任务时长上限可按游戏手动设置 + 确认总上限未动

- 手动设置:两个编辑页(tkinter/Qt)高级选项新增「单任务时长上限（分钟，0=自动）」输入框,写插件的 `max_run_min`。0=自动(按统计预算,保存时清除手动值);填正数=整任务硬上限,**优先于统计预算**,从任务开始到结束超过该值即按「卡住」收尾(关游戏+助手、报未完成、继续下一个)。此前该字段只能手改插件 json,且只兜等待阶段;现在升级为整任务死线,与统计预算同行为(运行日志标「手动设定」区分)。
- 总上限(兜底)未移除:`queue_timeout_min`(设置页,当前 120 分钟,0=不限)原样保留——单游戏预算先触发掐掉卡住的任务,整轮总上限继续兜「整轮被多个慢任务拖长」的最后防线,两层并存。
- 测试:更新显式 max_run_min 语义相关断言,新增「无统计但手动设上限同样收尾」1 项,全量 **348 项**通过。

### 实现(终末地启动修复)

- MaaEnd 就地升级 v2.32.0 → **v2.33.0**(GitHub 直连不通,经镜像断点续传下载 313MB zip 校验后覆盖解压;config/cache/debug 用户数据不受影响,升级前 config 已备份到 cache/backup_config_before_v2.33)。v2.33.0(10-16 发布)新增前置任务「🚀启动游戏（PC）」:由它打开官方启动器并 OCR 点击开始游戏,天然满足新父进程校验。
- `config/mxu-MaaEnd.json`:活动实例「全套日常」队首插入 `__MXU_PRETASK__LaunchGamePC`(国服、启动器路径手动指定 `E:\open\Hypergryph Launcher\Launcher.exe`);删除「全套日常/快速日常」里旧的直启 Endfield.exe preAction。
- 插件 `plugins/5_明日方舟终末地.json` 与 `presets/catalog.json`:移除 pre_launcher/pre_args/pre_delay_sec(直启即触发拦截弹窗,且标题为 Endfield 的报错窗还会干扰 MaaEnd 找窗口);daily_done_patterns 补「收到停止自身请求」;待办与说明改写为「MaaEnd v2.33+ 前置任务启动游戏」。
- 待验证:首个完整运行(游戏助手下次开跑)观察 LaunchGamePC 是否成功拉起;即便失败,abort_on_pending(约 2 分钟收尾)与单任务预算 74 分钟两层兜底都不会再拖垮队列。

---

## 2026-10-12 · 修复:打包脚本换装失败/解析错乱(UTF-8+chcp 65001+LF 行尾) + 部署完成确认

背景:上一节的历史修复构建成功后,用户运行 build_exe_qt.bat 时 [3/3] 换装报「文件被占用」;更早一次运行还出现 `'。输出：' is not recognized`、`'退出），再重新运行本脚本。' is not recognized` 等半截中文被执行成命令、整行被跳过的怪象。

### 根因

- 三个 bat 均为 **UTF-8 无 BOM + `chcp 65001`** 组合:cmd 在批处理中途切换代码页后会按旧编码的字节偏移重新定位读取位置,解析从此错位——半行被执行、整行被随机跳过(运行检测因此失效);其中 `_deploy_update.bat`/`_restart_update.bat` 还是 **LF 行尾**(无 CR),进一步加剧。
- [3/3] 换装前不检测助手是否在运行,运行中 robocopy /MIR 会半途失败,把部署目录弄成一半新一半旧的混合状态(10-09 23:26 那次也是如此)。

### 实现

- 三个 bat 统一改为 **GBK 编码 + CRLF 行尾,删除 `chcp 65001`**(中文 Windows 的 cmd 原生读 GBK,无代码页切换即无错位;实测 GBK 下中文进程名可正确传入 PowerShell)。
- build_exe_qt.bat [3/3] 加固:①复制**前**先用 `Get-Process -Name '一键长草助手Qt'` 检测,运行中直接整步跳过并提示(dist 产物不受影响);②复制后自检 dist 与部署目录的 exe 文件大小,不一致即警告混合状态,避免带病启动;③报错文案改 ASCII 标点,避开 cmd 解析雷区。
- 实测:助手运行中检测命中(正确跳过)、尺寸比对混合状态可识别;部署完成后两者一致。

### 状态

- 2026-10-12 00:21 新包构建成功,部署目录与 dist 完全一致(0 差异文件);新实例 00:22:36 启动,`logs\界面错误.log` 已由新版本创建(错误留档生效)。历史功能请直接点「历史」验证;若再出异常,界面会弹真实错误并落盘到该文件。

---

## 2026-10-11 · 修复:「历史」对话框右侧运行记录列表空白(槽内异常被 PySide6 静默吞掉) + 全局错误留档

背景:用户报告「历史」打不开当天的运行记录——对话框日期列表正常(30 天),右侧「当天的运行记录」却完全空白(连「（当天没有运行记录）」占位都没有),点「查看选中」提示「请先选择一条运行记录。」。截图实例是 10-04 打包的 exe(进程 10-08 08:13 启动、管理员权限常驻)。

### 排查结论

- 代码、数据均验证无恙:从部署 exe 的 PYZ 里抽出 `ui_qt.log_panel`/`log_saver` 字节码与当前源码**逐函数比对完全一致**;`load_day` 的读取+拆分逻辑对 logs/ 全部 30 个 md 逐一跑通零异常;真实 MainWindow + 真实 settings 离屏驱动历史对话框,3 条(当日)记录正常填充。日志文件字节级扫描无坏码/孤立代理字符,冻结环境里 gbk/utf-8-sig 编解码器齐全。
- **机制实锤**:PySide6 6.11 对 Python 槽内异常只往 stderr 打一份 traceback 就吞掉,`setCurrentRow(0)` 照常返回——离屏实验复现:槽内抛异常后 Qt 把 currentRow 重置为 -1 并再次回调,对话框照常弹出、右侧列表空空如也,与截图逐像素吻合(日期列表无选中行)。而打包版无控制台,stderr 直接丢失,故障零痕迹——与 2026-09-12「日志查看器一打开即崩」(fbdc091) 同根:**槽内异常在打包版静默**。当晚运行实例脚下还发生过一次 robocopy 换装(10-09 23:26,exe 被锁未换成,_internal 同版本文件被更新),已排除为直接原因;具体触发异常留待新的留档机制抓到现行。

### 实现

- **全局错误留档**(ui_qt/app.py 新增 `_install_error_capture()`,main() 开跑前接入):`sys.excepthook`/`threading.excepthook` 与 sys.stderr 全部落到 `logs\界面错误.log`(每次会话写分隔头,含 PySide6/Python 版本;源码版 tee 双写控制台,打包版全落文件)——今后任何「点了没反应」打开该文件即见真实 traceback。
- **历史对话框加固**(ui_qt/log_panel.py):
  - `_read_log_text` 永不抛出:utf-8-sig 失败回退 gbk(errors=replace)后仍失败(如文件被独占锁定、权限异常)返回空串,不再让 gbk 回退自身的新异常穿透;
  - `load_day` 改 `except Exception` 兜底:失败时「读取失败」弹窗带 异常类型+信息,右栏放「（读取失败：…）」可见占位——空列表状态从此不可能出现;
  - `view_selected` 语义拆分:未选日期提示「请先选择一个日期」;当天无记录/读取失败提示「这一天没有可查看的运行记录」,不再误导性地要求「先选择一条运行记录」;
  - `view_whole_day` 同步 `except Exception` + 带路径的报错文案。
- 测试:+5 项(tests/test_log_history.py:垃圾字节不抛/目录路径返回空串/load_day 失败必留可见占位并弹窗/正常日仍列记录/无记录日占位;错误留档写文件+excepthook 捕获),全量 **328 项**通过。

### 用户侧恢复步骤

助手正在运行、exe 被占用,新 exe 已构建到 `dist\一键长草助手Qt\`。恢复:托盘图标右键退出助手 → 双击 `_deploy_update.bat`(robocopy /MIR 换装)→ 重新启动 `一键长草助手Qt\一键长草助手Qt.exe`。若「历史」再出异常,把 `logs\界面错误.log` 发来即可精确定位。

---

## 2026-10-09 · 修复:完成+静默自动收尾(idle_close) + 终末地 v2.31 完成判定

背景:①March7th 2026-10-04 起跑完后不再关闭游戏(日志不再有「游戏终止:StarRail」,10-01~03 每天都有、10-04 起消失),StarRail.exe 常驻,game 模式干等到整轮 120 分钟上限才强杀,10-05/07/08/09 四次全天首跑全部命中,每次白耗 88~113 分钟,其中三次把明日方舟和终末地挤出队列(「剩余任务不再运行」)。②终末地 MaaEnd 更新到 v2.31.0(10-05)后,任务队列末尾「退出 MaaEnd」任务触发自停,App 日志(debug\20*.log)改写「收到停止自身请求」+「kind: task-stopped」收场,旧完成关键词「收尾任务已提交」/「kind: tasks-completed」不再出现,10-05~10-09 连续 5 次误判「未完成」(maafw.log 里 DailyRewardStart 实际 Succeeded,奖励已领取)。

### 实现

- **idle_close 自动收尾**(log_watcher.py + runner_core.py):ScriptLogWatcher 新增 idle_seconds()——距最后一次读到新内容的秒数(poll 读到新字节即刷新,轮转从头读也算);_wait_until_all_gone 新增结局 "idle_done"(日志有完成证据 has_done_evidence 且已 idle_close_min 分钟无新输出,优先级:finish_on_done 之后、queue_timeout 之前)。game 模式自动关闭游戏+助手进程继续队列(提示「已报告任务完成，且已 5 分钟无新日志，自动关闭游戏与助手进程」);helper 模式经 _handle_wait_anomaly 清理常驻助手+游戏。默认 DEFAULT_IDLE_CLOSE_MIN=5 分钟全局生效,插件键 idle_close_min 可覆盖(0=关闭);游戏还在且日志仍有新输出时静默计时不断刷新,不会强关。星铁场景实测等效:08:45:55 日志静默 → 约 08:51 即收尾,不再拖到 10:13。
- **终末地完成关键词**(plugins/5_明日方舟终末地.json + presets/catalog.json):daily_done_patterns 增加「收到停止自身请求」(v2.31+ 任务队列末尾「退出 MaaEnd」触发自停的专属行,手动停止走别的路径不写这行);旧关键词保留兼容旧版。finish_on_done 随之恢复生效。插件 json 改动经 refresh_pattern_fields 开跑前自动重读,无需重启助手。
- 测试:+16 项(idle_seconds 锚点/刷新/无新数据不刷新;_idle_close_min 解析;idle_done 契约含 300 秒边界/finish_on_done 优先;game/helper 两模式端到端;日志活跃/无完成证据/idle_close_min=0 三种不触发),全量 **322 项**通过。

---


## 2026-10-04 · 修复:重新打包发布 + 完成结论行带 📦

背景:用户指出终末地仍未正常判定——根因是实际运行的是 09-29 22:14 打包的 exe,09-30 之后的代码(完成判定辅助/📦/finish_on_done/免重启同步)都没进包;且旧实例以管理员权限常驻,非提权进程无法结束它(此前的"进程不在"判断也因 GBK 输出配 UTF-8 grep 而误判)。

### 实现

- **完成结论行带 📦**(runner_core.py):_log_task_final 在「[任务完成] 名字 · 已完成」后追加「　📦 xxx」(任务简短信息与汇总行/md/邮件统一)。
- **重新打包并重启**:PyInstaller 重构建(uac_admin onedir,01:13);旧实例管理员权限 taskkill 被拒(拒绝访问),改由一次 UAC 提权脚本完成 结束旧实例 → robocopy /MIR 换装 → 拉起新实例,重启成功。提取锁定文件时的 robocopy 错误行需按中文 locale(「正在复制文件」)解析。
- **抽卡资源核对结论**:五个脚本日志均不记录抽卡货币数量(合成玉/星琼/菲林/原石/星票,含 GBK 编码排查),现有 📦 内容为各日志实际所有的数量(MAA 战斗掉落累计、崩铁开拓力剩余、绝区零剩余电量);脚本侧不改则抽卡数无从提取,机制已就绪可随时加一条 reward_patterns。
- 测试:306 项通过;新 exe(01:13)已安装并运行。

---

## 2026-10-02 · 修正:10-02 日志误判更正 + 插件关键词免重启生效

背景:核对 10-02 运行——五个游戏每日实际全部领取成功(终末地 MaaEnd 05:44:52 提交 → 06:00:54/06:12:22 两号 DailyRewards → 06:17:30 tasks-completed 完整跑完),但助手仍判终末地「未完成」。根因:助手实例是 09-30 晚改配置前启动且常驻,内存里的完成关键词/数量关键词还是旧值(佐证:MAA 当日 asst.log 有 93 条 StageDrops 数量行,汇总行却无 📦)。运行中的旧实例已于当日关闭。

### 实现

- **日志更正**(logs/2026-10-02.md):摘要与汇总块中终末地 ❌→✅、结论改为「完成 5 个」,并附更正说明(依据 MaaEnd 自身日志时间线;运行日志正文保持原样不篡改)。
- **插件关键词免重启生效**(ui_qt/core_glue.py):新增 refresh_pattern_fields()——开跑前从磁盘重读插件的日志关键词/兜底字段(daily_done_patterns/daily_pending_patterns/stamina_patterns/reward_patterns/abort_on_pending/finish_on_done/max_run_min)覆盖内存值;文件缺失/损坏保留内存值,显示类字段不覆盖。Qt(run_controller)与旧版 .pyw 开跑 worker 均已接入,外部或手动修改插件 json 后无需重启助手。
- 测试:+3 项(磁盘覆盖内存/缺失损坏保留/显示字段不动),全量 **306 项**通过。

---

## 2026-10-01 · 功能:finish_on_done(完成即收尾) + 10-01 运行核对结论

背景:核对 10-01 运行发现——终末地任务组 08:03:35 已完整跑完(两号 DailyRewards 07:55/08:02 均执行、tasks-completed 出现),但 MaaEnd 跑完不自动退出,助手空等 53 分钟到 120 分钟上限才强杀并判「未完成」(漏判根因:助手实例是 09-30 晚改配置之前启动的,内存里还是旧关键词;重启助手即生效)。另外新增:日志出现完成证据时提前收尾,不再空等常驻脚本退出。

### 实现

- **finish_on_done 插件选项**(runner_core.py + log_watcher.py):log_watcher 新增 has_done_evidence();_wait_until_all_gone 新增结局 "done"(finish_on_done 开启且 watcher 已提取到完成行,优先级在 queue_timeout 之前);helper/game 两种等待模式到 "done" 都输出「脚本日志已报告任务完成，结束等待并清理常驻进程/关闭游戏」并杀残留进程,任务按日志判定(通常已完成)。未开启时行为与旧版完全一致(等退出/等超时)。终末地插件与预设已启用(实测 v2.30.1 跑完不退出);其它脚本默认关闭——部分脚本的完成关键词出现在任务中段,提前收尾会误杀后续工作。
- preset_catalog.build_plugin 复制键列表加入 finish_on_done;插件 5 notes 补充实测依据。
- 测试:+3 项(done 证据提取/开启时提前收尾杀进程/未开启保持旧行为),全量 **303 项**通过。

---

## 2026-09-30 · 功能:领取资源上汇总行 + 终末地(MaaEnd)完成判定修正

背景:①MaaEnd v2.30.1 的日志不再输出「收尾任务已提交」(旧完成标志),2026-09-30 实测任务组完整跑完却被判「未完成」;用户配置双账号(同一实例内 AccountSwitch 切号跑两轮日常,各带一个 DailyRewards)。②要求汇总行带上各脚本当日领取到的资源数量(日志里有数量就加,没有不加)。

### 实现

- **完成判定修正**:插件 5 与预设 catalog.json 的 daily_done_patterns 增加 `kind: tasks-completed`(MaaEnd App 日志中任务组结束的标志行;双账号在同一任务组内顺序执行,该行出现即整组含两轮 DailyRewards 全部跑完;中途死掉则无此行照常报未完成,失败关键词 abort_on_pending 保留)。
- **数量提取**(log_watcher.py):ScriptLogWatcher 新增第 4 类 reward_patterns/reward 分类,与体力类可同一行命中互不抢占;finish() 返回 reward 原始行 + reward_compact 压缩短文本。压缩规则 compact_reward_lines():MAA StageDropsTask JSON 行提取 itemName/quantity 并跨行累计同名物品(「龙门币×60000 声望×1728」);普通行去时间戳前缀(三种形态:[]包裹/ISO 日期/HH:MM[:SS],含逗号毫秒)、去日志级别词,OneDragon 指令行只留「返回状态」之后的结果;最多 4 条。
- **汇总行展示**(runner_core.py):任务结果经 out/reward_text 与 task_finished 事件 rewards 字段流转,「每日奖励完成情况汇总」每行在游戏名后追加「　📦 xxx」;未配置或未命中不追加。_log_daily_summary 兼容旧 2 元组行。
- **md 摘要/邮件**:log_saver.build_run_markdown 3 元组任务行渲染「- ✅ 名字　📦 xxx」(2 元组兼容);notify_core.build_summary_mail 同步携带(「已完成 · 名字（📦 xxx）」);run_controller 与旧版 .pyw 的 task_finished 处理均改存 3 元组。
- **插件配置**:MAA reward_patterns=["StageDropsTask"](战斗掉落累计);崩铁=["开拓力剩余\d+/\d+"];绝区零=["剩余电量 \d+"];原神 BetterGI 与终末地日志无数量,按约定不配。preset_catalog.build_plugin 复制键列表加入 reward_patterns。
- 测试:+9 项(奖励提取/压缩聚合/同行双分类/汇总行渲染/2 元组兼容/端到端流转/md 摘要),全量 **300 项**通过;实测今日 5 脚本真实日志行,汇总行输出符合预期。

---

## 2026-09-29 · 功能:单轮运行总时长上限(卡死自动收尾) + 日志耗时统计

背景:整轮串行任务偶尔卡死在某个游戏/脚本里(实测单轮被拖到 2-5 小时)。要求:给整轮运行加一个可在设置中调整的最长时长,到点自动结束本轮、关闭仍在运行的脚本和游戏;默认/重置值按日志里正常完成记录的平均耗时估算。

### 实现

- **耗时统计模块**(run_stats.py 新文件):解析 logs/*.md 的「## 运行记录」标题与摘要,返回每次运行耗时;估算口径 = 结果「全部完成」且游戏数等于日志中最大队列的记录(排除用户停止/失败/部分未完成,以及只补跑一两个游戏的短记录),给出次数/平均/中位/最快/最慢。suggest_timeout_min() = 平均耗时,resolve_queue_timeout_min() 按设置值 → 日志估算 → 兜底默认(120 分钟)三级解析;normalize_timeout_min() 夹取 0-1440(0 = 不限制)。实测当前日志:11 次正常完整运行,平均 75.3 分钟(最快 54.1,最慢 128.5)。
- **运行引擎**(runner_core.py):Runner 新增 queue_timeout_min 参数(0 = 不限制),run_all 开始时计算死线;_wait_until_all_gone 新增 "queue_timeout" 结局、_wait_until_any_appear/_sleep_interruptible 到点提前退出。到点行为:当前任务按既有超时路径强制收尾(杀助手+游戏进程、标记未完成),串行队列不再启动剩余任务,错峰等待中的并行任务不再拉起,queue_finished 事件带 result="timeout"。
- **结果文案**:log_saver 结果标签 +「超时结束」;notify_core 汇总邮件主题加「（超时强制结束）」、状态行「总时长超限，强制结束」;ui_qt 运行栏 finished 超时显示红色、主页标题「已达时长上限 · 本轮强制结束」;旧版 .pyw 同步接线(同一 settings.json,运行行为与提示一致,设置界面改动仍在 Qt 版)。
- **设置页**(ui_qt/settings_page.py):定时任务与邮件通知之间新增「07 单轮运行时长上限」分区:QSpinBox(0-1440 分钟,0 显示「不限制」)+「重置为平均值」按钮 + 统计提示行(正常完整运行次数/平均/最快/最慢)。改动即写 settings["queue_timeout_min"] 并即时生效(下一次运行读取)。锚点导航同步新增,邮件通知/通用顺延为 08/09。
- **运行链路**(ui_qt/run_controller.py):begin_run 工作线程按 resolve_queue_timeout_min 取生效上限传入 Runner,定时任务与手动运行同享。
- 测试:+9 项(标题解析/跨天/过滤口径/归一化/三级解析/等待结局/整轮超时收尾不再启动/并行不拉起/设置页分区冒烟),全量 **291 项**通过。

---

## 2026-09-19 · 功能:液态玻璃调参面板 + 壁纸预设/自定义持久化

背景:用户要求在窗口右下角加一个动态调整液态玻璃参数的入口,并可持续配置背景壁纸。

### 实现

- **调参面板**(ui_qt/glass_tune.py 新文件):运行条最右端(窗口右下角)新增 🎨 ghost 圆钮,点击在其上方浮出玻璃材质面板(宽 340);五根滑杆实时调 模糊 2-24px / 饱和 100-220% / 透镜 0-60% / 色散 0-30% / 白染 0-80,另有壁纸下拉(极光/落日金/青雾/自定义)、自定义图片选择("…" 钮)、恢复默认。改动写入 settings["glass"] 并走 save_settings_soon 持久化。
- **参数管线**(glass.py):glass_params() 统一读取/类型强转/区间 clamp/未知变体回退;模块级 _VERSION 版本号,面板改动 → bump_version() → 材质缓存键全部失效 → findChildren(QWidget).update() 全量重绘;material()/_paint_glass()/wallpaper() 全部改从 settings 读参(缺省回退 _GLASS_DEFAULTS,向后兼容)。
- **壁纸预设**:wp 变体 极光/落日金/青雾 三套色板(_PALETTES:天空渐变+柔光色斑+地平线剪影带+雾色),自定义图片按 cover 铺满(失败回退极光),缓存键含文件 mtime。
- **可见性**:入口钮仅玻璃主题显示(_refresh_glass_button 挂在 _apply_bar_float),切走主题自动隐藏并收起面板。
- 测试:+3 项(params 默认值与 clamp/壁纸变体缓存与差异/材质遵守 settings),全量 **267 项**通过;离屏验证三变体与面板展开渲染。

---


## 2026-09-19 · 功能:悬浮玻璃小球 + 六参数实时调参 + 背景图片/纯色

背景:用户要求窗口右下角放一个悬浮圆形小球(固定、不随内容滚动),点击弹出参数面板:模糊/扭曲置换/色差/玻璃透明度/菲涅尔高光/圆角六项实时可调;背景支持图片文件与纯色。

### 实现

- **GlassBall**(glass_tune.py):48px 圆形玻璃小球(QAbstractButton 自绘 = _paint_glass 半径 clamp 成圆 + 三道滑杆图标),parent 为中央画布,固定右下角(运行条可见时浮于其上 78px,主页隐藏运行条时贴底 16px),resizeEvent/go()/_apply_bar_float 三处重定位;仅玻璃主题显示。
- **六参数**:opacity(材质绘制不透明度 0.30-1.0,越低壁纸透出越清晰)、fresnel(棱边高光 alpha 倍率 0-2.0,作用于双层高光环+顶缘内发光)、radius(圆角 0-36,>=短边一半自动成胶囊;侧栏显式 radius=0 优先)。_paint_glass 签名 radius 默认 None → 取面板参数;GlassCard/GlassPanel/CornerCard 全部改走调参圆角。
- **背景三模式**:wp = 极光/落日金/青雾/图片/纯色(旧值"自定义"自动迁移为"图片");纯色在 wallpaper() 直接返回纯色位图(下游材质管线原样工作),缓存键含色值;图片沿用 cover 铺满 + mtime 缓存键;非法色值回退默认。面板上"图片…"/色块钮按模式显隐,色块钮开 QColorDialog 并实时预览色值。
- **面板**:六滑杆(模糊/扭曲/色差/透明度/菲涅尔/圆角)+ 背景行 + ✕ 关闭;120ms 防抖 → bump_version → findChildren update 全量重绘 → save_settings_soon 持久化。
- 修复:_glass_panel 在移除旧运行条按钮后未初始化的 AttributeError;glass_tune 缺 QTimer import。
- 测试:+2 项(新键 clamp 与旧值迁移/纯色壁纸平坦性),全量 **269 项**通过;离屏验证小球定位/面板展开/纯色渲染。

---


## 2026-09-19 · 功能:动态壁纸(默认开启)——柔光色斑多频漂移

背景:用户要求液态玻璃默认背景换成动态壁纸。

### 实现

- **帧驱动**:glass.py 模块级 _FRAME 帧计数 + next_frame()/current_frame()/animating(settings) API;GlassCanvas 内置 80ms 心跳定时器(12.5fps):每 tick 推帧并重绘画布,每 3 帧同步一次玻璃面板材质(面板是磨砂的,低频同步无观感差异,CPU 减半)。条件不满足(非玻璃主题/开关关/窗口隐藏/最小化)自动停表,不烧 CPU。
- **漂移**:壁纸柔光色斑按多频正弦缓慢漂移(每枚独立相位/频率,周期约 10-20s),地平线带保持静止(构成"景",漂移的是"光")。
- **性能**:动画帧不走壁纸缓存(每帧直接绘制,7 枚径向渐变 ≈2-3ms);面板材质缓存键含帧号,动画模式跳过 numpy 提饱和步骤(色相已烘进壁纸绘制),每帧仅剩 模糊+位移双线性。
- **持久化**:settings["glass"]["animated"](默认 True);调参面板新增"动态壁纸(柔光缓慢漂移)"开关。
- **修复**:上轮清理 import 时误删 glass.py 的 QTimer,导致 GlassCanvas 构造抛 NameError 被 _build_shell 静默回退成普通 QWidget(壁纸画布整个消失);已恢复 import,且回退路径现在打印 traceback 留痕。全量 **269 项**测试通过。

---


## 2026-09-26 · 性能+观感:液态玻璃 v12——共享磨砂烘焙层,根除交互卡顿

背景:用户反馈"巨卡顿"且观感未达参考图(rdev card.png)。三份评审(A 现状代码/B rdev 源码/C 实拍对比)定位根因后,按 docs/superpowers/plans/2026-09-19-glass-v12-shared-backdrop.md 执行。

### 根因(评审结论)

1. 动画每帧迫使**全窗重绘**(~125ms/帧,1600×900 全部子控件重组),且 4 个玻璃面各自重跑完整 numpy 管线 → 每帧 40-80ms 全在 UI 线程 = 巨卡顿。
2. 壁纸的"地平线剪影带"是硬边不透明暗带,穿过队列卡形成脏带,行文字不可读。
3. 有效模糊仅 3-5px(rdev 6-20px),壁纸结构透过玻璃仍锐利,"磨砂感"不成立。
4. 深色文字体系要求磨砂恒亮,但暗带使玻璃局部变暗。

### 修复

- **共享磨砂烘焙层 backdrop()**:每动画帧只烘焙一次整窗磨砂层(壁纸(半分辨率) → _blur_strong 6 次平滑缩放 → saturate 1.4 → bright),所有玻璃面从该层**裁剪+每面透镜位移/色散**(1/3 分辨率计算再放大;位移坐标网格按尺寸缓存)。material() 从"全管线"瘦身为"裁剪+位移"。
- **壁纸 v4**:删除硬边地平线剪影带;三变体改四段亮调天空 + 柔光色斑 + 每变体 2 枚软暗斑(径向渐变自然过渡,重模糊后=柔和暗晕);新增 test_wallpaper_no_hard_edges(三变体行间梯度 <12 断言)。
- **动画降频**:12.5fps→700ms 准动态步进(漂移周期 10-20s,肉眼近连续),占空比 ≈18%;条件不满足自动停表。
- **面板新增"亮度"滑杆**(bright 0-20%,烘焙于 backdrop);投影色改中性黑;头卡玻璃模式角标改白。
- 兼容:material 接受 radius=None(取面板圆角);失败路径全部 traceback 留痕。
- 测试:**272 项**全通过(+硬边检测/backdrop 共享与软化/亮度等 4 项);离屏三页验收:暗带消失、行文字可读、重度磨砂质感成立;帧耗时实测单步 86-104ms(700ms 间隔,占空比 18%,交互不再阻塞)。

---


## 2026-09-17 · 功能:主题系统扩容——复刻旧版四主题与旧版 UI + 新增「液态玻璃」(v2 真玻璃质感)

背景:Qt 版此前只有「纸上工作台/夜间游戏台」双模式;tkinter 版的四套主题(橙黑/绝区零/英伦/极简)在重设计时被合并迁走。用户要求复刻旧四主题,并新增苹果最新「液态玻璃」。第一版玻璃(浅色底+半透明卡)被否定——“不像”,重做为 v2。

### 复刻四主题

- 色板逐项取自旧版 `游戏助手.pyw` THEMES 原文(bg/panel/line/fg/sub/accent/on_accent/log_bg/log_fg/ok/warn/err/log_gold/log_blue),再按新体系补齐派生键(accent_hover/各 *_soft 徽标底/hover_bg/dim_bg/log_bar 等);极简沿用旧版浅色日志区,其余保持深色终端;圆角统一 2px。
- LEGACY_THEME_MAP 清空:旧四名回归正式主题,老 settings 的「橙黑」等取值直接命中复刻主题。

### 液态玻璃 v9(multi-agent 评审后按计划对齐 rdev/liquid-glass-react)

三个并行 agent 交叉评审(现状代码审查 / rdev 源码研究 / 实拍视觉对比)定位出差距根因,按 docs/superpowers/plans/2026-09-19-liquid-glass-parity.md 执行 7 个任务:

- **Task 1 壁纸全幅可见**:玻璃主题下 glassBody/glassBarWrap/glassPane/glassHead/glassScroll/glassPage/QStackedWidget/QSplitter/QScrollArea 及其子控件全部透明(theme.py 覆盖块)——此前壁纸被中间容器的不透明底色遮死,主内容区是纯白底。
- **Task 2 队列卡 NameError 修复**:home_page.py 引用了不存在的 `home` 变量,NameError 被 try/except 吞掉,主页最大卡面从未接入玻璃;现接入 GlassCard + QGraphicsDropShadowEffect(中性黑 rgba(0,0,0,64))。
- **Task 3 壁纸结构**:亮天空 + 深紫地平线剪影带(y≈0.31-0.41,两层)横穿头卡底缘/队列卡顶缘 + 下景雾化——折射有了高对比内容可弯折(rdev card.png 的栈桥剪影结构)。
- **Task 4 material v2(rdev standard 等价)**:_blur 改双程 ping-pong(真模糊,3.5→10px 等效);margin 只作模糊出血(修复含 margin 采样图被压扁导致的背景错位);**全域线性斜坡位移**(rdev standard 贴图 R255→0/B255→0 的线性 ramp,负 scale → 采样坐标向中心收敛 = 均匀放大透镜,替换掉自研的边缘环带位移);RGB 三通道位移错位色散(0/0.5/1.0);saturate 1.4、去 brighten(rdev 无 brightness 项);+单测 tests/test_glass_material.py 3 项。
- **Task 5 棱边/投影/角标**:rdev 式双层高光环(1.5px screen + 1px overlay)+ 顶缘内发光带 + 底缘内暗线 + 外缘暗细线;玻璃模式下头卡四角角标改白(原蓝色误读为选中框);运行条投影改中性黑;侧栏右缘落影(_apply_sidebar_shadow)。
- **Task 6 设置页假玻璃统一**:secCard 接入 GlassCard(玻璃模式跳过 QSS 重刷)。
- **Task 7 端到端**:提权关旧 exe → 重打包 → 启动新 exe 验收。全量 **264 项**测试通过(261 基线 + 3 玻璃材质新增)。

为什么以前差距大(复盘结论):壁纸被遮、队列卡未接入、材质不透明且采样的是苍白壁纸、模糊只有 2px 级、位移设计与 rdev 相反——五个问题叠加,任何单点调参都无法掩盖。

---


## 2026-09-17 · 修复:日志面板三处问题(专注按钮样式/工具栏溢出/视图 600 行静默裁剪)

背景:用户截图要求审查日志框。代码+截图对照发现三处问题。

### 问题与修复

- **「□ 专注」按钮样式不一致(实锤 bug)**:它构造时是裸 `QPushButton`(系统浅色样式),而其他工具按钮走 `_tool_button` 套深色幽灵样式;唯一会补样式的 `refresh_toolbar()` 全工程**从未被调用**(死代码)。修复:构造时改走 `_tool_button`;并把 `refresh_toolbar()` 接进 `apply_theme_and_rebuild`(附带修复切字号档后工具栏字体不刷新的隐性 bug)
- **工具栏溢出**:一行不换行布局里「自动保存到 logs\YYYY-MM-DD.md」长标签 + 6 个按钮,窄窗口(默认宽 1060)或大字号时最右侧按钮会被挤出可视区且无法点击。修复:保存/行数两个标签 `setMinimumWidth(0)` + `SizePolicy.Ignored`(窗口变窄先裁标签不裁按钮),保存文案缩短为「自动保存 logs\YYYY-MM-DD.md」
- **视图 600 行静默裁剪**:`setMaximumBlockCount(600)` 导致多任务长跑时早期结果区被悄悄挤出视图,行数标签的丢弃提示只反映 store 的 1 万行上限。修复:视图上限提到 **2000**,行数标签加 tooltip 说明「界面最多保留最近 2000 行;复制/导出为全量」
- 测试:上限断言改用 `glue.LOG_VIEW_LINES` 常量;新增 3 项(专注按钮幽灵样式/标签可收缩/refresh_toolbar 接线后样式正确);全量 **261 项通过**

---

## 2026-09-16 · 修复:脚本失败常驻不退拖死队列(终末地卡 3 小时)+ 等待兜底机制

背景:05:00 定时队列跑到第 5 个任务「MaaEnd · 终末地」时,Endfield 冷启动 37 秒窗口尚未建立,MaaEnd 搜窗 0 个报「任务启动失败」后 GUI 常驻不退、不重试;助手 helper 等待**无任何超时**,串行队列从 05:36 空转到 08:40(用户手动关掉 MaaEnd 才收尾),游戏挂机 3 小时。

### 根因(三路并行取证:日志时间线 / 引擎机制 / 插件与 MaaEnd 本体日志互证)

1. `pre_delay_sec=30` 太短:Endfield 冷启动窗口建立慢,MaaEnd 启动即搜窗失败,失败后不重试也不退出
2. `runner_core._wait_until_all_gone` 是无界 `while True`,唯一出口是目标进程消失——游戏由前置程序拉起、脚本死了无人关它 → 无限等待
3. 插件失败关键词 `任务启动异常` 与 MaaEnd 实际文案 `任务启动失败` 不匹配,失败证据全程没被识别

### 修复

- **`runner_core.py` 等待兜底**(helper/game 两模式通用):
  - `_wait_until_all_gone` 增加返回值契约 `"gone"/"stopped"/"timeout"/"failed"`,新增 `timeout_min`(单任务等待上限)与 `abort_on_pending`+`watcher`(日志失败证据)参数;旧调用(无新参)行为不变
  - 新增 `DEFAULT_MAX_RUN_MIN=120` 与 `Runner._max_run_min(p)`(任务配置 `max_run_min` 覆盖,支持小数):超时即视为脚本异常,`_handle_wait_anomaly` 杀掉残留助手与游戏(**含 `/t` 进程树**),队列继续
  - 任务配置 `abort_on_pending: true` 时,日志出现失败证据立即收尾,不等脚本退出;**未开启的任务(如 MAA 的瞬时 SubTaskError)行为与旧版完全一致**
  - 状态语义:超时/失败收尾时若日志给不出结论 → 按未完成;但日志已有完成证据(如收尾任务失效没退出)不冤枉
  - `_kill` 加 `/t` 树杀,taskkill 非零返回码如实提示「未在运行」,不再假报已关闭
- **`log_watcher.py`** 新增 `has_pending_evidence()`:等待期间快速判定失败证据
- **插件/预设修复**(5_明日方舟终末地.json + catalog 的 maaend_gui 预设):`pre_delay_sec` 30→90(冷启动窗口);失败关键词改为 `任务启动失败`/`任务启动异常`/`未找到窗口`;开启 `abort_on_pending`
- **预设白名单补齐**:`preset_catalog.build_plugin` 与 `add_page` 导入覆盖清单加入 `daily_done/daily_pending/stamina_patterns`、`abort_on_pending`,新装用户直接拿到修复后的配置
- 新增 `tests/test_runner_watchdog.py` 15 项(超时收尾/失败证据收尾/未开启不误杀/秒退兜底关游戏/完成证据不冤枉/返回值契约);全量 **258 项通过**

---

## 2026-09-16 · 修复:「下次定时」三处显示不同步 + 滚轮扫过控件误改值

背景:用户反馈 ①主页徽标与设置页角标显示的下次定时时刻对不上;②鼠标滚轮扫过设置页的时间/数字/下拉控件时,不需要点选就悄悄改了值(全页面通病)。

### 根因与修复

- **显示不同步**:`_sched_next` 变化(改设置/到点推进明天)时只同步了顶部运行条与托盘;主页徽标仅在各插件操作后重渲,`go("home")` 不刷新 → 主页停留在旧时刻。修复:`schedule_resync()` 与 `_sched_tick` 收尾各加一行 `home_page.refresh_status()`(`schedule_resync` 在 `__init__` 早期被调,主页尚未创建,须 `getattr` 守卫),另在 `go("home")` 时也重刷兜底。设置页角标本就随 `refresh()` 读 `_sched_next`,无需改
- **滚轮误改**:Qt 把滚轮事件派发给鼠标所指控件,`QComboBox/QAbstractSpinBox`(含 QSpinBox/QTimeEdit)悬停即改值。新增全局 `widgets.WheelFocusGuard`(经 `app.installEventFilter` 装 QApplication):控件无焦点时滚轮转发给父级(外层滚动区域照常滚屏),有焦点时放行正常步进。`main()` 里安装一次,对全部页面与对话框生效
- 新增 6 项回归测试(徽标同步×2 + 滚轮防护×4);全量 **243 项通过**,重新打包部署

---

## 2026-09-15 · 新功能:邮件通知——任务跑完自动把完成汇总发到邮箱(零费用)

背景:用户希望任务队列跑完后收到一条简短完成情况通知,人不在电脑前也能知道挂机结果;要求不引入任何付费第三方服务。

### 方案与改动

- **免费原理**:QQ/163 邮箱官方自带 SMTP 发信服务,用「授权码」登录(非登录密码),标准库 `smtplib` 直发,**零新依赖、零费用**;手机端装QQ邮箱APP或微信开「QQ邮箱提醒」公众号即可实时推送
- **新增 `notify_core.py`**(模式同 schedule_core,纯标准库):`notify_config()` 归一化读取 `notify_*` 设置键;`build_summary_mail()` 纯函数生成主题+正文(文案复用 runner_core `_log_daily_summary` 的 ✅/❌/⚠ 风格,含结论行与运行时段);`send_email()` 按 465→SMTP_SSL / 587→STARTTLS 自动选择,15 秒超时,SMTP 错误转中文提示(**SMTPException 是 OSError 子类,except 顺序必须在其前**);`notify_run_finished()` daemon 线程异步发送、失败只写日志不影响收尾;`send_test_email()` 供设置页测试
- **`ui_qt/run_controller.py` `_finish_run()`**:在 `save_run_log()` **之前**调用通知(之后 `_run_started_at` 被置空);数据用现成的 `_run_tasks`(task_status)与 `run_state["result"]`;用户手动停止的一轮也发(正文标注「用户手动停止」)
- **`ui_qt/settings_page.py`**:锚点导航插入「07 邮件通知」分区(通用顺延为 08):启用开关/邮箱类型下拉(QQ/163/自定义,预设商自动填服务器端口)/登录邮箱/授权码(密码框)/收件邮箱(留空=发给自己)+「发送测试邮件」按钮;发送线程经 `notify_logged` Signal(Queued)桥回主线程写日志面板(`append_log` 直接碰控件,不能跨线程直调)
- **`build_exe_qt.bat`** 语法检查清单补 `notify_core.py`(spec 靠 import 图自动收集,无需改)
- 新增 `tests/test_notify_core.py` 16 项(配置归一化/汇总文案/假 SMTP 打桩,不真发网络);全量 **236 项通过**,已重新打包;部署收尾时助手正在运行、exe/DLL 被占用无法覆盖,关闭助手后运行 `_deploy_update.bat`(一次性脚本,用完可删)即完成

---

## 2026-09-15 深夜 · 修复:任务结束的熄屏日志没写进 md(只在界面闪过)

背景:用户核查日志发现,当天 5 条运行记录全部只有开跑的「运行期间保持屏幕常亮」,没有任何「任务结束:屏幕常亮已解除/已主动熄屏」——熄屏判定形同不可查。

### 根因与修复

- `_finish_run` 里熄屏判定与日志入队发生在 `save_run_log()` **之后**:`_enqueue_log` 要等下个 33ms 排水周期才进保存缓冲,而 md 已在判定前落盘 → 熄屏结论只进了界面面板,且界面日志在下次开跑时被清空,记录永久丢失
- 修复:熄屏判定移到 `save_run_log()` 之前;日志行**直接 append 进 `_run_log_buffer`**(md 来源)同时 `_enqueue_log`(界面);文案构造抽为纯函数 `build_display_release_message(idle, blanked, timeout)`(主动熄屏/有人操作/从不熄屏告警/未知四种分支)
- 新增 4 分支文案测试;全量 **220 项通过**,重新打包部署

---

## 2026-09-15 · 单实例锁改为可配置:设置 → 通用「仅允许同时运行一个助手」(默认开)

背景:单实例锁自 09-15 起无条件生效;用户要求做成设置选项。

### 改动

- **`ui_qt/app.py` `main()`**:启动早期 `glue.load_settings()` 读设置,仅当 `single_instance` 为 True(默认,缺省即开)才获取单实例锁;关闭时重复启动就是真正的多实例。`--smoke` 冒烟仍无条件跳过锁
- **`ui_qt/settings_page.py`**:锚点导航新增「07 通用」分区,内含「仅允许同时运行一个助手」Switch(默认开)+ 说明文字(重复启动只唤醒已有窗口、防止抢鼠标/重复跑队列、**重启助手后生效**);refresh() 同步控件与主题配色
- 帮助页「小提示」补多开说明
- 新增 1 项设置页开关测试;全量 **217 项通过**,重新打包部署;实弹验证:运行中二次启动 exe,进程数保持 1,设置默认值生效

---

## 2026-09-15 · 熄屏全程可观测:电源计划熄屏超时读取 + 生命周期日志

背景:用户希望"通过日志判断脚本到底会不会影响显示屏正常熄灭"。此前只有主动熄屏动作有日志,保持常亮的开始/解除都是静默的。

### 改动

- **`power_ctrl.video_idle_timeout_sec()`**:读取当前电源计划「在此时间后关闭显示」的交流超时秒数(0=从不)。实现为解析 `powercfg /q SCHEME_CURRENT SUB_VIDEO VIDEOIDLE` 输出,按「交流电源设置索引/AC Power Setting Index」标签行精确匹配(输出里的最小/最大/增量也是 0x 行,不能取第一个);中文系统输出为 GBK,须按 GBK 解码(纯 ASCII 的 hex 虽不受影响,但中文标签会)。非 Windows/解析失败返回 None
- **`ui_qt/run_controller.py`**:任务开始时记录「运行期间保持屏幕常亮…结束后约 5 分钟内自动熄屏」;`_finish_run` 里熄屏判定**全程写日志**——主动熄屏(无操作≥5分钟)或未触发(刚检测到操作 X 秒)都输出,后者附上电源计划的自动熄屏超时;电源计划为「从不关闭显示器」时明确告警
- **`ui_qt/app.py`**:`_apply_schedule_power` 首次持有防睡眠时记录「等待定时期间:阻止系统睡眠(显示器不受影响,照常熄灭)」
- 新增 1 项测试(本机应读到 300 秒);全量 **216 项通过**,重新打包部署

### 现场排查记录(2026-09-15 00:40 powercfg /requests)

助手空闲等待定时时段:SYSTEM 持有者 = 助手(防睡眠,设计行为)+ **RustDesk.exe**;**DISPLAY 持有者 = RustDesk.exe**——远程桌面软件 RustDesk 在挡熄屏,若其常驻持有,屏幕会一直亮,与助手无关。用户需自行检查 RustDesk 设置(或用完退出)。

---

## 2026-09-14 · 新增 game_resolution:开跑前同步原神游戏内分辨率,根治「游戏把桌面顶回非 16:9」

背景:原神把分辨率顶回 2560×1600 的行为一天内搞挂了两轮(11:59 中午轮、19:48 手动轮,BetterGI 报「游戏窗口分辨率不是 16:9」直接罢工)。查明原神是 Unity 游戏,窗口分辨率存注册表 `HKCU\Software\miHoYo\原神` 的 `Screenmanager Resolution Width/Height_h*` 键(国际服 COGNOSPHERE 键兜底),启动按它设置显示模式、退出写回实际值——里面存了原生 1600 时,助手切好的 1440 桌面会被顶回去。

### 改动

- **新模块 `game_resolution.py`**(模式同 display_ctrl 的"切换-还原"):
  - `sync(w, h, game_running=False)`:开跑前把注册表宽高暂改为运行分辨率,原值记入 `game_resolution_state.json`;游戏在跑/找不到键/已一致时不动(一致时顺带清残留记录);只写宽高两个值,全屏/窗口偏好不动
  - `restore_original(original, synced_wh=…)`:结束后还原原值——**手动玩原神仍可用原生分辨率**;若游戏退出时自行写了别的值则尊重游戏不再还原
  - 非 Windows / 无 winreg 全部降级为空操作
- **`ui_qt/run_controller.py` 接线**:display 切换完成后对原神注册表做同步(游戏进程 YuanShen/GenshinImpact 在跑时跳过);finally 里与分辨率恢复一起还原原值,任何异常路径不阻塞 `__DONE__`
- 设置页「运行时分辨率」分区说明补充该行为;build 脚本语法检查补 game_resolution
- 已在真注册表实弹验证:写入 1920×1080 → 还原 2560×1440 → 残留清零;全量 **215 项测试通过**(新增 6 项编排逻辑测试),重新打包部署

### 注意

- 挂机期间原神以 16:9 运行是 BetterGI 类脚本的硬性要求;还原机制保证平时手动玩不受影响
- 若手动玩时游戏内改过分辨率,下次挂机会再次暂改并还原,行为闭环
- **2026-09-15 00:19 实弹回归通过**:伪造 1600 故障前前提下完整跑通一轮(游戏 8 分 11 秒,4/4 任务),BetterGI 日志零分辨率错误、窗口全程 2560×1440 未被顶回;注册表/桌面还原到位、无残留状态文件。当日领奖检查报「今日奖励已领取」属预期(前一天 20:02 已领,服务器日 04:00 才重置)

---

## 2026-09-14 · 双开事故修复:单实例锁(打包版与源码版互斥)

背景:用户凌晨设好 05:00 定时并启动打包版 exe,但当天上午 09:58 又自己跑了一轮——排查发现**源码版 `游戏助手Qt.pyw`(python 进程)从更早前就一直常驻**,它启动时缓存的还是旧设置「每天 09:58 定时」,到点照常弹倒计时并自动开跑;且该进程非管理员,March7th/MaaEnd 启动报 `WinError 740 请求的操作需要提升`,MaaEnd 的前置 Endfield.exe(游戏本体)被 explorer 代理拉起后主脚本启动失败,**游戏没人关**一直挂到下午。也就是说当时两个助手并存:打包版跑 05:00 那轮,源码版跑 09:58 那轮,各自为政。

### 改动

- **`ui_qt/app.py` 单实例锁**:`_single_instance_server()` 用 QLocalServer/QLocalSocket(命名管道)实现——新实例启动时先连接 `SINGLE_INSTANCE_KEY`:连得上说明已有实例(打包版或源码版),发 `show` 消息让旧实例把主窗口带到前台,然后自己退出;连不上则 `removeServer` 清理崩溃残留后 `listen` 成为唯一实例。主窗口侧 `newConnection → show_main_window()`。**打包版与源码版共用同一 key**,彻底杜绝双开抢鼠标/重复跑队列;`--smoke` 冒烟跳过锁,不干扰正在运行的正式实例
- 新增测试 `_single_instance_server` 两次获取(独立测试 key,不依赖本机是否有正式实例在跑);全量 **209 项通过**,重新打包部署

### 处置记录

- 结束了常驻的源码版 python 进程(其内存中的旧 09:58 定时不会再触发)
- 打包版 exe 当晨消失无崩溃事件(Event Log 近 6 小时无 Id 1000/1002),判断为被手动退出
- 当天 09:58 那轮由源码版引发:MAA/绝区零重复跑完(无害),原神两轮均报「未领取」待查(BetterGI 侧问题),终末地因非管理员启动失败

---

## 2026-09-14 · 整夜亮屏修复:运行期屏幕常亮 + 结束后无操作主动关屏 + MAA 兜底关模拟器

背景:05:00 定时一条龙 06:15 跑完后屏幕一直亮到用户起床,担心烧屏。

### 排查结论

- 电源计划「在此时间后关闭显示」= 300 秒(并非从不);
- `MuMuNxMain.exe`(模拟器)05:28 随 MAA 启动,MAA 自己退出但**模拟器一直没关**——模拟器持有「保持显示器点亮」请求,顶掉系统空闲关屏 → 屏幕从任务开始常亮到用户醒来。`powercfg /requests` 抓取时模拟器已被手动关掉(DISPLAY 显示"无";助手自身只持 SYSTEM 请求,从不持 DISPLAY,不是亮屏原因);PowerToys Awake 处于关闭状态,排除。

### 改动

- **`power_ctrl.py`**:新增 `hold_display`/`release_display`(ES_DISPLAY_REQUIRED,任务运行期保持屏幕常亮供脚本截屏)、`input_idle_seconds`(GetLastInputInfo,含模拟输入)、`turn_display_off`(广播 SC_MONITORPOWER,不依赖空闲关屏超时,任何键鼠输入即亮)。**注意 SetThreadExecutionState 是整值覆盖而非按位叠加**:系统保持/显示器保持两个计数器必须合并成一次调用(新增测试锁定该语义)
- **`ui_qt/run_controller.py`**:`begin_run` 持有显示器常亮;`_finish_run` 归还后,若 ≥300 秒无键鼠输入则主动关屏并写日志(人在电脑前不关)——即使模拟器等残留进程顶住空闲关屏也能关掉
- **`plugins/4_明日方舟.json`**:`game_processes` 填入 `MuMuPlayer.exe`/`MuMuNxMain.exe`/`MuMuVMMHeadless.exe`——helper 模式等 MAA 退出后由 runner 兜底击杀残留模拟器(根因消除;preflight 对其在跑仅警告,定时运行自动通过)
- `ui_qt/app.py` closeEvent 归还 display 计数;帮助页/设置页「显示器仍会正常关闭」文案改为实际情况(运行期常亮、结束后约 5 分钟无操作自动关屏)

### 测试

- 新增 4 项:显示器计数往返、系统+显示器标志合并语义(SetThreadExecutionState 返回旧值观测)、输入空闲秒数类型、关屏降级路径(真机不实际关屏)。全量 **208 项通过**;重新打包部署

---

## 2026-09-14 · Code Review 修复:定时设置接线缺失 / 运行线程兜底 / 分辨率恢复保护

背景:对 09-12/09-13 两天的 Qt UI + 电源/托盘改动做全面 review,发现 4 个确认 bug,全部修复并补回归测试。

### 修复

- **`ui_qt/settings_page.py`**:`_sched_time`(QTimeEdit)/`_sched_count`(QSpinBox)此前**没有连接任何信号**——界面上改"每天几点""倒计时秒数"不会写回 settings、不会重算下次触发,重开设置页还会被 refresh() 静默还原(测试只直接驱动 settings dict,没测控件接线,所以漏网)。现接上 `timeChanged`/`valueChanged` → `_on_sched_changed`(refresh 期间由 `_loading` 守卫,程序化 setTime/setValue 不写回)
- **`ui_qt/run_controller.py`**:`begin_run` 的 worker 线程原来只把 `runner.run_all` 放进 try/finally——若 `display_ctrl` 切换或 `Runner(...)` 构造抛异常,线程静默死亡、`__DONE__` 永不入队 → 主窗口永久卡「运行中」且防睡眠不归还。现整个函数体纳入 try/finally,**任何异常路径都保证恢复分辨率并入队 `__DONE__`**。另:已在目标分辨率时(apply_for_run 返回「当前已是 …,无需切换」)按普通日志输出,不再打误导性的「[警告]…(脚本可能无法运行)」
- **`display_ctrl.py`**:`apply_for_run` 遇到残留 state 且恢复失败时,原实现继续往下走会用「当前(错误)分辨率」覆盖 state 文件、或在已处于目标分辨率时 `_clear_state()` 直接清掉记录——「下次启动将重试」落空,原始分辨率永久丢失。现恢复失败时**保留原 state 不覆盖不清除**(本次切换照常进行,运行结束/下次启动仍会尝试恢复到原始分辨率)

### 加固

- `ui_qt/log_panel.py:_theme()` 改走 `theme.current()`,旧主题名(橙黑等)经 LEGACY_THEME_MAP 迁移,与全局主题一致
- `ui_qt/widgets.py SegmentedControl`:去掉 `clicked → changed` 连接,只留 `buttonToggled`——此前点一次触发两次 changed(保存+界面重建跑两遍);点已选中项现在静默
- `ui_qt/app.py`:托盘菜单挂父对象并留引用(`QMenu(self)` + `self._tray_menu`),防回收;`_sched_tick` 到点触发后立即 `_update_global_run_bar()`/`_update_tray()`,「跳过本次」后托盘「下次定时」不再停留旧值

### 测试

- 新增 3 项:`test_settings_schedule_controls_write_back`(设置页时间/倒计时改动写回 + `_sched_next` 重算,防接线再次脱落)、`test_apply_restore_failure_keeps_pending_on_noop/on_switch`(恢复失败时 state 文件不被清除/覆盖)
- 全量 **204 项通过**;`--smoke` 离屏冒烟通过

---

## 2026-09-13 · 系统托盘 + 关闭行为设置:点 X 默认最小化到托盘,防误关(设置项 close_to_tray)

背景:用户反馈两个问题——①常驻占用大不大(实测源码运行空闲 CPU ≈ 0.2% 单核、内存 ≈ 66MB,9 线程);②窗口形态太容易顺手点 X 关掉,而定时任务/挂机流程依赖助手常驻。方案:加系统托盘 + 「关闭主窗口时」设置。

### 改动

- **`ui_qt/app.py` 新增托盘**:`_build_tray()` 建 `QSystemTrayIcon`(图标 app.png)+ 右键菜单(显示主窗口/▶开始/■停止/下次定时时间(禁用态信息项)/退出);双击或单击图标唤出主窗口(`show_main_window`:最小化还原/隐藏重现/置顶激活);`_update_tray()` 在 `refresh_run_buttons`(每次状态变化)与 `schedule_resync` 里同步菜单可用态、下次定时文字、tooltip(空闲/运行中/下次定时)
- **关闭行为**:`closeEvent` 重构——`close_to_tray` 为 True(默认)时点 X = `event.ignore()+hide()`,首次弹一次托盘气泡提示;托盘菜单「退出」→ `_quit_from_tray()` 置 `_force_quit=True` 再 `close()`,走完整清理链(分辨率恢复/唤醒计时器取消/防睡眠归还/设置落盘)。运行中点 X(托盘模式)不弹确认(运行继续);真正退出且运行中仍弹「任务仍在运行」确认,取消则还原托盘语义(`_force_quit` 复位)
- **`_fire_scheduled`**:`not isVisible() or isMinimized()` 都 `showNormal()`——窗口藏在托盘时到点自动带回前台,倒计时确认框才看得见
- **`ui_qt/settings_page.py`** 外观区新增「关闭主窗口时」下拉(最小化到托盘[默认]/退出程序,`currentData` 存 bool);帮助页、使用说明.txt 补「托盘与后台运行(防误关)」说明
- Qt quitOnLastWindowClosed 默认行为下,`hide()` 后主窗口不算"最后窗口关闭",事件循环继续 → 标准托盘常驻模式

### 验证

- `run_tests.py` 201 项全过(新增 3 项:托盘创建/托盘隐藏替代退出/强制退出走完整清理);`--smoke` 冒烟通过
- 已重新打包 onedir 并 robocopy 部署到 `一键长草助手Qt\`

---

## 2026-09-13 · 定时任务 × 睡眠/锁屏:唤醒计时器 + 防自动睡眠 + 锁屏检测跳过(新模块 power_ctrl)

背景:用户指出睡眠(待机)/锁屏下定时任务不可用——睡眠时进程挂起、定时器根本不触发;锁屏时机器在跑、确认框也会弹,但游戏脚本要**截屏 + 模拟键鼠**,锁屏的安全桌面上做不到,且 Windows 没有正规接口自动解锁。锁屏无解,只能检测到就跳过并指引;睡眠可解,方案如下。

### 新增/改动

- **新模块 `power_ctrl.py`(模式同 display_ctrl,ctypes 不可用时全降级)**:
  - `arm_wake_timer(when)` / `cancel_wake_timer()`:SetWaitableTimer(fResume=TRUE) 把系统**唤醒计时器**指到下次定时时刻,睡眠/休眠中的电脑到点自动唤醒(与任务计划程序「唤醒计算机」同机制);设置前先 AdjustTokenPrivileges 启用 SeShutdownPrivilege。**前提**:电源计划「允许使用唤醒计时器」(台式机插电默认允许,笔记本电池常禁用)
  - `hold_awake()` / `release_awake()` / `awake_hold_count()`:SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED) 防自动睡眠,内部计数器可多处叠加(定时等待 + 任务运行),显示器不受影响照常关闭。**注意线程相关,须在长存线程(主线程)调用**
  - `is_session_locked()`:OpenInputDesktop 打不开输入桌面 = 锁屏/安全桌面
- **`schedule_core.py`**:新增 `schedule_keep_awake` 设置键(默认 True)与 `DEFAULT_KEEP_AWAKE`,`schedule_config` 归一化输出 `keep_awake`
- **`ui_qt/app.py` 定时任务接线**:`_apply_schedule_power(cfg)` 在 resync/到点后统一安排电源(启用→设唤醒计时器+按开关持有防睡眠,禁用→全部撤销;唤醒计时器设置失败写日志提示改用防睡眠);`_fire_scheduled` 到点先查 `is_session_locked()`,锁屏→跳过本次并写日志(含「保持不锁屏,显示器可以关」指引);closeEvent 撤销唤醒计时器与防睡眠
- **`ui_qt/run_controller.py`**:begin_run 时 `hold_awake()`、_finish_run 时 `release_awake()`——**任务运行期间系统不会空闲睡眠**(手动/定时都生效),与定时等待的持有叠加
- **`ui_qt/settings_page.py`** 定时任务区新增「等待定时期间阻止电脑自动睡眠」Switch + 分区描述补充睡眠/锁屏说明;帮助页、使用说明.txt 同步更新指引(不锁屏:别按 Win+L、别把屏幕保护设成恢复时显示登录屏幕)
- `build_exe_qt.bat` 语法检查补上 schedule_core/display_ctrl/power_ctrl

### 验证

- 真机(miniconda3,非管理员 shell):`arm_wake_timer(now+30min)` 返回成功、`cancel_wake_timer` 正常;`is_session_locked()` 正常返回;防睡眠计数器 hold/release 正确
- `run_tests.py` 198 项全过(新增 `tests/test_power_ctrl.py` 6 项 + schedule_core keep_awake 1 项)
- `--smoke` 离屏冒烟通过;已按新 onedir 流程重新打包并 robocopy 部署到 `一键长草助手Qt\`(_internal 内含 ffi*.dll);删除了根目录遗留的旧版单文件 `一键长草助手Qt.exe`(onedir 模式下已不可用)

---

## 2026-09-12 · 向导收起式卡片 + 真实游戏图标 + 帮助页排版化

用户反馈三点:①主页头像要真实游戏图标;②帮助页纯文字不美观;③部署向导每项太挤、字糊在一起,应极简+可展开详情。

### 部署向导(wizard_page.py 重构展示层,逻辑零改动)

- 每款游戏从「标题+检查项+按钮全堆一张卡」改为**收起式卡片**:头部一行 = 游戏图标 + 名称(展示字体) + 状态徽标(就绪/待配置/待设置路径/未导入) + 展开箭头,行高按内容比例留足呼吸;点击头部展开/收起详情(检查项/一键配置等按钮/结果回显)
- 检查项的说明文字从同行挤排改为**缩进独立一行**,不再糊在一起
- 会话内记忆展开状态;导入/一键配置/重新检测/浏览完成后**自动展开**对应卡片让用户看到结果;未导入的卡默认展开(导入按钮可见)
- `_panel_card` 内边距/间距对齐设置页分区卡(16/14/8)

### 真实游戏图标

- 新增 `widgets.exe_icon(path)`:QFileIconProvider 读助手 exe 内嵌图标(MAA/BetterGI/March7th 等图标自带游戏识别度),进程内缓存,失败回退首字色块
- 主页队列行与向导卡片统一接入;不联网、不把版权图片放进仓库/exe

### 帮助页(help_page.py 重写)

- 纯文字墙改为 **HTML 富文本排版**:森林绿章节标题、缩进列表、路径/命令等宽、官方链接可点击(setOpenExternalLinks),内容与旧版逐条对齐
- 主题切换由 refresh() 重刷(配色/字体/链接色全部随主题)

### 验证

- `run_tests.py` 198 项全过;离屏渲染核查:向导收起态(紧凑行+徽标+箭头)、帮助页深浅双主题、主页头像回退链

---

## 2026-09-12 · UI 精致度打磨:内置 Space Grotesk + 富行头像 + 自适应分栏 + 修主题切换残留

背景:用户反馈落地版「不够优雅美观」;拷问式访谈确认方向——保留技术极简基因,把执行工艺拉满(不改设计语言,不推倒重来)。

### 字体

- 内置 Space Grotesk 三个字重(OFL 协议,assets/fonts 共约 350KB,Qt spec 已加入 datas 随 exe 分发,附 OFL.txt)
- 启动时 `theme.load_bundled_fonts()` 加载;新增 `theme.font_display()`(families 回退链:Space Grotesk → 用户字体)——序号 01-06、SERIAL RUNNER、RUN LOG、游戏名里的拉丁/数字获得几何字体气质,中文零影响
- 应用位置:侧栏导航/副标题、页面标题、运行中枢大字与主 CTA、行序号与游戏名、设置分区标题、RUN LOG 标签(带字距)

### 主页

- **富行**:每行加 34px 游戏首字色块头像(按游戏名哈希从 8 色低饱和色板取色,同名恒定),行高加大,视觉识别度显著提升
- **分栏自适应**:首次打开(无 home_log_ratio 记录)时队列区按内容高度分配、日志占剩余大头,中部大空白消失;拖动后仍按旧逻辑记忆占比
- 主卡加极轻投影(blur 14 / y2 / α38)拉开层次;主 CTA 加大(48px 高、展示字体)
- 修:徽标行容器背景在主卡上形成灰带(WA_StyledBackground 透明底)

### 修主题切换残留

- 根因:设置分区卡、帮助页文本框等控件的内联配色在页面构造时写死,切主题后不刷新
- 修复:设置页 `_styled_sections` 在 refresh() 重刷分区卡描边/底色/描述色;帮助页新增 refresh();`go()` 对 help 也调 refresh
- 离屏验证:深→浅切换后设置页全部卡片正确变浅色,无残留

### 验证

- `run_tests.py` 190 项全过;深/浅双主题 + 切换序列离屏渲染核查通过

---

## 2026-09-12 · 移除主页日志工具栏「目录 / 导入」按钮

背景：「历史」按天回顾上线后，用户要求去掉与之重叠的「目录 / 导入」入口。

- 工具栏现为：跟随最新 / 复制 / 清空 / 导出 / **历史** / 专注
- 「打开日志目录」保留在两处：历史对话框底部按钮、设置页「打开日志目录」；`_import_log` 方法删除（其编码回退/截断逻辑已抽为 `_read_log_text`/`_cap_view_lines` 供历史复用）；`QFileDialog` 导入保留（「导出」的保存对话框仍在用）
- 验证：offscreen 实例化断言工具栏按钮列表，190 项测试通过

---

## 2026-09-12 · Qt 版新增「历史」：软件内按天回顾运行日志

背景：用户反馈 Qt 版重新打开软件后无法在软件内查看某一天的日志——此前只有「导入」（手动在文件对话框里找 md 文件），没有按天浏览的入口。

### 实现

- `log_saver.py` 新增纯函数：
  - `list_log_days(log_dir)`：列出 logs 目录的 YYYY-MM-DD.md，按日期倒序
  - `split_run_records(md_text)`：把一天的 md 按「## 运行记录」标题 + 「---」分隔线拆成 [(标题, 记录全文), ...]，文件头不混入
- `ui_qt/log_panel.py` 工具栏在「导入」后新增**「历史」**按钮，对话框为日期列表（新→旧）+ 当天运行记录列表两栏：
  - 双击记录 / 「查看选中」→ 在现有日志查看器中打开该次运行（标题为「日期 · 第 N 次 · 起止 · 结果」）
  - 双击日期 / 「查看全天」→ 打开当天完整 md
  - 「打开日志目录」直达 logs 文件夹；超大文本沿用 20000 行截断标注
- `_import_log` 的编码回退读取与 20000 行截断抽取为 `_read_log_text` / `_cap_view_lines` 复用；导入对话框默认目录改为 logs
- 旧 tkinter 版暂不加此功能（已由 Qt 版取代，工具栏原有「导入/目录」仍可用）

### 测试

- 新增 `tests/test_log_history.py` 7 项（按天列出过滤与倒序、记录拆分/分隔线/文件头/末条无分隔线/无记录）；全套 **190 项通过**

---

## 2026-09-12 · UI 重设计落地:双主题 + 运行中枢主卡 + 行式队列 + 设置页分区卡片

背景:按 Superdesign 画布确认的方案(技术极简风:平面无阴影、发丝线、2px 圆角、森林绿主色)重做主页与设置页;运行逻辑(串行队列/并行/拖拽排序/开关/定时/日志)全部保留,只换皮与信息架构。

### 主题(theme.py 重写)

- 双模式:「纸上工作台」(浅色,新默认)与「夜间游戏台」(深色);旧四款(橙黑/绝区零/英伦/极简)经 LEGACY_THEME_MAP 读取时自动迁移,settings.json 无需改写
- 取主题统一走 `theme.current(settings)`;新增 `mono_font()`(Consolas,用于序号/路径/技术标签)
- 全局 QSS 重写:按钮分 accent(实底)/danger(描边)/ghost/seg(分段选中)/nav/anchor;危险按钮从实底红改为红描边
- 新增 `ui_qt/widgets.py`:Switch 拨动开关、CornerCard 四角角标卡、SegBar 分段进度条(当前段金色呼吸)、SegmentedControl 分段单选、pill() 状态徽标

### 主页(home_page.py 重写)

- 新增「运行中枢」主卡:状态大字(就绪/运行中 N/M·当前任务/本轮结束)+ 徽标行(N 就绪/N 待办/N 路径无效/下次定时/非管理员,替代原状态条)+ 主 CTA「▶ 开始今日挂机」+ 分段进度条(每段=一个任务);controller.state_changed 直连主卡
- 全局运行条在主页隐藏(主卡接管),其余页面照旧显示,任意页面仍可开始/停止
- 队列改为单卡内行式列表(发丝线分行):≡手柄 + mono 序号 + 名称 + 状态徽标 + ⇉并行徽标(即点即切)+ 等宽路径(中段省略)+ 拨动开关 + ▲▼/编辑/✕;拖拽排序语义不变
- 日志面板改为终端风控制台:深色卡恒定(明暗主题一致),头部 RUN LOG 标签 + 自动保存说明 + 跟随/复制/清空/导出/目录/导入/专注(功能照旧)

### 设置页(settings_page.py 重写)

- 左侧锚点导航(01-06,滚动联动高亮)+ 右侧分区卡片;外观/字体/助手路径/日志/运行时分辨率/定时任务
- 外观=双模式预览卡(迷你色块预览+「使用中」徽标);字体=下拉+字号分段选择;日志保留=分段选择;定时任务=拨动开关+「下次运行 MM-DD HH:MM」实时徽标
- 全部设置键/写回时机与旧版一致(即时保存、schedule_resync、保留策略即时清理)

### 验证

- `run_tests.py` 184 项全过(含 test_ui_qt 离屏冒烟);`main(--smoke)` 六页切换+灌日志正常
- 其余页面(add/edit/wizard/help/dialogs)仅迁移主题取值,布局未动,自动继承新配色
- 真机+离屏双主题渲染核查,修掉两处行内布局问题:①名称列 `QSizePolicy.Ignored` 在布局流中按 0 宽处理,与状态徽标重叠(改 Preferred+stretch);②状态/并行徽标被垂直拉伸成整行色带(加 AlignVCenter 保持内容高度)

---

## 2026-09-12 · Qt 版完整入库:旧版 UI 的最后版本(标签 v1.2.0-qt-oldui)

背景:Qt 版此前一直在工作区未入库。在启动主页/设置页 UI 重设计之前,把当前旧版 UI 的完整 Qt 实现提交并打标签,作为重设计前的基线;此标签之后的改动即新 UI 迭代。

### 入库内容

- `ui_qt/` 页面包全部入库(app/home/settings/add/edit/wizard/help/log_panel/run_controller/theme/core_glue/dialogs)
- `schedule_core.py`(每日定时,Qt 版专用)+ `display_ctrl.py`(运行时分辨率切换)+ 对应三份新测试
- `游戏助手Qt.pyw` 入口、`一键长草助手Qt.spec` 打包规格、`build_exe_qt.bat` 打包脚本
- `.gitignore` 补 `一键长草助手Qt.exe`(与 tkinter 版 exe 同例,打包产物不入库)
- AI_HANDOFF / 使用说明 / CHANGELOG 同步(含ffi.dll 打包修复、分辨率切换两节)

### 验证

- `run_tests.py` 184 项全过

---

## 2026-09-12 · 修复打包 exe 启动崩溃:conda 打包缺 ffi.dll 导致 _ctypes 加载失败

背景:exe 启动即崩「ImportError: DLL load failed while importing _ctypes: 找不到指定的模块」。根因:miniconda 的 `_ctypes.pyd` 动态链接 `%PREFIX%\Library\bin\ffi.dll`,PyInstaller 分析不到这层依赖、没打进包。此前一直未暴露,是因为 runner_core 等处的 `import ctypes` 全部 try/except 静默降级(exe 里管理员检测/快速进程快照其实一直在走降级路径);display_ctrl.py 新增后顶层硬 `import ctypes`,才把整个启动炸了。旧 tkinter 版 spec 早已手动收过 `ffi.dll`(conda_dlls 列表里就有),Qt 版 spec 漏了同样的处理。

### 修复

- `一键长草助手Qt.spec`:glob `sys.prefix\Library\bin\ffi*.dll` 显式加入 binaries;换非 conda 环境打包时 glob 为空、无副作用
- `display_ctrl.py` 加固:`import ctypes` 改 try/except 降级(ctypes 不可用时 `_DevModeW`/`_user32` 不定义,`set_resolution` 等返回安全失败值)——坏环境只损失分辨率切换功能,不再拖垮整个程序启动;正常环境行为完全不变
- tkinter 版 spec 原本已含 `ffi.dll`,无需改动

### 验证

- 源环境(miniconda3)`import ctypes` 正常;display_ctrl 正常路径 `current_resolution()` 读到真实分辨率,模拟 ctypes 不可用的降级路径(supported_modes=[]、set_resolution 返回失败元组)全部安全
- `run_tests.py` 184 项全过;重新打包后 `archive_viewer -l` 确认 `_ctypes.pyd` 与 `ffi.dll` 均在 onefile exe 内,根因消除
- 注:exe 清单要求管理员(UAC),宿主 shell 非管理员无法命令行拉起自检,最终请双击 exe 确认能正常进主界面

---

## 2026-09-12 · 新功能：运行时自动切换分辨率（适配仅支持 16:9 的开源脚本）

背景：用户屏幕 2560×1600（16:10），MAA/BetterGI/三月七助手/一条龙等开源脚本普遍只适配 16:9（1080P/2K），在此分辨率下脚本运行失败。实测该机屏幕同时支持 1920×1080 与 2560×1440（均 165Hz）。

### 方案

- 新增逻辑模块 `display_ctrl.py`（无 UI 依赖）：`current_resolution()`（**双偏移容错解析**：本机 GameViewer 间接显示驱动经 CDD 路径返回的 DEVMODE 缓冲自 dmLogPixels 起整体 +8 字节（dmSize=188，标准 212），宽/高真实位于 172/176 而非标准 164/168，故标准偏移优先、+8 兜底、再回退 GetSystemMetrics）、`set_resolution()`（**优先用驱动返回的原样缓冲改宽高**——找到当前分辨率所在偏移组，只改那一组 + dmFields，其余字节不动；实测标准输入会被拒 BADMODE=-2，此法可行。切换后复核 current_resolution 确认生效）、`apply_for_run()`/`restore_if_needed()`（原始分辨率落盘 `display_state.json`，崩溃后下次启动自动恢复；恢复失败保留文件重试）
- Qt 接线：`run_controller.py` 开跑前按 `settings["run_resolution"]` 切换、finally 恢复（含停止/异常）；`app.py` 启动崩溃恢复、运行中关窗兜底恢复、未开启自动切换且当前非 16:9 时开始前弹提示（定时触发走日志不弹窗）；`settings_page.py` 新增「运行时分辨率」（不切换/1920×1080/2560×1440，默认不切换）
- tkinter 版最小接线（同一 settings 键，行为对齐）：`_finish_preflight` worker 切换/finally 恢复、`App.__init__` 启动恢复、`start_run` 预警；无 UI 设置项

### 验证

- `tests/test_display_ctrl.py` 14 项（假 user32：标准/偏移解析、偏移定位、状态文件往返、已是目标 no-op、不支持不落盘、恢复失败保留重试、先恢复再切换）
- 真机端到端：2560×1600 → apply 1920×1080（实测生效）→ restore → 2560×1600，状态文件清除
- 全量回归 184 项测试通过；`--smoke` 通过；tkinter 版编译通过

---

## 2026-09-12 · 定时任务:每天到点弹倒计时确认框,确认/归零开跑、跳过则放弃本次(Qt 版)

背景:用户希望每天固定时间自动跑串行队列,但怕挂机时突然开跑抢鼠标——到点先弹**倒计时确认框**:点「立即运行」或等倒计时归零 → 开跑;点「跳过」(或 Esc) → 本次不运行,明天同一时刻再问。对应 TODO P2-1,采用**应用内每日定时**(非 Windows 任务计划程序),前提是助手保持开启(可最小化)。

### 新增/改动

- **新模块 `schedule_core.py`(纯逻辑,与 UI 解耦)**:`parse_hhmm` 时刻解析、`next_daily_occurrence(t, now)` 下次触发时刻(今天的时刻已过→明天;恰好等于 now 视为已过,避免保存设置瞬间秒级重合立刻弹窗)、`countdown_bounds` 秒数夹取(10~600)、`schedule_config` 读取归一化配置。设置键:`schedule_enabled` / `schedule_time`("HH:MM",默认 04:00)/ `schedule_countdown_sec`(默认 60)
- **`ui_qt/dialogs.py` 新增 `ScheduleCountdownDialog`**:模态确认框,显示定时时刻 + 将运行的游戏列表 + 大字倒计时;内部 1s QTimer 归零自动 accept;「跳过本次」/Esc → reject
- **`ui_qt/app.py` 主窗口接入**:`MainWindow.__init__` 起 1s `_sched_timer` 轮询 `_sched_tick`;到点先推进 `_sched_next` 到明天(确认框打开期间不重复触发)再 `_fire_scheduled`;弹框前若最小化则 `showNormal`+`activateWindow`;**忙碌/无勾选任务/确认框异常 → 本次自动跳过并写日志**。运行条空闲态显示「下次定时 MM-DD HH:MM」
- **定时触发的前检查语义**:`start_run(scheduled=False)` 新增形参;`_on_preflight_done` 中定时触发的 warn 级警告(非管理员/进程占用等)**不弹窗询问,写日志自动通过**(否则挂机人不在会被 QMessageBox 卡死);error 级仍然阻断弹窗。开始按钮 connect 改 lambda,避免 `clicked(bool)` 的 checked 落进 `scheduled` 形参
- **`ui_qt/settings_page.py` 设置页新增「定时任务」区**:启用开关 + QTimeEdit(HH:mm) + 倒计时秒数 QSpinBox,任一变化写回 settings 并 `main.schedule_resync()` 重算
- 帮助页补「定时任务」说明段

### 验证

- 全量 `run_tests.py` 170 项通过(新增 `tests/test_schedule_core.py` 13 项纯逻辑 + `test_ui_qt.py` 9 项离屏:resync/tick 推进/到点三分支/确认框归零 accept 与 reject;测试注入假插件列表、关窗前还原内存 settings 不写回真实 settings.json)
- 离屏端到端 ×2(临时脚本,已删):真实 1s 调度器 → 真实倒计时框 ①归零自动 accept → `start_run(scheduled=True)` ②模拟点「跳过」→ 不开跑、`_sched_next` 推进到明天
- `--smoke` 冒烟通过;tkinter 版(游戏助手.pyw)未加此功能,仅 Qt 版提供

---

## 2026-09-12 · 界面移植 PySide6:新增 ui_qt/ 包与 Qt 版入口(tkinter 版保留)

背景:tkinter 版在 150% DPI 下窗口缩放仅 3.6fps(Tk 软件布局+GDI 渲染的结构性上限,见上一节),决定按社区主流路线迁移 Qt。**逻辑层(runner_core/ui_helpers/log_watcher/log_saver/preset_*/quick_fill/preflight/assistant_setup)零改动**,新旧版本共用 settings.json、plugins/*.json、logs/,tkinter 版完整保留可回退。

### 新增文件

- `ui_qt/` 包:`app.py`(MainWindow 外壳:侧栏导航/全局运行条/页面栈/窗口几何持久化/管理员状态/深色标题栏/AppUserModelID)、`run_controller.py`(Runner+preflight 守护线程,队列→Qt 信号,QTimer 33ms 排水,md 自动保存含 5 万行缓冲与 partial 语义)、`theme.py`(4 套主题→QSS、字号档)、`core_glue.py`(设置/插件读写、log_tag_for)、`home_page.py`(卡片列表:拖拽排序/启用/并行/▲▼/状态条/专注模式)、`log_panel.py`(QPlainTextEdit **maximumBlockCount(600)** 内置行数上限、级别着色、跟随、导入查看器)、`add_page.py`、`edit_page.py`、`wizard_page.py`、`settings_page.py`、`help_page.py`、`dialogs.py`(粘贴填充)、`PORTING.md`(契约)、`PARITY.md`(对等性清单)
- 入口 `游戏助手Qt.pyw`;打包 `一键长草助手Qt.spec` + `build_exe_qt.bat`(排除 tkinter/PIL);测试 `tests/test_ui_qt.py`(离屏冒烟:主窗口构建/六页切换/日志 600 行上限)

### 执行方式与验证

- 3 个并行 Agent 按文件分工实现(A:外壳+运行链路,B:主页+日志,C:页面+对话框),主 Agent 出契约文档与桩骨架统一签名;Agent 间零交叉编辑,逻辑层与旧版零接触
- 集成验证:全量 py_compile;`--smoke` 离屏冒烟;`run_tests.py` 148 项逻辑测试全过;tests/test_ui_qt 4 项全过;A 的 11 项运行链路自测(preflight 确认流/停止语义/并行事件/md 自动保存/partial/几何持久化)、B 的拖拽排序与跟随自测、C 的页面与线程信号自测全过
- **性能实测(与 tkinter 相同方法学:1 万行日志、全速连续缩放)**:tkinter 修复前 2.0fps → 修复后 3.6fps → **Qt 版 19.0fps(52.7ms/次),提升 5.3 倍**;真实拖拽中 Qt 还会合并中间状态,观感更顺
- 页面写运行日志统一走 `MainWindow.append_log()`(先入 LogStore 再上屏,导出/复制同源)

### 有意差异(相对 tkinter 版)

- 全局字体经 `app.setFont` 而非 QSS(Qt 中 QSS 字体会覆盖各处 setFont)
- 主题/字号切换不重建窗口(重刷 QSS+字体+日志重着色);add/edit 为复用页(open_for 重填)
- 运行条新增用时显示与运行中关闭确认;拖拽排序放宽为整卡可拖(按钮区除外)

---

## 2026-09-12 · 窗口缩放卡顿根治：日志字体回退链 + 界面日志截断 + 画布同步节流

背景：用户反馈拉伸窗口时 UI 明显卡顿。经端到端基准（加载真实程序模拟逐像素缩放、cProfile、组件二分、同轮交错对照）定位，**不是**此前怀疑的 Text 全量重折行（行数 600 与 1 万同耗），而是三个因素叠加。

### 根因（按贡献排序）

1. **日志 Text 用 Consolas 字体（无中文字形）**：每个中文字符走 GDI font-linking 回退链测量/渲染，实测同样 1 万行中文日志，Consolas 体系 ~450ms/步 vs 原生中文字体 ~110ms/步（150% DPI）。只要日志区有中文内容就有此项开销，与行数基本无关。
2. **高 DPI（tk scaling=2.0）下 CJK 文本渲染偏慢**：卡片、状态条等全部控件的逐帧重排是固定大项，无法从回调层优化。
3. **主页/编辑页/首次运行页的 Canvas 内嵌宽度逐像素同步**：每个 Configure 事件 `itemconfig` 强制全部卡片/表单控件重排（实测 ~50ms/步）。

### 修复（游戏助手.pyw）

- **日志 Text 字体 Consolas → `_FAMILY`（原生中文字体）**，同类的粘贴填充编辑器、导入日志查看窗口一并修改（`_show_log_viewer`）。注释注明原因防回归。**这是主要收益**
- 新增 `LOG_VIEW_LINES=600`：界面 Text 只保留最近 600 行（`_render_log_store` 只插尾部、`_insert_log_batch` 插入后裁头），完整 1 万行仍在 LogStore，导出/复制/自动保存（5 万行 `_run_log_buffer`）不受影响。**注意：裁剪必须在 `state="normal"` 下做，disabled 的 `delete()` 静默无效**（调试时踩过）
- 新增 `_throttle(attr, ms, func)` 通用节流（至多每 80ms 执行一次、停止后补一次）：主页 `_on_list_canvas_configure` 合并为 `_apply_card_layout`（内嵌宽度 + 卡片省略号一次做）；编辑页/首次运行页内嵌宽度同步走 `_sync_canvas_inner`。拖拽中内容仍以 ~12 次/秒跟随
- 移除 `_sync_card_wraplength` 的 after_idle 自调度（`_wrap_sync_job`），统一走 `_throttle`

### 验证

- 同步基准（每步 geometry+update，40 步×2 轮，同轮交错）：等效改前 ~451-509ms/步 → 修复后 ~293-303ms/步（**1.55-1.65x**）；真实拖拽为 60-120Hz 事件流，节流将卡片重排从每秒 60-120 次压到至多 12 次，实际体感增益更大
- 界面日志自检：LogStore=10000 行时界面 Text 恰为 600 行、跟随底部正常
- `python -m py_compile` 通过；`run_tests.py` 144 项全过

---

## 2026-09-12 · 日志模块加固：保存缓冲 / 轮转守卫 / 读取上限 / 尾部解码

背景：日志模块全面审查（log_watcher / log_saver / runner_core 日志链路 / 界面日志区）后修复 4 个问题。核心链路（线程队列、增量读取、编码兜底、原子落盘、并行线程安全）审查确认健壮，本次均为防御性加固。

### 1. 自动保存的 md 不再静默截断（游戏助手.pyw）

- 旧行为：`_save_run_log`/`_export_log` 直接取界面 LogStore（1 万行上限，超出丢最旧），md 无任何标注；脚本刷屏时最早的游戏失败证据恰会缺失；运行中点「清空日志」还会把前半段从 md 里抹掉
- 新增**保存专用缓冲** `_run_log_buffer`（上限 `RUN_LOG_BUFFER_MAX=50000` 行），与界面显示分离：md 取自缓冲，运行中清空只清界面不清缓冲；超限时 md 头部注入「⚠ 本次运行日志共约 N 行，较早的 M 行已省略」
- md 标题修正：有任务未完成的一轮不再标「全部完成」，改用新增的 `partial → 部分未完成` 标签（log_saver `_RESULT_LABELS`）

### 2. 日志轮转跟随守卫（log_watcher.py）

- 旧风险：`poll()` 按 mtime 取 glob 里最新文件并从头读——运行中若有**旧**日志被外部触碰（其他实例/编辑器/同步盘），watcher 会切过去把整份旧日志当成本次新增行，旧关键词混入证据造成误判
- 新增 `_should_follow()`：只跟随创建时间（getctime）晚于本次 `start()` 时刻（容差 2 秒）的文件；当前文件已不存在时强制跟随避免监控中断

### 3. 单次 poll 读取上限（log_watcher.py）

- `f.read()` 加 `MAX_POLL_READ=8MB` 上限、`_offset` 按实际读入量推进：脚本异常倾泻超大日志时分批消化，不再有内存峰值

### 4. 尾部残留字节按配置编码容错解码（log_watcher.py）

- `_flush_tail` 原硬编码 utf-8 replace；新增 `_decode_lossy()` 按 `_encodings()` 顺序解码。实际影响极小（流末残留必是不完整多字节序列），属正确性修正

### 5. 监控提示语与跟随可见性（runner_core.py）

- glob 监控的初始提示加「（脚本新建日志时会自动跟随）」注（启动前探测到的多半是前一天的文件，纯显示问题但易误解）
- 游戏模式确认游戏已启动后，若监控已切换文件则输出「[日志] 已跟随到脚本日志：路径」；导入日志查看器对超大文件只展示最后 2 万行并标注

### 测试

- `tests/test_log_watcher.py` 新增 5 项：跟随守卫（旧 ctime 拒绝/新 ctime 跟随/当前文件消失强制跟随）、旧文件被触碰不误读、新会话文件正常跟随、读取上限分批消化、`_decode_lossy`；全套 **144 项通过**

---

## 2026-09-12 · 修复：明日方舟检测项误报（MAA v6 新格式 gui.new.json）

背景：用户反馈向导里明日方舟一键配置出现「已配置模拟器连接（ADB 路径）」报警。排查结论：**误报**。本机 MAA 已从 v5 原地自更新到 v6.17.5（目录名仍是 MAA-v5.16.8），v6 把配置从 `gui.json`（点号键扁平、值为字符串）整体迁移到 `gui.new.json`（`Configurations.<名>.Gui` 嵌套：`StartUpSettings.RunDirectly/StartEmulator` 布尔、`PostActions` 为 `"ExitEmulator, ExitSelf"` 字符串、连接在 `ConnectSettings.AdbPath`），而 handler 只读旧文件。此前「MAA 配置被重置、串行已断」的判断**有误**——设置是迁移而非丢失，本机新格式里连接/启动/收尾全齐。

方案：`_setup_maa` 拆为双格式——`gui.new.json` 存在且可解析时走 `_maa_setup_new`（写 `RunDirectly=True`、`StartEmulator=True` 布尔，`PostActions` 补成含 `ExitEmulator`+`ExitSelf` 的字符串，ADB 自检读 `ConnectSettings.AdbPath`）；解析失败或文件不存在回退 `_maa_setup_old`（原 gui.json 逻辑不动）。备份/还原、dry-run 语义不变。

- `tests/test_assistant_setup.py` 新增 `TestMaaNewFormat` 6 项（新格式写入/幂等/dry-run 不落盘/新文件优先且不动旧文件/坏新文件回退旧格式/ADB 缺失报警），全套 139 项通过
- 注：本次修复前误写入旧 gui.json 的三个点号键无害保留（旧版回滚场景仍有效）；本机 MAA 无需任何人工操作

---

## 2026-09-12 · 新功能：部署向导 2.0 + 助手配置一键写入（面向零基础分发）

背景：exe 虽已可直接双击，但用户拿到的 90% 门槛在「安装并配置 4-5 个第三方助手」——March7th 要改 config.yaml、MAA 要勾三个开关、MaaEnd 要在任务队列末尾加收尾任务、BetterGI 要设一条龙结束操作。小白无法独立完成。目标：exe 发给零基础用户后，不碰任何配置文件、不敲任何命令即可用起来。用户决策：只发 exe+说明（不做整合包）；允许自动写入第三方配置（备份可还原）；先支持当前 5 款。

### 1. 新模块 assistant_setup.py

- 每个 preset_id 一个 handler（`HANDLERS`），统一接口 `handler(plugin, dry_run)`：
  - `m7a_main`：行级替换 `config.yaml` 顶层键 `after_finish: Exit`、`pause_after_success: false`（`_patch_flat_yaml` 保留行内注释、缺键追加、UTF-8/GBK 自适应、保留换行符风格）
  - `bettergi_onedragon`：`User\OneDragon\*.json`（取 mtime 最新）写 `CompletionAction="关闭游戏和软件"`
  - `maa_gui`：`config\gui.json` 在 `Configurations.<Current>` 下写 `Start.RunDirectly="True"`、`Start.OpenEmulatorAfterLaunch="True"`、`MainFunction.PostActions="12"`（键名经本机 `gui.json.old` 全量历史键验证；发现本机 gui.json 曾被重置丢失三键，本次已实际写回并留有备份）
  - `maaend_gui`：`config\mxu-MaaEnd.json` 选取 `savedDevice.connectedProgramPath` 含 Endfield.exe 的实例，任务队列末尾缺则补两个 `__MXU_KILLPROC__`（杀 Endfield.exe；SELF=true 退出 MaaEnd，保持收尾在最后）
  - `onedragon`：`config\one_dragon.yml` 顶层键 `after_done: 关闭游戏`
- 通用机制：写入前备份到 `<数据目录>\backup\config\<preset_id>\<时间戳>\`（manifest.json 记录原路径，`restore_backup` 整体还原）；文件缺失/解析失败**绝不盲写**，返回 `_manual_result`（ok=False + 人工指引）
- 对外入口仅 `apply_for_plugin`（写盘）/ `verify_for_plugin`（恒 dry-run，并把「无法自动配置」转成未完成检查项）/ `list_backups` / `restore_backup` / `SUPPORTED_PRESET_IDS`；未知预设回退用插件 `setup_checklist` 渲染
- 检查项语义：dry-run 只报「本来就是对的」；apply 写入成功后可写项恒 ✓（写失败已提前中止）

### 2. 游戏助手.pyw —— 部署向导 2.0

- `build_first_run` 整体重做：就绪进度总览（已导入 n 款中 ✓m 款就绪）→「助手安装根目录」可选设置 → **每款 catalog 游戏一张卡片**（状态徽标 ✓就绪/待配置/待设置路径/未导入；检查项逐条绿勾黄标；动作按钮：导入此游戏并检测路径 / 一键配置 / 重新检测 / 浏览 / 编辑 / 还原备份 / 官方下载）；一键配置结果就地回显（已自动写入 / 还需人工 / 错误）
- 侧栏新增「★ 部署向导」常驻导航项（老用户随时可进，不再只限首次启动）
- 新增 `_wizard_*` 方法族：卡片渲染、`_wizard_import_game`（单游戏导入+探测失败转手动浏览）、`_wizard_apply_setup`、`_wizard_rescan`（后台线程走 `ui_queue` 新事件 `wizard_scan` → `_wizard_apply_scan`）、`_wizard_browse`、`_wizard_restore`、根目录选择（向导版跳 first_run、设置页版 `_settings_pick_root` 留在设置页）
- 设置页新增「助手安装根目录」区块（只读展示 + 修改/清除）
- `_first_run_render_check` / `_first_run_step_box` 删除（被向导 2.0 取代）；`_first_run_import`（一键导入常用四套）保留在向导底栏

### 3. preset_resolver.py —— 助手根目录 + 全固定盘符

- 新增 `get_assistants_root(settings)`、`fixed_drives()`（`GetLogicalDrives + GetDriveTypeW==DRIVE_FIXED` 枚举，异常回退 C/D/E 探测）
- `narrow_search_roots(base_dir, settings=None)` / `default_search_roots(base_dir, settings=None)`：assistants_root 排首位、base_dir 可为 None；`_max_depth_for_root` 用正则判定任意盘符根（深度 2），自定义根目录深扫（5）
- `resolve_launcher` / `resolve_all_candidates` 的默认搜索根改为按 settings 构建（不再硬编码 `E:\ D:\`）；调用方（preset_catalog、pyw 添加页/向导）全部传入 settings

### 4. 文档与打包

- 使用说明.txt 零基础重写：开头「三步上手」、一键配置说明、终末地下载链接、备份还原与杀软 FAQ；同步 dist
- `build_exe.bat`：Python 探测改为 `%USERPROFILE%\miniconda3` → `where python`（去掉用户名硬编码）；py_compile 清单补新模块
- 新增 `tests/test_assistant_setup.py`（22 项：五款 handler 写入/幂等/dry-run 不落盘/坏 JSON 中止/备份还原/未知预设回退）；`test_preset_resolver.py` 补助手根目录 5 项；全套 **133 项通过**；GUI 冒烟（5 页面构建）通过；exe 已重新打包并同步根目录

---

## 2026-09-12 · 新功能：并行运行（模拟器类任务不再排队）

背景：明日方舟（MAA）跑在安卓模拟器里，操作走 ADB、**不占用真实鼠标**；而原神／绝区零／崩铁等脚本会模拟真实键鼠。串行队列把 MAA 也排在队尾依次跑，浪费了"能同时跑"的机会。用户希望：勾选了「并行」的任务（如 MAA）在点开始时立即与串行任务同时跑，其余任务照旧排队。

方案：插件新增 `parallel` 布尔字段（编辑页复选框「⇉ 并行运行」）；`Runner.run_all` 把队列分成并行组 + 串行组——并行组在队列开始时用独立线程同时启动（组内错峰 `PARALLEL_STAGGER_SEC=3` 秒），主线程照旧串行跑串行组，**两者全部结束后**才输出每日汇总并结束本轮。

### 1. runner_core.py

- 新增常量 `PARALLEL_STAGGER_SEC = 3.0` 与 `split_queue(plugins) -> (parallel_list, serial_list)`
- `run_all` 重构：并行任务各起一个 daemon 线程跑 `_run_one(..., parallel=True)`；串行循环结束后 `join` 全部并行线程再汇总；停止时并行线程靠现有 `_stopped()` 检查自行退出并 taskkill 收尾
- `_run_one` 拆出 `_run_one_body`；并行任务日志头为 `⇉ [并行] 名字`，该任务所有日志行带 `[名字]` 前缀（`threading.local` 存前缀，多任务日志交错可分辨），事件带 `parallel=True`（index=0，不占进度位）
- `task_status` 改由 `_log_task_final` 写入线程本地 `final_status` 经 `out` 参数回传，不再读共享的 `_last_task_status`（并行下有竞态）；属性仍保留写入以兼容旧调用
- `DailyDoneState` 加 `threading.Lock`（并行线程并发 mark_done 时保护 tmp+replace 写盘）

### 2. 游戏助手.pyw

- `load_plugins` 一次性迁移：`preset_id == "maa_gui"` 且无 `parallel` 字段的老插件自动补 `parallel: true` 写回（幂等）
- 编辑页：显示名称下方新增复选框「⇉ 并行运行（与其它任务同时启动）」+ 灰字说明；`_save_edit` 存 `p["parallel"]`
- **主页卡片「⇉」快捷开关**：每行右侧 ▲▼ 前新增「⇉」按钮，点一下直接切换该任务的并行并保存（`toggle_parallel` 仿照 `toggle` 就地刷新按钮配色与状态行，不重建列表；运行期间随其它控件一起禁用）；状态行文字抽成 `_card_status` 供卡片与开关复用
- 主页卡片状态行追加「· ⇉ 并行」标记
- `_apply_run_event`：并行 task_started／task_finished 维护 `run_state["parallel_names"]`（不推进进度条），并行结果同样写入 `_run_tasks`（md 日志摘要）；`queue_finished` 时进度条走满
- `_update_global_run_bar`：运行中 detail 追加「· ⇉ 并行：任务名」；文案「串行任务未运行」等微调为「任务未运行」

### 3. preset_catalog.py / presets/catalog.json / preflight.py

- `build_plugin` 新增 `"parallel": bool(script.get("parallel_default", False))`；catalog 中仅 `maa_gui` 加 `"parallel_default": true`
- `check_plugins`：勾了并行的任务 ≥2 个时输出一条 warn（确认互不抢鼠标、不共用同一个模拟器）；仅 1 个时不提醒

### 4. 测试与文档

- 新增 `tests/test_runner_parallel.py`（13 项）：分区顺序、并行+串行都执行且汇总含两者、并行日志带名字前缀、坏路径跳过、预先停止不启动任何进程、纯并行队列、全串行回归、DailyDoneState 8 线程并发写盘
- `test_preset_catalog.py` 补 parallel 字段用例；`test_preflight.py` 补并行提醒用例；全套 111 项通过
- AI_HANDOFF.md、使用说明.txt 补「并行运行」说明

---

## 2026-09-12 · 同服务器日重复运行不再误报「每日未完成」

背景：所有适配游戏的每日奖励都在**凌晨 4 点**重置。同一天里白天跑成功一次、晚上再跑第二次时，脚本检测不到可领取内容会输出「未领取/未检测到」，助手按关键词判定把第二次运行判成 **❌ 未完成** 并红色报警——实际每日早已完成，属于系统性误报（日志分析中 09-05 凌晨连续 3 次重跑失败同属 4 点重置前运行导致）。

方案：引入「服务器日」概念（`runner_core.server_day`，以 04:00 为界），持久化每个游戏最近一次判定「已完成」的时间。

### 1. runner_core.py

- 新增常量 `DAILY_RESET_HOUR = 4`、纯函数 `server_day(dt)`（4 点前属上一个服务器日）与 `resolve_daily_repeat(status, last_done, now)`（同服务器日内已完成过 → `incomplete` 降级为 `completed`）
- 新增 `DailyDoneState`：JSON 持久化（跨重启），原子写（tmp + os.replace），损坏文件回退为空；`Runner.__init__` 新增 `daily_state_file` 参数，不传则仅内存（测试用）
- `_report_task_result` 判定后调用 `_apply_daily_repeat`：
  - 判定「已完成」→ 记录完成时间到状态文件
  - 判定「未完成」但本服务器日已完成过 → 降级为「已完成」，红色 `❌ [每日未完成]` 区块改用 `ℹ️ [当日已完成] 今天 04:00 重置后已成功完成过每日…不计为未完成` 说明（证据行保留，仅换措辞与颜色）
  - 其他游戏/新服务器日不受影响，照常报警

### 2. 游戏助手.pyw / log_saver.py —— 修正 md 日志摘要的标记来源

- 修复现存问题：md 摘要的 ✅/❌ 此前取自 `result`（脚本是否跑完），导致「脚本正常跑完但每日未完成」的日子（如 09-06，实际 2 个未完成）摘要里显示全部 ✅、完成数虚高。现改为脚本正常结束时取 `task_status`（关键词判定），跳过/失败/停止仍按原 `result` 显示
- `_TASK_MARKS` 补充 `incomplete → ❌`、`unknown → ⚠️`
- 新增运行时状态文件 `daily_state.json`（exe 同目录，与 settings.json 同级），已加入 .gitignore

### 3. 测试

- 新增 `tests/test_daily_repeat.py`（服务器日边界 03:59/04:00、跨零点仍同日、次日 04:01 恢复报警、无记录不降级、状态文件往返/损坏回退）
- `tests/test_runner_skip.py` 新增同日降级与其他游戏不降级两个用例；原状态透传用例改用独立 Runner 隔离内存状态
- 全套 98 项测试通过

---

## 2026-09-12 · 界面修复：侧栏文字裁剪 + 流畅度优化

背景：用户反馈两问题——① 高分屏（125%/150% 缩放）或调大应用字号后，左侧导航栏文字（「一键长草」「使用帮助」等）右侧被截断；② 运行刷日志、拖动卡片排序、拉伸窗口时界面卡顿不丝滑。

根因：侧栏 `width=212` 固定像素 + `pack_propagate(False)`，而字体随 DPI（tk scaling）和字号档位（0.9~1.3）放大，像素容器不跟着涨，超出即被像素级裁剪。

### 1. 文字裁剪修复（游戏助手.pyw）

- 新增 `_sidebar_width()`：按当前字体实测侧栏最宽内容（导航项加粗态 / logo「一键长草」/「● 管理员模式」）+ 内边距，`max(212, 实测)` 作为侧栏宽度；字号/主题切换走 `_rebuild_all` 重建时自动重算
- "SERIAL RUNNER" 副标题写死的 `("Consolas", 8)` 改为随字号档位缩放
- 新增 `_px(v)`：按 96 DPI 设计的固定像素 × 字号档位 × DPI/96 换算；应用于全局运行条高度 72、开始/结束按钮槽 148×50、进度条 pady、`minsize(940,660)`

### 2. 流畅度优化（游戏助手.pyw）

- 日志刷屏（运行时卡顿主因）：`_drain_log` 积压时轮询间隔 16ms → 33ms（约 30 次/秒），单次行数上限 500 → 1000 补偿吞吐；行数标签至多每 200ms 刷新一次（新增 `_flush_log_count`）；「跟随最新」按钮仅在文字变化时 config
- 拖动排序：`_move_card_drag` 只在目标位变化时更新两张卡的高亮（原先每像素移动全量刷所有卡片边框）；`_finish_card_drag` 只保存 order 实际变化的插件 JSON
- 拉伸窗口：`_on_list_canvas_configure` 合并同帧多次触发（after_idle 去抖），`_do_sync_card_wraplength` 宽度变化 <8px 跳过；`_render_cards` 重建时重置宽度标记保证首轮省略号同步执行
- 新增 `_path_exists()`：3 秒 TTL 缓存的存在性探测，替代 `_card` / `_refresh_home_status` 里每次勾选/刷新都读盘的 `os.path.exists/isfile`

验证：`python -m py_compile` 通过；`run_tests.py` 86 项测试全过。

---

## 2026-08-13 · 任务完成状态明确化（已完成 / 未完成）

背景：串行运行每个游戏时，旧逻辑只逐条打印「每日完成 / 每日未完成 / 体力」的匹配行；没匹配到就打印「未捕捉到相关记录」。这会导致脚本明明已完成，仍同时出现红色未完成噪音，用户无法一眼判断这个游戏到底跑完没有。

备份：改动前原始文件已复制到 `backup\backup-2026-08-13-before-task-status\`。

### 1. log_watcher.py —— 输出明确任务结论

- 新增常量 `TASK_COMPLETED / TASK_INCOMPLETE / TASK_UNKNOWN`
- 新增纯函数 `resolve_task_status(done_lines, pending_lines, done_configured, pending_configured)`：
  - 完成关键词命中 → **已完成**（即使同时命中失败关键词；崩铁完成后会补打「未检测到奖励」，属正常）
  - 配了完成关键词但没命中 → **未完成**
  - 只配了失败关键词（MaaEnd / OneDragon）且命中失败行 → **未完成**；没有失败行 → **已完成**
  - 两类关键词都没配 → unknown
- `finish()` 返回新增 `task_status` 字段

### 2. runner_core.py —— 每局结束输出一句明确结论

- `_report_task_result` 重写：
  - 只输出**实际匹配到**的证据行，不再给未命中分类打印「未捕捉到相关记录」
  - 返回任务状态；未配置完成/失败关键词时返回 unknown
- 新增 `_log_task_final`，每个游戏跑完后输出：
  - `[任务完成] 游戏名 · 已完成`（绿色）
  - `[任务未完成] 游戏名 · 未完成`（红色）
  - 无法判断时输出黄色提示，绝不假装完成
- `game` 模式下若超时未检测到游戏进程，且日志也无法给出结论，直接记**未完成**
  - 队列跑完后，如果有任务未完成，总结行会显示「串行队列执行完毕：有 N 个游戏任务未完成」
  - 修复打包问题：`_report_task_result_legacy` 尾部缩进错误会让 PyInstaller 把 `runner_core` 标记为 invalid module，导致 exe 运行时 `ModuleNotFoundError: runner_core`；已恢复为原始缩进
  - `build_exe.bat` 增加打包前 `py_compile` 语法检查，避免以后再出现「PyInstaller 静默跳过坏模块、exe 启动才报 ModuleNotFoundError」
  - 修复 `_log_task_final` 输出 `%s` 未格式化的 bug（运行日志里出现字面量 `%s`）
  - `plugins/1_绝区零.json`：OneDragon 实际日志为 `.log\log.txt`（旧配置 `*.log` 永远匹配不到），已修正并新增完成关键词「日常奖励领取成功 / 全部结束」
  - `plugins/5_明日方舟终末地.json`：新增完成关键词「收尾任务已提交」，编码改为 auto；任务正常收尾时能显示证据而不再空结果
  - 崩铁「完成后复查出未检测到奖励」不再用红色 `❌ [每日未完成]` 显示，改为黄色 `ℹ️ [复查记录]`，避免出现“既完成又未完成”的视觉矛盾
  - 队列结束前新增蓝色星形分割线「每日奖励完成情况汇总」：每行显示 ✅ 已完成 / ❌ 未完成 / ⚠ 未能确认，并统计「完成 N 个，未完成 N 个」
    - 修正 `task_finished` 事件中的 `task_status`：跳过/失败等没有 `_last_task_status` 的情况也正确上报 `incomplete`
    - 重新打包 `dist\一键长草助手.exe` 并覆盖根目录 `一键长草助手.exe`，确保这些修复在实际双击运行时生效






  - 旧的 `_report_task_result_legacy` 保留在文件中仅供对照，不再被运行路径调用

### 3. 测试

- `tests/test_log_watcher.py` 新增 6 个 `resolve_task_status` 用例，并断言崩铁「同时命中金+红」判已完成
- `tests/test_runner_skip.py` 新增任务状态返回、空分类噪音移除、最终结论日志 3 个用例


## 2026-08-13 · 日志自动保存（md）+ 导入查看

背景：用户希望运行日志自动保存为 markdown，可设置保留时长（一周/一个月/不清理），并能在软件里导入查看。四个设计点均按用户确认的推荐项实施。

### 1. 新模块 log_saver.py（与界面解耦的纯逻辑）

- **每天一个 md**：`logs\YYYY-MM-DD.md`，文件头 `# 运行日志 · 日期`
- **多次运行隔离**：每条记录以 `## 运行记录 · 第 N 次 · HH:MM:SS → HH:MM:SS · 结果` 开头，记录之间用 `---` 分割线隔开
- **记录内容**：`### 摘要`（共 N 个游戏/完成数 + ✅⏭❌⏹ 逐游戏结果）+ `### 日志`（```text 代码块，保留界面显示顺序）
- **保留策略**：`week/month/forever` → 7 天/30 天/不清理；`cleanup_old_logs` 只删除 `YYYY-MM-DD.md` 命名文件（按文件名日期判断），用户手动放的文件一律不碰

### 2. 界面（游戏助手.pyw）

- 每次运行结束（含手动停止）自动保存：`_save_run_log` 汇总摘要 + 全文追加到今天的 md，保存后日志面板提示「日志已自动保存：…（今天第 N 次运行）」
- 启动时与每次保存后按设置清理过期文件
- **设置页**新增「日志自动保存」区：保留最近一周 / 最近一个月 / 不清理 单选（立即生效），+「打开日志目录」按钮
- **日志面板**新增「导入」按钮：选择 md/txt/log，在**独立只读窗口**查看（保留按级别着色，utf-8/gbk 自适应解码），可复制全部；另新增「目录」按钮直达日志文件夹
- `_log_tag_for` 增加 md 标题着色（`#`/`##`/`###` 与 ``` 围栏 → 主题绿），导入查看更易读
- HELP_TEXT 补充说明；`.gitignore` 增加 `logs/`（运行时数据不入库）

### 3. 测试

- 新增 `tests/test_log_saver.py` 6 个：保留策略映射、md 结构（标题/摘要/代码块/结束符）、追加建文件+分割线+编号、清理只删过期日期文件且不碰用户文件、forever 不清理、目录不存在安全返回
- 全量 75 个通过（原 69 + 新 6）

### 附加修复（随本提交）

- `log_watcher.py` 轮转检测从「创建时间戳」改为 **Windows 文件身份**（`GetFileInformationByHandle` 卷序列号+文件索引）：替换日志时身份必然变化，不再受 NTFS 时间戳精度影响（旧实现同一时间片内快速轮转会漏判，测试间歇性失败）

### 遗留/注意

- 清理按**文件名日期**判断（不是修改时间），所以别手动把非 `YYYY-MM-DD.md` 命名的文件放进 logs 目录
- 保存失败不影响运行：`_save_run_log` 捕获异常并输出一条 error 日志

---

## 2026-08-13 · 日志子系统改进（结构化级别 + 增量读取健壮性）

背景：用户对日志部分不满意，审查后发现增量读取存在跨 poll 截断/漏读等正确性问题，且界面着色依赖日志文字里的魔法标记。备份标签 `backup-2026-08-13-before-log-improvements`。

### 1. log_watcher.py —— 增量读取健壮性

- **跨 poll 截断修复**：新增 `_decode_incremental` 字节级增量解码——多字节字符（GBK/UTF-8）恰好被 chunk 边界截断时不再出乱码，截断的尾部字节留到下次拼接
- **半行缓存**：无换行结尾的未写完行缓存到 `_partial`，与下一块拼成完整行再分类 → 一行分多次写入（如「每日实训」+「已完成」）不再漏报/误报
- **流结束冲刷**：`finish()` 处理残留（未完成多字节尾部 + 未换行的最后一行），最后一截日志不丢
- **轮转检测增强**：记录 Windows 文件创建时间（`st_ctime_ns`），日志被替换成「更大的新文件」也能从头重读（旧逻辑只认 size<offset，会漏掉新文件开头）
- **结果上限**：每类最多保留最新 `max_per_category=20` 条，`finish()` 返回 `truncated` 标记是否截断

### 2. runner_core.py —— 结构化日志级别

- 新增级别常量 `LEVEL_INFO/WARN/ERROR/OK/GOLD/BLUE`；`_tlog`/`_log` 携带 level，通过 `inspect.signature` 探测兼容只接受 msg 的旧回调（如测试里的 `list.append`）
- `_report_task_result`：
  - 只输出**配置了提取关键词**的分类（原神只配了「每日完成」就不再打两行「未捕捉到」噪音）；完全没配关键词时不输出结果区
  - 输出前等待 `settle_sec=1s`（可被停止打断，`Runner(settle_sec=…)` 可调）并**强制 poll 一次**，避免最后一截日志漏读
  - 截断时输出「（匹配行过多，仅显示最新 N 条）」
- 等待循环（`_wait_until_any_appear`/`_wait_until_all_gone`）即使进程列表为空也至少 tick 一次 → 修复某些插件配置下日志从未被读取的问题

### 3. 界面（游戏助手.pyw / ui_helpers.py）

- 日志队列条目携带结构化 level；`_log_tag_for` 优先按 level 着色，旧的关键字匹配保留为兜底（对外层无 level 的日志不失效）
- `LogStore` 改存 `(text, level)` 元组（`append_many` 兼容纯字符串）；`group_tagged_lines` 支持带 level 的行
- 金/蓝两色随主题：`THEMES` 新增 `log_gold`/`log_blue`（「极简」浅色主题用深金 `#8a6d00`/深蓝 `#0066cc`，不再刺眼）

### 4. 测试

- 新增 12 个：半行截断、UTF-8/GBK 多字节截断、轮转为更大新文件、每类上限+truncated、只输出已配置分类、无关键词不输出、最终 poll、level 传递、旧回调兼容、LogStore 元组/分组带 level
- 全量 69 个通过（原 57 + 新 12）

### 遗留/注意

- `finish()` 是流结束时的最终调用：中途调用会冲刷半行缓存，测试中两次 poll 之间不要调它
- 展示文本（`🎁 [每日完成]` 等）保持不变，只是颜色来源从「文字匹配」改为「结构化级别」

---

## 2026-08-03 · MaaEnd 接入 + 任务结果日志提取（本次会话）

背景：用户新增「明日方舟：终末地 · MaaEnd」，MaaEnd 自身启动游戏有 bug，且用户需要从脚本日志中快速判断每日奖励是否领取、体力剩余多少。

### 1. 前置程序功能（pre_launcher）

- **字段**（插件 JSON / catalog script 均可）：`pre_launcher`、`pre_args`、`pre_delay_sec`（秒）、`pre_launch_method`（`explorer` 默认 / `direct`）
- **行为**（`runner_core.py`）：启动主脚本前先启动前置程序 → 等 `pre_delay_sec` 秒让游戏就绪 → 再启动主脚本；`_sleep_interruptible` 支持停止按钮打断
- **helper 模式兜底**：`wait_mode="helper"` 等助手退出后，若 `game_processes` 仍在运行则自动 taskkill 关闭（脚本没关游戏时兜底）
- UI：编辑页「高级选项」新增前置程序三字段（含浏览按钮）；quick_fill 支持 `前置程序/前置参数/前置等待`
- 插件 `5_明日方舟终末地.json`：pre_launcher 指向 `E:\open\Hypergryph Launcher\games\Arknights Endfield\Endfield.exe`，pre_delay_sec=30
- catalog.json 新增 `endfield` 游戏 + `maaend_gui` 预设（`build_plugin` 会透传 pre_* 字段）

### 2. explorer 代理启动（绕过 ACE 反作弊）

- **原因**：通过助手 Popen 直接启动 Endfield.exe 时，ACE 反作弊（游戏目录 `AntiCheatExpert/ACE-BASE.sys` 等内核驱动）报 `警告(3,1051,150005) 检测到系统环境存在异常`；手动双击正常
- **方案**：`build_pre_cmd`（runner_core.py）—— 无参数时默认 `explorer.exe <目标exe>` 代理启动：普通权限、父进程为 explorer，与手动双击完全一致
- **注意**：explorer 无法转发参数，带 `pre_args` 或 `pre_launch_method="direct"` 时回退直接 Popen
- 日志输出「已通过 explorer 代理启动（普通权限，同手动双击）」

### 3. 脚本日志监控模块（新独立文件 `log_watcher.py`）

- **定位**：与执行引擎解耦的独立模块，含 `ScriptLogWatcher` 类 + `resolve_log_file`（支持 glob 通配取最新）
- **增量读取**：`start()` 记录文件 offset → 等待期间 `poll()` 只读新增字节（GBK/UTF-8 自动解码，utf-8 优先）→ `finish()` 返回提取结果
- **日志轮转**：文件被替换/清空（size < offset 或换文件）自动从头重读（覆盖 MAA asst.log、MaaEnd 按天滚动、OneDragon log.txt 轮转）
- **三类语义提取**（取代旧的通用 done/fail + tail 原文方案，不再输出原始日志）：
  - `daily_done_patterns` → 每日奖励已完成（金色 `#ffd700`）
  - `daily_pending_patterns` → 未完成/未领取（红色，复用 `log_err`）
  - `stamina_patterns` → 体力/理智，**只保留最新一条**（蓝色 `#4da6ff`）
- 优先级：体力 > 未完成 > 完成（同行进多类时按此归类）
- 无效正则自动降级为字面量匹配

### 4. runner_core.py 集成点

- `_start_log_watcher(p)`：配了 `log_file` 才启用（未配置行为与旧版完全一致，向后兼容）
- `_report_task_result(p, watcher)`：脚本退出后输出
  ```
  ──────── 任务结果 · <名称> ────────
    🎁 [每日完成] 每日奖励 · 已完成：    ← 金色
    ❌ [每日未完成] 每日奖励 · 未完成/未领取： ← 红色
    ⚡ [体力] 剩余体力/理智：           ← 蓝色
  ```
- `_wait_until_any_appear` / `_wait_until_all_gone` 增加 `on_tick` 回调参数（等待循环内周期 poll）

### 5. 各插件日志配置（plugins/*.json 实测关键词）

| 插件 | log_file | 每日完成(金) | 每日未完成(红) | 体力(蓝) |
|---|---|---|---|---|
| 原神 BetterGI | `log\better-genshin-impact*.log` | `今日奖励已领取` | `未领取, 手动检查` | （无日志，显示未捕捉到） |
| 崩铁 March7th | `logs\*.log` | `每日实训已完成` | `未检测到每日实训奖励` | `开拓力` |
| 方舟 MAA | `debug\asst.log`（36MB，增量读） | `TaskChainCompleted.*"taskchain":"Award"` | `SubTaskError.*"taskchain":"Award"` | `Current Sanity: \d+` |
| 终末地 MaaEnd | `debug\20*.log` | （无） | `任务启动异常` | （无） |
| 绝区零 OneDragon | `.log\*.log` | （无） | `执行失败` | （无） |

> MaaEnd / OneDragon 的日志本身不写奖励/体力信息 → 显示「未捕捉到相关记录」，属脚本限制。
> 崩铁可能同时命中金+红：脚本行为是完成后再次检测奖励显示「未检测到」，非误报。

### 6. UI / quick_fill / 测试

- 编辑页高级选项：日志文件（浏览）、编码（auto/gbk/utf-8）、每日完成/每日未完成/体力三类关键词输入框
- quick_fill 键：`日志文件 / 日志编码 / 每日完成 / 每日未完成 / 体力关键词`
- 日志着色：`_log_tag_for` 识别 `[每日完成]`→gold、`[每日未完成]`→err、`[体力]`→blue（tag 硬编码色，不随主题）
- 测试：`tests/test_log_watcher.py`（增量/轮转/GBK/UTF-8/正则兜底/JSON 正则/体力只留最新），全量 57 个通过
- 打包：`python -m PyInstaller --noconfirm --clean 一键长草助手.spec` → 复制到 `一键长草助手.exe`（打包前须关闭运行中的 exe，否则复制失败）

### 遗留/注意

- 编辑页保存会自动移除旧字段 `done_patterns`/`fail_patterns`/`tail_lines`（已被三类语义字段取代）
- MaaEnd「任务启动异常」配置在 daily_pending；MAA 的 SubTaskError 噪音多，只匹配 Award 任务链
