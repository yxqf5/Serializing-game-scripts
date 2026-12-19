# -*- coding: utf-8 -*-
"""液态玻璃材质管线基准:模拟一次动画刷新周期(画布壁纸 + 共享磨砂层 +
全部玻璃面材质重算),报告 UI 线程阻塞耗时。

用法: python bench_glass.py [窗口宽 窗口高 DPR]
默认 1600×900 @1.5,近似真实主窗口。数字供优化前后对比,无通过/失败。
"""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication, QWidget

# 近似真实玻璃面:(名称, x, y, w, h, radius)
SURFACES = (
    ("侧栏", 0, 0, 230, 900, 0),
    ("运行条", 230, 830, 1370, 70, 24),
    ("水滴", 1530, 820, 54, 62, 24),
    ("调参板", 950, 300, 608, 420, 14),
    ("内容卡", 280, 100, 1000, 640, 24),
)


def bench(win_w=1600, win_h=900, dpr=1.5, repeats=3):
    app = QApplication.instance() or QApplication([])
    from ui_qt import glass
    win = QWidget()
    win.resize(win_w, win_h)
    win.show()
    app.processEvents()
    panels = []
    for name, x, y, w, h, r in SURFACES:
        p = QWidget(win)
        p._settings = {"theme": "液态玻璃", "glass": {}}
        p.setGeometry(x, y, w, h)
        panels.append((name, p, r))
    win.show()
    app.processEvents()

    results = {}
    for variant in ("落日金", "极光"):
        settings = {"theme": "液态玻璃", "glass": {"wp": variant}}
        for p in panels:
            p[1]._settings = settings
        worst = None
        for rep in range(repeats):
            glass._FRAME += 10          # 模拟 GlassCanvas 每 10 帧的失效波
            glass._CACHE.clear()
            glass._BACKDROP_CACHE.clear()
            app.processEvents()
            t0 = time.perf_counter()
            glass.wallpaper(win.size(), dpr * 0.75,
                            settings=settings, frame=glass._FRAME)
            t_wall = time.perf_counter() - t0
            t0 = time.perf_counter()
            glass.backdrop(win.size(), dpr, settings=settings,
                           frame=glass._FRAME)
            t_bd = time.perf_counter() - t0
            per = []
            for name, p, r in panels:
                p._glass_mat_key = None   # 画布失效波:逐面重算
                t0 = time.perf_counter()
                glass.material(p, r)
                per.append((name, time.perf_counter() - t0))
            total = t_wall + t_bd + sum(dt for _, dt in per)
            if worst is None or total > worst[0]:
                worst = (total, t_wall, t_bd, per)
        total, t_wall, t_bd, per = worst
        results[variant] = worst
        print("[%s·最差一轮] 画布壁纸=%.1fms 共享磨砂层=%.1fms %d面材质=%.1fms 周期总计=%.1fms"
              % (variant, t_wall * 1000, t_bd * 1000, len(per),
                 sum(dt for _, dt in per) * 1000, total * 1000))
        for name, dt in per:
            print("    %-5s %.1fms" % (name, dt * 1000))
    return results


if __name__ == "__main__":
    argv = sys.argv[1:]
    w = int(argv[0]) if len(argv) > 0 else 1600
    h = int(argv[1]) if len(argv) > 1 else 900
    dpr = float(argv[2]) if len(argv) > 2 else 1.5
    bench(w, h, dpr)
