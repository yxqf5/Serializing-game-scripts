# -*- coding: utf-8 -*-
"""game_resolution 单元测试:原神注册表分辨率同步/还原编排逻辑,全部用假注册表。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import game_resolution  # noqa: E402


class _FakeReg:
    """假注册表:一个键,Screenmanager 宽高两个值。"""

    def __init__(self, w=2560, h=1600):
        self.values = {"W": w, "H": h}
        self.writes = []

    def set(self, w, h):
        self.values["W"], self.values["H"] = int(w), int(h)


class TestSyncRestore(unittest.TestCase):
    def setUp(self):
        self.reg = _FakeReg()
        self._orig = (game_resolution._read_wh, game_resolution._write_wh,
                      game_resolution._read_state, game_resolution._write_state,
                      game_resolution._clear_state)
        game_resolution._read_wh = lambda: (
            (r"Software\miHoYo\原神", self.reg.values["W"], self.reg.values["H"])
            if self.reg is not None else None)
        game_resolution._write_wh = lambda path, w, h: (
            self.reg.writes.append((w, h)) or self.reg.set(w, h) or True)
        self._state = {}
        game_resolution._read_state = lambda: self._state.get("v")
        game_resolution._write_state = lambda w, h: self._state.update(v=(w, h))
        game_resolution._clear_state = lambda: self._state.clear()

    def tearDown(self):
        (game_resolution._read_wh, game_resolution._write_wh,
         game_resolution._read_state, game_resolution._write_state,
         game_resolution._clear_state) = self._orig

    def test_sync_writes_and_records_original(self):
        changed, original, msg = game_resolution.sync(2560, 1440)
        self.assertTrue(changed)
        self.assertEqual(original, (2560, 1600))
        self.assertEqual(self.reg.values["H"], 1440)
        self.assertEqual(self._state["v"], (2560, 1600))
        self.assertIn("暂改为", msg)

    def test_sync_noop_when_already_target(self):
        self.reg.set(2560, 1440)
        self._state["v"] = (3000, 2000)   # 残留记录应被清掉
        changed, original, msg = game_resolution.sync(2560, 1440)
        self.assertFalse(changed)
        self.assertIsNone(original)
        self.assertEqual(self.reg.writes, [])
        self.assertEqual(self._state, {})

    def test_sync_skips_when_game_running(self):
        changed, original, msg = game_resolution.sync(2560, 1440, game_running=True)
        self.assertFalse(changed)
        self.assertIsNone(original)
        self.assertEqual(self.reg.writes, [])
        self.assertIn("正在运行", msg)

    def test_sync_noop_without_config(self):
        self.reg = None   # 模拟没装原神/无注册表键
        changed, original, msg = game_resolution.sync(2560, 1440)
        self.assertFalse(changed)
        self.assertIsNone(original)
        self.assertEqual(msg, "")

    def test_restore_original_when_untouched(self):
        game_resolution.sync(2560, 1440)
        self.reg.set(2560, 1440)   # 游戏没自行改写,仍是我们写入的值
        done, msg = game_resolution.restore_original((2560, 1600),
                                                     synced_wh=(2560, 1440))
        self.assertTrue(done)
        self.assertEqual(self.reg.values["H"], 1600)
        self.assertEqual(self._state, {})

    def test_restore_respects_game_written_value(self):
        game_resolution.sync(2560, 1440)
        self.reg.set(1920, 1080)   # 游戏退出时自己写了别的值
        done, msg = game_resolution.restore_original((2560, 1600),
                                                     synced_wh=(2560, 1440))
        self.assertFalse(done)
        self.assertEqual(self.reg.values["H"], 1080)   # 不覆盖游戏写的
        self.assertEqual(self._state, {})


if __name__ == "__main__":
    unittest.main()
