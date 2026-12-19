@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem 打包 Qt(PySide6)版界面:生成 一键长草助手Qt 文件夹(onedir,启动快;发布时压缩成 zip)
set "PY="
if exist "%USERPROFILE%\miniconda3\python.exe" set "PY=%USERPROFILE%\miniconda3\python.exe"
if not defined PY for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%P"
if not defined PY (
    echo 未找到 Python，请先安装 miniconda 或把 python 加入 PATH
    pause
    exit /b 1
)

echo [1/3] 语法检查...
"%PY%" -m py_compile "runner_core.py" "log_watcher.py" "assistant_setup.py" "preset_resolver.py" "preset_catalog.py" "preflight.py" "schedule_core.py" "notify_core.py" "display_ctrl.py" "power_ctrl.py" "game_resolution.py" "endfield_resolution.py" "recovery_state.py" "ui_qt\theme.py" "ui_qt\core_glue.py" "ui_qt\run_controller.py" "ui_qt\app.py" "ui_qt\home_page.py" "ui_qt\log_panel.py" "ui_qt\add_page.py" "ui_qt\edit_page.py" "ui_qt\wizard_page.py" "ui_qt\settings_page.py" "ui_qt\help_page.py" "ui_qt\dialogs.py" "ui_qt\widgets.py" "ui_qt\glass.py" "ui_qt\glass_tune.py" "游戏助手Qt.pyw"
if errorlevel 1 (
    echo 语法检查失败，请先修复上面的报错再打包
    pause
    exit /b 1
)

echo [2/3] 打包 onedir 文件夹（约 3-5 分钟）...
rem Keep PyInstaller away from inaccessible user site-packages.
set "PYTHONUSERBASE=%~dp0.pyinstaller-userbase"
"%PY%" -I -m PyInstaller --noconfirm --clean "一键长草助手Qt.spec"
if errorlevel 1 (
    echo 打包失败
    pause
    exit /b 1
)

"%PY%" "verify_qt_bundle.py" "dist\一键长草助手Qt"
if errorlevel 1 (
    echo Qt DLL bundle verification failed
    pause
    exit /b 1
)

echo [3/3] 复制到程序目录...
rem 先检测助手是否在运行：运行中换装会半途失败，把部署目录弄成一半新一半旧
powershell -NoProfile -Command "if (Get-Process -Name '一键长草助手Qt' -ErrorAction SilentlyContinue) { exit 1 }"
if errorlevel 1 (
    echo 检测到助手正在运行，已跳过换装，不影响打包结果。
    echo 新版本已就绪： dist\一键长草助手Qt\
    echo 请先完全退出助手 [托盘图标右键-退出]，再重新运行本脚本完成部署。
    pause
    exit /b 0
)
copy /Y "使用说明.txt" "dist\一键长草助手Qt\使用说明.txt" >nul
rem robocopy 返回码 0-7 都算成功，>=8 才是失败;/R:1 /W:1 文件被占用时快速失败
rem (默认会重试一百万次且无任何输出,看起来像卡死)
robocopy "dist\一键长草助手Qt" "一键长草助手Qt" /MIR /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
if errorlevel 8 (
    echo 复制失败：助手可能在复制期间被启动，exe/DLL 被占用无法覆盖。
    echo 请先完全退出助手，再重新运行本脚本完成部署。
    pause
    exit /b 1
)
rem 换装自检：部署目录的 exe 必须与 dist 完全一致，否则是混合状态，不能就这样启动
for %%F in ("dist\一键长草助手Qt\一键长草助手Qt.exe") do set "SRC_SIZE=%%~zF"
for %%F in ("一键长草助手Qt\一键长草助手Qt.exe") do set "DST_SIZE=%%~zF"
if not "%SRC_SIZE%"=="%DST_SIZE%" (
    echo 警告：部署目录的 exe 与 dist 不一致，上次可能有文件被占用未覆盖。
    echo 请完全退出助手后重新运行本脚本，直到不再出现本警告。
    pause
    exit /b 1
)
echo.
echo 完成，新版本已部署到 一键长草助手Qt\ ，可以启动助手了。
echo.
echo 分发时把整个「一键长草助手Qt」文件夹压缩成 zip。
echo.
pause
