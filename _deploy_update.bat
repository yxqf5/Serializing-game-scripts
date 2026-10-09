@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

rem 一次性部署收尾脚本(2026-09-15 打包时助手正在运行,exe/DLL 被占用没能覆盖)。
rem 用法:先完全退出助手(托盘图标右键 → 退出),再双击本脚本。完成后可删除。

tasklist /FI "IMAGENAME eq 一键长草助手Qt.exe" 2>nul | find /I "一键长草助手Qt.exe" >nul
if not errorlevel 1 (
    echo 检测到助手正在运行，请先退出助手（托盘图标右键 → 退出），再重新运行本脚本。
    pause
    exit /b 1
)

echo 正在把新版本复制到程序目录...
robocopy "dist\一键长草助手Qt" "一键长草助手Qt" /MIR /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
if errorlevel 8 (
    echo 复制失败，请截图报错内容。
    pause
    exit /b 1
)

echo.
echo 完成！新版本已部署（本次更新内容：任务跑完自动发邮件通知）。
echo 现在可以双击「一键长草助手Qt\一键长草助手Qt.exe」启动。
echo 本脚本用完可删除。
echo.
pause
