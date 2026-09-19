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


class TestGlassParams(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from ui_qt import glass
        cls.glass = glass
        from PySide6.QtWidgets import QWidget
        from PySide6.QtCore import Qt
        cls.host = QWidget()
        cls.host.resize(800, 600)
        cls.host.setAttribute(Qt.WA_StyledBackground, False)

    def test_glass_params_defaults_and_coercion(self):
        gp = self.glass.glass_params({})
        self.assertEqual(gp["blur"], 10.0)
        self.assertEqual(gp["wp"], "极光")
        gp = self.glass.glass_params({"glass": {"blur": "99", "saturate": 5,
                                                "wp": "不存在"}})
        self.assertEqual(gp["blur"], 24.0)      # clamp 到上限
        self.assertEqual(gp["saturate"], 2.2)   # clamp
        self.assertEqual(gp["wp"], "极光")       # 未知变体回退

    def test_wallpaper_variants_differ_and_cache(self):
        from PySide6.QtCore import QSize
        s1 = {"theme": "液态玻璃", "glass": {"wp": "极光"}}
        s2 = {"theme": "液态玻璃", "glass": {"wp": "青雾"}}
        self.glass._CACHE.clear()
        m1 = self.glass.wallpaper(QSize(400, 300), 1.0, settings=s1)
        m2 = self.glass.wallpaper(QSize(400, 300), 1.0, settings=s2)
        m1b = self.glass.wallpaper(QSize(400, 300), 1.0, settings=s1)
        self.assertIs(m1, m1b)                   # 同变体缓存命中
        c1 = m1.toImage().pixelColor(200, 120).getRgb()
        c2 = m2.toImage().pixelColor(200, 120).getRgb()
        self.assertNotEqual(c1, c2)              # 不同变体颜色不同

    def test_material_respects_settings_params(self):
        panel = QWidget(self.host)
        panel._settings = {"theme": "液态玻璃",
                           "glass": {"blur": 6, "magnify": 0.1}}
        panel.setGeometry(120, 120, 260, 100)
        self.host.show()
        self.app.processEvents()
        mat = self.glass.material(panel, 12)
        self.assertEqual(mat.width(), int(260 * 0.5))
        self.assertEqual(panel._glass_mat_key[1], self.glass._VERSION)


    def test_new_keys_clamped(self):
        gp = self.glass.glass_params({"glass": {"opacity": 0.05, "fresnel": 9,
                                                "radius": 99, "solid": "坏的",
                                                "wp": "纯色"}})
        self.assertEqual(gp["opacity"], 0.30)
        self.assertEqual(gp["fresnel"], 2.0)
        self.assertEqual(gp["radius"], 36)
        self.assertEqual(gp["solid"], "#DCE4F5")   # 非法色回退默认
        self.assertEqual(gp["wp"], "纯色")
        gp = self.glass.glass_params({"glass": {"wp": "自定义"}})   # 旧值兼容
        self.assertEqual(gp["wp"], "图片")

    def test_solid_wallpaper_is_flat_color(self):
        from PySide6.QtCore import QSize
        s = {"theme": "液态玻璃", "glass": {"wp": "纯色", "solid": "#336699"}}
        self.glass._CACHE.clear()
        pm = self.glass.wallpaper(QSize(300, 200), 1.0, settings=s)
        img = pm.toImage()
        self.assertEqual(img.pixelColor(10, 10).name().lower(), "#336699")
        self.assertEqual(img.pixelColor(280, 180).name().lower(), "#336699")


if __name__ == "__main__":
    unittest.main()
