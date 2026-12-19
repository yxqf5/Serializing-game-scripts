# -*- coding: utf-8 -*-
"""game_resolution 单元测试:原神注册表分辨率同步/还原编排逻辑,全部用假注册表。"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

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
        isolated = tempfile.TemporaryDirectory()
        self.addCleanup(isolated.cleanup)
        state_patch = patch.object(game_resolution, "STATE_FILE",
                                  os.path.join(isolated.name, "state.json"))
        state_patch.start()
        self.addCleanup(state_patch.stop)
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
        game_resolution._write_state = lambda original, target: \
            (self._state.update(v=(tuple(original), tuple(target))) or True)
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
        self.assertEqual(self._state["v"], ((2560, 1600), (2560, 1440)))
        self.assertIn("暂改为", msg)

    def test_state_is_durable_before_registry_changes(self):
        original_write = game_resolution._write_wh

        def checked_write(path, w, h):
            self.assertEqual(self._state.get("v"), ((2560, 1600), (2560, 1440)))
            return original_write(path, w, h)

        game_resolution._write_wh = checked_write
        self.assertTrue(game_resolution.sync(2560, 1440)[0])

    def test_state_write_failure_never_changes_registry(self):
        game_resolution._write_state = lambda original, target: False
        changed, _original, msg = game_resolution.sync(2560, 1440)
        self.assertFalse(changed)
        self.assertIn("记录", msg)
        self.assertEqual(self.reg.writes, [])

    def test_partial_registry_write_preserves_recovery_state(self):
        def partial_write(path, w, h):
            if (w, h) == (1920, 1080):
                self.reg.values["W"] = 1920  # 宽度写入成功，高度写入失败
            return False

        game_resolution._write_wh = partial_write
        changed, _original, _msg = game_resolution.sync(1920, 1080)
        self.assertFalse(changed)
        self.assertEqual((self.reg.values["W"], self.reg.values["H"]), (1920, 1600))
        self.assertEqual(self._state["v"], ((2560, 1600), (1920, 1080)))
        game_resolution._write_wh = lambda path, w, h: self.reg.set(w, h) or True
        self.assertTrue(game_resolution.restore_pending()[0])
        self.assertEqual((self.reg.values["W"], self.reg.values["H"]), (2560, 1600))

    def test_sync_noop_when_already_target(self):
        self.reg.set(2560, 1440)
        self._state.clear()   # 无残留记录:已在目标值,纯 no-op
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


class TestRestorePending(unittest.TestCase):
    """崩溃兜底:进程被强杀/断电后,启动时按状态记录恢复注册表。"""

    def setUp(self):
        isolated = tempfile.TemporaryDirectory()
        self.addCleanup(isolated.cleanup)
        state_patch = patch.object(game_resolution, "STATE_FILE",
                                  os.path.join(isolated.name, "state.json"))
        state_patch.start()
        self.addCleanup(state_patch.stop)
        self.reg = _FakeReg()
        self._orig = (game_resolution._read_wh, game_resolution._write_wh,
                      game_resolution._read_state, game_resolution._write_state,
                      game_resolution._clear_state)
        game_resolution._read_wh = lambda: (
            r"Software\miHoYo\原神", self.reg.values["W"], self.reg.values["H"])
        game_resolution._write_wh = lambda path, w, h: (
            self.reg.writes.append((w, h)) or self.reg.set(w, h) or True)
        self._state = {}
        game_resolution._read_state = lambda: self._state.get("v")
        game_resolution._write_state = lambda original, target: \
            (self._state.update(v=(tuple(original), tuple(target))) or True)
        game_resolution._clear_state = lambda: self._state.clear()

    def tearDown(self):
        (game_resolution._read_wh, game_resolution._write_wh,
         game_resolution._read_state, game_resolution._write_state,
         game_resolution._clear_state) = self._orig

    def test_no_pending_state_is_noop(self):
        self.assertEqual(game_resolution.restore_pending(), (False, ""))

    def test_pending_state_restores_original(self):
        # 上次 sync 把 2560x1600 改成 2560x1440 后崩溃:注册表停在 1440
        self.reg.set(2560, 1440)
        self._state["v"] = ((2560, 1600), (2560, 1440))
        done, msg = game_resolution.restore_pending()
        self.assertTrue(done)
        self.assertEqual((self.reg.values["W"], self.reg.values["H"]), (2560, 1600))
        self.assertEqual(self._state, {})
        self.assertIn("未正常收尾", msg)

    def test_pending_state_respects_user_change(self):
        # 崩溃后用户在游戏里自行改成了别的值:尊重现状,只清记录
        self.reg.set(1920, 1080)
        self._state["v"] = ((2560, 1600), (2560, 1440))
        done, msg = game_resolution.restore_pending()
        self.assertFalse(done)
        self.assertEqual((self.reg.values["W"], self.reg.values["H"]), (1920, 1080))
        self.assertEqual(self._state, {})

    def test_legacy_state_without_target_restores_unconditionally(self):
        # 旧格式记录没有目标值:直接还原(与 display_ctrl 恢复语义一致)
        self.reg.set(2560, 1440)
        self._state["v"] = ((2560, 1600), None)
        done, _msg = game_resolution.restore_pending()
        self.assertTrue(done)
        self.assertEqual((self.reg.values["W"], self.reg.values["H"]), (2560, 1600))

    def test_sync_with_pending_restores_before_recording_original(self):
        """关键回归:崩溃残留未清时再开跑,原分辨率不被运行分辨率覆盖。"""
        self.reg.set(2560, 1440)                       # 崩溃后停在运行分辨率
        self._state["v"] = ((2560, 1600), (2560, 1440))  # 上次的原始值+目标值
        changed, original, _msg = game_resolution.sync(2560, 1440)
        self.assertTrue(changed)
        self.assertEqual(original, (2560, 1600),
                         "原始值必须是用户的 2560x1600,不是残留的 2560x1440")
        self.assertEqual(self._state["v"], ((2560, 1600), (2560, 1440)))

    def test_failed_pending_restore_keeps_original_and_stops_sync(self):
        self.reg.set(2560, 1440)
        self._state["v"] = ((2560, 1600), (2560, 1440))
        game_resolution._write_wh = lambda path, w, h: False
        changed, _original, msg = game_resolution.sync(2560, 1440)
        self.assertFalse(changed)
        self.assertIn("恢复", msg)
        self.assertEqual(self._state["v"], ((2560, 1600), (2560, 1440)))


if __name__ == "__main__":
    unittest.main()
