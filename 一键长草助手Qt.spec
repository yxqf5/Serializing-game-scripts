# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 规格:生成 一键长草助手Qt.exe(onedir 文件夹模式,PySide6 版界面)

不用 onefile:onefile 每次启动都要把整个包解压到 %TEMP%,245MB 的包启动要半
分钟;onedir 免去解压,双击几秒内出窗口。分发时把整个「一键长草助手Qt」文件夹
压缩成 zip 即可。
"""

import glob
import os
import sys

ROOT = os.path.dirname(os.path.abspath(SPEC))

# 全项目只用 QtCore/QtGui/QtWidgets(见 ui_qt 与逻辑层 import);PyInstaller 6
# 自带 PySide6 hook,会按需收集对应 DLL 与 platforms/imageformats/styles 插件。
# 此前的 collect_all("PySide6") 会把 Quick/3D/Charts 等全家桶全打进去,
# 是体积膨胀到 245MB 的主因。
pyside_hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
]

# conda 版 Python 的 _ctypes.pyd 依赖 Library\bin 下的 ffi DLL,PyInstaller 分析
# 不到这层依赖;缺了运行时直接「ImportError: DLL load failed while importing _ctypes」
ffi_binaries = [
    (_p, ".")
    for _p in sorted(glob.glob(
        os.path.join(sys.prefix, "Library", "bin", "ffi*.dll")))
]

a = Analysis(
    [os.path.join(ROOT, "游戏助手Qt.pyw")],
    pathex=[ROOT, os.path.join(ROOT, "ui_qt")],
    binaries=ffi_binaries,
    datas=[
        (os.path.join(ROOT, "presets", "catalog.json"), "presets"),
        (os.path.join(ROOT, "assets", "icons", "app.ico"), "assets/icons"),
        (os.path.join(ROOT, "assets", "icons", "app.png"), "assets/icons"),
        (os.path.join(ROOT, "assets", "wallpapers", "liquid-glass-pearl.png"), "assets/wallpapers"),
        (os.path.join(ROOT, "assets", "fonts"), "assets/fonts"),
        (os.path.join(ROOT, "DISCLAIMER.md"), "."),
    ],
    hiddenimports=pyside_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "PIL"],
    noarchive=False,
    optimize=0,
)

# Qt6Core.dll 在 Windows 上使用系统 icuuc.dll 的无版本符号。构建环境的
# Codex/Poppler PATH 里另有同名 ICU 78 DLL，PyInstaller 会误收进 _internal，
# 导致 QtCore.pyd 导入时报「找不到指定的程序」(WinError 127)。
a.binaries = [item for item in a.binaries
              if os.path.basename(item[0]).lower() not in
              ("icuuc.dll", "icudt78.dll")]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="一键长草助手Qt",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ROOT, "assets", "icons", "app.ico"),
    uac_admin=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="一键长草助手Qt",
)
