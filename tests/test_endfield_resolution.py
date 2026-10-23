# -*- coding: utf-8 -*-
"""endfield_resolution 单元测试:终末地显示模式同步/还原编排,全部用假注册表。

背景(2026-10-23):MaaEnd 宽高比检查要求游戏窗口 16:9;无边框/窗口模式被
任务栏夹成 2560x1380(1.855)导致自动运行整轮失败。sync 暂改独占全屏,
restore 归还用户原值。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import endfield_resolution as er  # noqa: E402


class _FakeReg:
    """假注册表:只有 endfield_resolution 管理的那几个值。"""

    def __init__(self, mode=1, w=2560, h=1440):
        # 默认形态 = 排查时的真实现场:无边框(mode=1) 2560x1440
        self.values = {
            er.W_NAME: w, er.H_NAME: h,
            er.WIN_W_NAME: w, er.WIN_H_NAME: h,
            er.MODE_NAME: mode,
        }
        self.writes = []


class TestSyncRestore(unittest.TestCase):
    def setUp(self):
        self.reg = _FakeReg()
        self._orig = (er._read_values, er._write_values,
                      er._read_state, er._write_state, er._clear_state)
        er._read_values = lambda: dict(self.reg.values)
        er._write_values = lambda vals: (
            self.reg.writes.append(dict(vals)) or
            self.reg.values.update(vals) or True)
        self._state = {}

        def _ws(original, target):
            self._state["v"] = (dict(original), dict(target) if target else None)

        def _rs():
            return self._state.get("v")

        er._write_state = _ws
        er._read_state = _rs
        er._clear_state = lambda: self._state.clear()

    def tearDown(self):
        (er._read_values, er._write_values,
         er._read_state, er._write_state, er._clear_state) = self._orig

    def test_sync_writes_exclusive_mode_and_records_original(self):
        changed, original, msg = er.sync(2560, 1440)
        self.assertTrue(changed)
        self.assertEqual(original, {er.W_NAME: 2560, er.H_NAME: 1440,
                                    er.WIN_W_NAME: 2560, er.WIN_H_NAME: 1440,
                                    er.MODE_NAME: 1})
        self.assertEqual(self.reg.values[er.MODE_NAME], er.MODE_EXCLUSIVE)
        self.assertIn("独占全屏", msg)
        # 状态记录:原值 + 目标值(崩溃兜底用)
        saved_orig, target = self._state["v"]
        self.assertEqual(saved_orig[er.MODE_NAME], 1)
        self.assertEqual(target[er.MODE_NAME], er.MODE_EXCLUSIVE)

    def test_sync_noop_when_already_target(self):
        self.reg.values[er.MODE_NAME] = er.MODE_EXCLUSIVE
        changed, original, _msg = er.sync(2560, 1440)
        self.assertFalse(changed)
        self.assertIsNone(original)
        self.assertEqual(self.reg.writes, [])
        self.assertEqual(self._state, {})

    def test_sync_skips_when_game_running(self):
        changed, original, msg = er.sync(2560, 1440, game_running=True)
        self.assertFalse(changed)
        self.assertIsNone(original)
        self.assertIn("正在运行", msg)
        self.assertEqual(self.reg.writes, [])

    def test_sync_without_registry_is_noop(self):
        self.reg.values = {}
        changed, original, msg = er.sync(2560, 1440)
        self.assertFalse(changed)
        self.assertIsNone(original)
        self.assertEqual(msg, "")

    def test_restore_original_when_untouched(self):
        _changed, original, _msg = er.sync(2560, 1440)
        done, msg = er.restore_original(original)
        self.assertTrue(done)
        self.assertEqual(self.reg.values[er.MODE_NAME], 1)
        self.assertEqual(self._state, {})

    def test_restore_respects_user_change(self):
        _changed, original, _msg = er.sync(2560, 1440)
        # 运行期间用户/游戏把模式改成了别的值:尊重现状,只清记录
        self.reg.values[er.MODE_NAME] = 3
        done, _msg = er.restore_original(original)
        self.assertFalse(done)
        self.assertEqual(self.reg.values[er.MODE_NAME], 3)
        self.assertEqual(self._state, {})

    def test_sync_with_pending_restores_before_recording(self):
        """关键回归:崩溃残留未清时再开跑,原值不被目标值覆盖。"""
        # 模拟上次崩溃现场:注册表停在独占全屏,状态记录里原值是 mode=1
        self.reg.values[er.MODE_NAME] = er.MODE_EXCLUSIVE
        self._state["v"] = ({er.MODE_NAME: 1, er.W_NAME: 2560, er.H_NAME: 1440,
                             er.WIN_W_NAME: 2560, er.WIN_H_NAME: 1440},
                            {er.MODE_NAME: er.MODE_EXCLUSIVE, er.W_NAME: 2560,
                             er.H_NAME: 1440, er.WIN_W_NAME: 2560,
                             er.WIN_H_NAME: 1440})
        changed, original, _msg = er.sync(2560, 1440)
        # 先还原(mode 回 1)再同步(又改回 0),最终记录的原值必须是 1
        self.assertTrue(changed)
        self.assertEqual(original[er.MODE_NAME], 1,
                         "原值必须是用户的 mode=1,不是残留的独占全屏")

    def test_restore_pending_restores_original(self):
        self.reg.values[er.MODE_NAME] = er.MODE_EXCLUSIVE
        self._state["v"] = ({er.MODE_NAME: 1, er.W_NAME: 2560, er.H_NAME: 1440,
                             er.WIN_W_NAME: 2560, er.WIN_H_NAME: 1440},
                            {er.MODE_NAME: er.MODE_EXCLUSIVE, er.W_NAME: 2560,
                             er.H_NAME: 1440, er.WIN_W_NAME: 2560,
                             er.WIN_H_NAME: 1440})
        done, msg = er.restore_pending()
        self.assertTrue(done)
        self.assertEqual(self.reg.values[er.MODE_NAME], 1)
        self.assertEqual(self._state, {})

    def test_restore_pending_noop_without_state(self):
        self.assertEqual(er.restore_pending(), (False, ""))


if __name__ == "__main__":
    unittest.main()
