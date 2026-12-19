# -*- coding: utf-8 -*-
"""打包后验证 Qt DLL 可在不依赖开发环境 PATH 的条件下加载。"""

import contextlib
import ctypes
import os
import sys
from pathlib import Path


def verify(bundle_dir):
    internal = Path(bundle_dir).resolve() / "_internal"
    qt_dir = internal / "PySide6"
    if not (qt_dir / "QtCore.pyd").is_file():
        raise RuntimeError("安装包缺少 PySide6/QtCore.pyd")
    for name in ("icuuc.dll", "icudt78.dll"):
        if (internal / name).exists():
            raise RuntimeError("安装包混入不兼容的 %s" % name)

    old_path = os.environ.get("PATH", "")
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    os.environ["PATH"] = os.pathsep.join(
        (str(windir / "System32"), str(windir)))
    try:
        with contextlib.ExitStack() as stack:
            for directory in (internal, qt_dir, internal / "shiboken6"):
                stack.enter_context(os.add_dll_directory(str(directory)))
            ctypes.WinDLL(str(qt_dir / "Qt6Core.dll"))
            ctypes.WinDLL(str(qt_dir / "QtCore.pyd"))
    finally:
        os.environ["PATH"] = old_path
    print("Qt bundle OK:", Path(bundle_dir).resolve())


if __name__ == "__main__":
    verify(sys.argv[1] if len(sys.argv) > 1 else "dist/一键长草助手Qt")
