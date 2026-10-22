@echo off
setlocal EnableExtensions
cd /d "%~dp0"
rem 一次性重启换装脚本(2026-10-09):旧实例为管理员权限常驻,普通权限无法
rem 结束;本脚本经 UAC 提权运行,完成 结束旧实例 → robocopy 换装 → 拉起新实例。
set "LOG=_restart_log.txt"
echo ==== restart begin %date% %time% ==== > "%LOG%"

echo [1/3] 结束旧实例...
taskkill /f /im "一键长草助手Qt.exe" >> "%LOG%" 2>&1
for /L %%i in (1,1,10) do (
    tasklist /FI "IMAGENAME eq 一键长草助手Qt.exe" 2>nul | find /I "一键长草助手Qt.exe" >nul || goto :killed
    timeout /t 1 /nobreak >nul
)
:killed
echo process gone at %time% >> "%LOG%"

echo [2/3] robocopy 换装...
robocopy "dist\一键长草助手Qt" "一键长草助手Qt" /MIR /R:1 /W:1 /NFL /NDL /NJH /NJS /NP >> "%LOG%" 2>&1
set RC=%errorlevel%
echo robocopy rc=%RC% >> "%LOG%"
if %RC% GEQ 8 (
    echo DEPLOY_FAIL >> "%LOG%"
    exit /b 1
)

echo [3/3] 拉起新实例...
start "" "一键长草助手Qt\一键长草助手Qt.exe"
echo DEPLOY_OK %date% %time% >> "%LOG%"
exit /b 0
