# -*- coding: utf-8 -*-
"""玻璃材质单测:material() 管线不抛异常、输出不透明、缓存命中。"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtCore import QSize, Qt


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
        self.assertEqual(gp["blur"], 12.0)
        self.assertEqual(gp["wp"], "落日金")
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

    def test_refraction_is_edge_localised(self):
        """折射增强时边缘变化应显著大于中心，避免旧版全域拉伸塑料感。"""
        base = {"theme": "液态玻璃", "glass": {
            "wp": "极光", "animated": False, "magnify": 0.0,
            "aberration": 0.0}}
        lens = {"theme": "液态玻璃", "glass": {
            "wp": "极光", "animated": False, "magnify": 0.6,
            "aberration": 0.0}}
        p0 = QWidget(self.host)
        p1 = QWidget(self.host)
        for panel, settings in ((p0, base), (p1, lens)):
            panel._settings = settings
            panel.setGeometry(80, 80, 400, 220)
        self.host.show()
        self.app.processEvents()
        a = self.glass.material(p0, 20).toImage()
        b = self.glass.material(p1, 20).toImage()

        import numpy as np
        aa = self.glass._qimage_to_np(a)[..., :3]
        bb = self.glass._qimage_to_np(b)[..., :3]
        diff = np.abs(aa - bb).mean(axis=2)
        h, w = diff.shape
        center = float(diff[h//3:2*h//3, w//3:2*w//3].mean())
        band = max(2, min(h, w) // 12)
        edge = float(np.concatenate((diff[:band].ravel(), diff[-band:].ravel(),
                                     diff[:, :band].ravel(), diff[:, -band:].ravel())).mean())
        self.assertLessEqual(center, 0.5)
        self.assertGreater(edge, center + 0.15)


    def test_backdrop_shared_cache_and_softening(self):
        import numpy as np
        from PySide6.QtCore import QSize
        s = {"theme": "液态玻璃", "glass": {"wp": "极光", "bright": 0.08}}
        self.glass._CACHE.clear()
        self.glass._BACKDROP_CACHE.clear()
        wall = self.glass.wallpaper(QSize(600, 400), 1.0, settings=s)   # 600×400 物理
        bd1 = self.glass.backdrop(QSize(600, 400), 1.0, settings=s)
        bd2 = self.glass.backdrop(QSize(600, 400), 1.0, settings=s)
        self.assertIs(bd1, bd2)                    # 共享缓存命中
        self.assertEqual(bd1.width(), 300)         # 0.5 分辨率烘焙
        wa = np.asarray(wall.toImage().constBits(), dtype=np.uint8)            .reshape(wall.toImage().bytesPerLine(), -1)[:, :600*4].reshape(400, 600, 4).astype(float)
        ba = np.asarray(bd1.toImage().constBits(), dtype=np.uint8)            .reshape(bd1.toImage().bytesPerLine(), -1)[:, :300*4].reshape(200, 300, 4).astype(float)
        # 饱和提升生效:色斑区平均饱和度(max-min)≥ 壁纸同区 ×1.15
        # (注:硬边检测放在 Task 3 删除地平线带之后——现阶段带边缘必然有梯度)
        wsat = (wa[130:200, 200:340, :3].max(axis=2) -
                wa[130:200, 200:340, :3].min(axis=2)).mean()
        bsat = (ba[65:100, 100:170, :3].max(axis=2) -
                ba[65:100, 100:170, :3].min(axis=2)).mean()
        self.assertGreaterEqual(float(bsat), float(wsat) * 1.15)
        # 提亮生效:backdrop 中心区平均亮度 ≥ 壁纸同区
        wl = float((wa[150:250, 250:350, :3] @ (0.299, 0.587, 0.114)).mean())
        bl = float((ba[75:125, 125:175, :3] @ (0.299, 0.587, 0.114)).mean())
        self.assertGreaterEqual(bl, wl)

    def test_material_pulls_from_shared_backdrop(self):
        s = {"theme": "液态玻璃", "glass": {"wp": "极光", "animated": False}}
        self.glass._CACHE.clear()
        self.glass._BACKDROP_CACHE.clear()
        self.glass.backdrop(QSize(800, 600), 1.0, settings=s)
        panel = QWidget(self.host)
        panel._settings = s
        panel.setGeometry(100, 100, 300, 200)
        self.host.show()
        self.app.processEvents()
        mat = self.glass.material(panel, 12).toImage()
        # 材质中心应来自 backdrop 中心同区域(位移小,颜色接近)
        b = self.glass._BACKDROP_CACHE[
            tuple(sorted(self.glass._BACKDROP_CACHE.keys())[-1])
        ].toImage().pixelColor(125, 100).getRgb()[:3]
        m = mat.pixelColor(mat.width() // 2, mat.height() // 2).getRgb()[:3]
        self.assertLessEqual(sum(abs(a - c) for a, c in zip(b, m)), 60)

    def test_wallpaper_no_hard_edges(self):
        import numpy as np
        from PySide6.QtCore import QSize
        for wp in ("极光", "青雾"):
            s = {"theme": "液态玻璃", "glass": {"wp": wp}}
            self.glass._CACHE.clear()
            img = self.glass.wallpaper(QSize(400, 300), 1.0, settings=s).toImage()
            a = np.asarray(img.constBits(), dtype=np.uint8)                .reshape(img.bytesPerLine(), -1)[:, :400*4].reshape(300, 400, 4).astype(float)
            lum = a[..., :3] @ (0.299, 0.587, 0.114)
            dy = np.abs(np.diff(lum, axis=0))           # 垂直梯度
            self.assertLess(float(dy.max()), 12.0,
                            "%s 存在硬边(最大行间亮度跳变 %.1f)" % (wp, float(dy.max())))

    def test_sculpted_wallpaper_is_bundled_and_has_structure(self):
        from PySide6.QtCore import QSize
        s = {"theme": "液态玻璃", "glass": {"wp": "落日金", "animated": False}}
        img = self.glass.wallpaper(QSize(640, 360), 1.0, settings=s).toImage()
        self.assertEqual((img.width(), img.height()), (640, 360))
        # 丰富的局部纹理是玻璃折射可见的前提，纯渐变无法达到。
        samples = [img.pixelColor(x, y).getRgb()[:3]
                   for x, y in ((80, 70), (560, 70), (80, 285), (560, 285))]
        self.assertGreater(len(set(samples)), 3)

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

    def test_old_optical_settings_reset_but_background_is_preserved(self):
        settings = {"glass": {"blur": 24, "magnify": 0.6,
                              "aberration": 0.3, "fresnel": 2.0,
                              "wp": "图片", "custom": "chosen.jpg",
                              "animated": False}}
        self.assertTrue(self.glass.migrate_glass_settings(settings))
        self.assertEqual(settings["glass"]["blur"], 12.0)
        self.assertEqual(settings["glass"]["wp"], "图片")
        self.assertEqual(settings["glass"]["custom"], "chosen.jpg")
        self.assertFalse(settings["glass"]["animated"])
        self.assertFalse(self.glass.migrate_glass_settings(settings))


if __name__ == "__main__":
    unittest.main()
