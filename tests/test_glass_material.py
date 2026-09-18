# -*- coding: utf-8 -*-
"""玻璃材质单测:material() 管线不抛异常、输出不透明、缓存命中。"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtCore import Qt


class TestGlassMaterial(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from ui_qt import glass
        cls.glass = glass
        cls.host = QWidget()
        cls.host.resize(800, 600)
        cls.host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    def test_material_no_exception_and_opaque(self):
        panel = QWidget(self.host)
        panel._settings = {"theme": "液态玻璃"}
        panel.setGeometry(100, 100, 300, 120)
        self.host.show()
        self.app.processEvents()
        mat = self.glass.material(panel, 12)
        img = mat.toImage()
        self.assertEqual(img.width(), int(300 * 0.5))
        c = img.pixelColor(img.width() // 2, img.height() // 2)
        self.assertEqual(c.alpha(), 255)

    def test_material_cache_hit(self):
        panel = QWidget(self.host)
        panel._settings = {"theme": "液态玻璃"}
        panel.setGeometry(50, 50, 200, 100)
        self.host.show()
        self.app.processEvents()
        m1 = self.glass.material(panel, 12)
        m2 = self.glass.material(panel, 12)
        self.assertIs(m1, m2)

    def test_material_geometric_displacement_moves_colors(self):
        """全域线性透镜:边缘采样应与中心不同(位移确实发生)。"""
        panel = QWidget(self.host)
        panel._settings = {"theme": "液态玻璃"}
        panel.setGeometry(80, 80, 400, 200)
        self.host.show()
        self.app.processEvents()
        mat = self.glass.material(panel, 12).toImage()
        w, h = mat.width(), mat.height()
        edge = mat.pixelColor(2, h // 2).getRgb()[:3]
        mid = mat.pixelColor(w // 2, h // 2).getRgb()[:3]
        # 壁纸带色斑与地平线,边缘与中心采样自不同位置,颜色应有差异
        self.assertNotEqual(edge, mid)


if __name__ == "__main__":
    unittest.main()
