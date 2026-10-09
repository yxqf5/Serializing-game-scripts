# -*- coding: utf-8 -*-
"""开发模式与 PyInstaller 打包后的路径解析。"""

import os
import sys


def is_frozen():
    return getattr(sys, "frozen", False)


def data_dir():
    """可写数据目录：plugins、settings.json。

    打包(onedir)后 exe 在「一键长草助手Qt」子文件夹里,而配置历来放在工程根
    目录(与源码版/tkinter 版共用);若上一层目录已有配置则沿用,保持共用。
    把整个文件夹拷去别处当绿色版用时,上一层没有配置,数据就地放在 exe 旁边。
    """
    if is_frozen():
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        parent = os.path.dirname(exe_dir)
        for cand in (exe_dir, parent):
            if (os.path.isfile(os.path.join(cand, "settings.json"))
                    or os.path.isdir(os.path.join(cand, "plugins"))):
                return cand
        return exe_dir
    return os.path.dirname(os.path.abspath(__file__))


def bundle_dir():
    """只读资源目录：预设 catalog、图标等。"""
    if is_frozen():
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(*parts):
    return os.path.join(bundle_dir(), *parts)
