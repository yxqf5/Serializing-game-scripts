# -*- coding: utf-8 -*-
"""液态玻璃逐位回归:材质管线输出的 golden 基准。

用法:
  python tests/test_glass_golden.py --capture   # 固化当前实现输出为 golden
  python -m unittest tests.test_glass_golden    # 逐像素比对(全零才通过)

性能重构(缓存/通道切片)不得改变任何输出字节;本测试就是那道门。
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication, QWidget

GOLDEN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "golden", "glass")
FRAME = 137  # 固定帧号,动态/静态路径都要走到

# (名称, settings["glass"] 覆盖项)
PARAM_SETS = (
    ("default", {}),
    ("aurora_disp", {"wp": "极光", "magnify": 0.6, "aberration": 0.3}),
    ("solid", {"wp": "纯色", "solid": "#DCE4F5"}),
    ("static_blur24", {"blur": 24.0, "saturate": 2.2, "radius": 36,
                       "animated": False}),
)
WINDOW_SIZES = ((800, 600), (1280, 720))
# (名称, x, y, w, h, radius)
WIDGETS = (
    ("sidebar", 0, 0, 200, 600, 0),
    ("card", 120, 80, 300, 200, 16),
    ("small", 400, 300, 80, 60, 24),
)


def _render_all(out_dir):
    """按固定网格渲染 material/wallpaper/backdrop,把 PNG 写到 out_dir。"""
    app = QApplication.instance() or QApplication([])
    from ui_qt import glass
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for ww, wh in WINDOW_SIZES:
        win = QWidget()
        win.resize(ww, wh)
        win.show()
        app.processEvents()
        for set_name, overrides in PARAM_SETS:
            settings = {"theme": "液态玻璃", "glass": dict(overrides)}
            glass._VERSION = 0
            frame = FRAME if glass.animating(settings) else None
            glass._FRAME = FRAME
            base = "%dx%d_%s" % (ww, wh, set_name)
            # 整窗层
            glass.wallpaper(win.size(), 0.75, settings=settings,
                            frame=frame).save(
                os.path.join(out_dir, base + "_wp.png"))
            glass.backdrop(win.size(), 1.0, settings=settings,
                           frame=frame).save(
                os.path.join(out_dir, base + "_bd.png"))
            # 每块玻璃面
            for wname, x, y, w, h, radius in WIDGETS:
                panel = QWidget(win)
                panel._settings = settings
                panel.setGeometry(x, y, w, h)
                glass.material(panel, radius).toImage().save(
                    os.path.join(out_dir, "%s_%s.png" % (base, wname)))
                panel.deleteLater()
            written.append(base)
            # 每组参数后清空模块缓存,确保逐组独立重算
            glass._CACHE.clear()
            glass._BACKDROP_CACHE.clear()
        win.hide()
        win.deleteLater()
        app.processEvents()
    return written


class TestGlassGolden(unittest.TestCase):
    def test_outputs_match_golden_bit_for_bit(self):
        from ui_qt import glass
        try:
            import numpy  # noqa: F401
        except Exception:
            self.skipTest("numpy 不可用,无法比对像素")
        import numpy as np
        from PySide6.QtGui import QImage
        self.assertTrue(os.path.isdir(GOLDEN_DIR),
                        "golden 目录缺失,先运行 --capture 固化基准")
        goldens = sorted(f for f in os.listdir(GOLDEN_DIR) if f.endswith(".png"))
        self.assertEqual(len(goldens), len(WINDOW_SIZES) * len(PARAM_SETS)
                         * (len(WIDGETS) + 2), "golden 文件数量不符")
        tmp = os.path.join(os.path.dirname(GOLDEN_DIR), "_glass_golden_tmp")
        _render_all(tmp)

        def _pixels(path):
            img = QImage(path).convertToFormat(QImage.Format.Format_RGBA8888)
            h, bpl = img.height(), img.bytesPerLine()
            arr = np.frombuffer(bytes(img.constBits()), dtype=np.uint8,
                                count=bpl * h).reshape(h, bpl)
            return arr[:, :img.width() * 4].copy()

        diffs = []
        for name in goldens:
            a = _pixels(os.path.join(GOLDEN_DIR, name))
            b = _pixels(os.path.join(tmp, name))
            if a.shape != b.shape or not np.array_equal(a, b):
                diffs.append(name)
        for name in goldens:
            try:
                os.remove(os.path.join(tmp, name))
            except OSError:
                pass
        try:
            os.rmdir(tmp)
        except OSError:
            pass
        self.assertEqual(diffs, [],
                         "以下输出与 golden 存在像素差异: %s" % diffs)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--capture":
        names = _render_all(GOLDEN_DIR)
        print("captured %d golden sets -> %s" % (len(names), GOLDEN_DIR))
        return 0
    unittest.main()


if __name__ == "__main__":
    sys.exit(main())
