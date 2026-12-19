# -*- coding: utf-8 -*-
"""endfield_resolution 单元测试:终末地显示模式同步/还原编排,全部用假注册表。

自动运行用带边距的 16:9 窗口，退出后还原用户显示设置。
"""
import os
import sys
import tempfile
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
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(setattr, er, "STATE_FILE", er.STATE_FILE)
        er.STATE_FILE = os.path.join(temp.name, "endfield_state.json")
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
            return True

        def _rs():
            return self._state.get("v")

        er._write_state = _ws
        er._read_state = _rs
        er._clear_state = lambda: self._state.clear()

    def tearDown(self):
        (er._read_values, er._write_values,
         er._read_state, er._write_state, er._clear_state) = self._orig

    def test_sync_writes_windowed_mode_and_records_original(self):
        changed, original, msg = er.sync(2560, 1440)
        self.assertTrue(changed)
        self.assertEqual(original, {er.W_NAME: 2560, er.H_NAME: 1440,
                                    er.WIN_W_NAME: 2560, er.WIN_H_NAME: 1440,
                                    er.MODE_NAME: 1})
        self.assertEqual(self.reg.values[er.MODE_NAME], er.MODE_WINDOWED)
        self.assertIn("窗口模式", msg)
        # 状态记录:原值 + 目标值(崩溃兜底用)
        saved_orig, target = self._state["v"]
        self.assertEqual(saved_orig[er.MODE_NAME], 1)
        self.assertEqual(target[er.MODE_NAME], er.MODE_WINDOWED)

    def test_state_is_durable_before_registry_changes(self):
        original_write = er._write_values

        def checked_write(values):
            self.assertIn("v", self._state)
            self.assertEqual(self._state["v"][0][er.MODE_NAME], 1)
            return original_write(values)

        er._write_values = checked_write
        self.assertTrue(er.sync(2560, 1440)[0])

    def test_state_write_failure_never_changes_registry(self):
        er._write_state = lambda original, target: False
        changed, _original, msg = er.sync(2560, 1440)
        self.assertFalse(changed)
        self.assertIn("记录", msg)
        self.assertEqual(self.reg.writes, [])

    def test_partial_registry_write_preserves_recovery_state(self):
        def partial_write(values):
            if values.get(er.MODE_NAME) == er.MODE_WINDOWED:
                self.reg.values[er.MODE_NAME] = er.MODE_WINDOWED
            return False

        er._write_values = partial_write
        changed, _original, _msg = er.sync(1920, 1080)
        self.assertFalse(changed)
        self.assertEqual(self.reg.values[er.MODE_NAME], er.MODE_WINDOWED)
        self.assertEqual(self._state["v"][0][er.MODE_NAME], 1)
        er._write_values = lambda values: self.reg.values.update(values) or True
        self.assertTrue(er.restore_pending()[0])
        self.assertEqual(self.reg.values[er.MODE_NAME], 1)

    def test_sync_noop_when_already_target(self):
        self.reg.values[er.MODE_NAME] = er.MODE_WINDOWED
        changed, original, _msg = er.sync(2560, 1440)
        self.assertFalse(changed)
        self.assertIsNone(original)
        self.assertEqual(self.reg.writes, [])
        self.assertEqual(self._state, {})

    def test_sync_and_restore_native_video_settings(self):
        self.reg.values.update({er.VIDEO_MODE_NAME: 1,
                                er.VIDEO_W_NAME: 2560, er.VIDEO_H_NAME: 1440})
        changed, original, _msg = er.sync(1920, 1080)
        self.assertTrue(changed)
        self.assertEqual(self.reg.values[er.VIDEO_MODE_NAME], 0)
        self.assertEqual(self.reg.values[er.VIDEO_W_NAME], 1920)
        self.assertEqual(self.reg.values[er.VIDEO_H_NAME], 1080)
        self.assertTrue(er.restore_original(original)[0])
        self.assertEqual(self.reg.values[er.VIDEO_MODE_NAME], 1)
        self.assertEqual(self.reg.values[er.VIDEO_W_NAME], 2560)
        self.assertEqual(self.reg.values[er.VIDEO_H_NAME], 1440)

    def test_window_size_leaves_room_for_taskbar_and_frame(self):
        self.assertEqual(er.window_size((2560, 1440)), (1920, 1080))
        self.assertEqual(er.window_size((2560, 1600)), (1920, 1080))
        self.assertEqual(er.window_size((1920, 1080)), (1600, 900))
        self.assertEqual(er.window_size((1600, 900)), (1280, 720))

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
        self.reg.values[er.MODE_NAME] = 0
        done, _msg = er.restore_original(original)
        self.assertFalse(done)
        self.assertEqual(self.reg.values[er.MODE_NAME], 0)
        self.assertEqual(self._state, {})

    def test_window_size_rewrite_does_not_block_fullscreen_restore(self):
        """游戏自行保存窗口大小,不应阻止归还原来的全屏模式。"""
        _changed, original, _msg = er.sync(2560, 1440)
        self.reg.values[er.WIN_H_NAME] = 1380
        done, msg = er.restore_original(original)
        self.assertTrue(done)
        self.assertEqual(self.reg.values[er.MODE_NAME], 1)
        self.assertEqual(self.reg.values[er.WIN_H_NAME], 1380)
        self.assertNotIn("用户手动", msg)
        self.assertEqual(self._state, {})

    def test_core_conflict_does_not_block_window_size_restore(self):
        self.reg.values[er.WIN_W_NAME] = 1920
        self.reg.values[er.WIN_H_NAME] = 1080
        _changed, original, _msg = er.sync(2560, 1440)
        self.reg.values[er.MODE_NAME] = 0
        done, msg = er.restore_original(original)
        self.assertTrue(done)
        self.assertEqual(self.reg.values[er.MODE_NAME], 0)
        self.assertEqual(self.reg.values[er.WIN_W_NAME], 1920)
        self.assertEqual(self.reg.values[er.WIN_H_NAME], 1080)
        self.assertIn("运行期间", msg)
        self.assertNotIn("用户手动", msg)
        self.assertEqual(self._state, {})

    def test_restore_failure_retains_only_safe_groups_for_retry(self):
        """部分写入失败后只重试安全组，旧 original 不能复活冲突字段。"""
        _changed, original, _msg = er.sync(1920, 1080)
        self.reg.values[er.WIN_H_NAME] = 1000

        def partial_restore(values):
            self.assertEqual(set(values), {er.MODE_NAME, er.W_NAME, er.H_NAME})
            self.assertEqual(set(self._state["v"][0]), {er.MODE_NAME, er.W_NAME, er.H_NAME},
                             "必须先保存已剔除窗口冲突的恢复记录")
            self.reg.values[er.MODE_NAME] = values[er.MODE_NAME]
            return False

        er._write_values = partial_restore
        done, msg = er.restore_original(original)
        self.assertFalse(done)
        self.assertIn("剩余恢复记录", msg)
        self.assertEqual(set(self._state["v"][0]), {er.MODE_NAME, er.W_NAME, er.H_NAME})
        self.assertEqual(set(self._state["v"][1]), {er.MODE_NAME, er.W_NAME, er.H_NAME})
        self.assertEqual(self.reg.values[er.MODE_NAME], 1)
        # 即使冲突字段随后恰好变回目标值，重试也不能再把它恢复成旧值。
        self.reg.values[er.WIN_H_NAME] = 1080
        er._write_values = lambda values: self.reg.values.update(values) or True
        self.assertTrue(er.restore_original(original)[0])
        self.assertEqual(self.reg.values[er.H_NAME], 1440)
        self.assertEqual(self.reg.values[er.WIN_H_NAME], 1080)
        self.assertEqual(self._state, {})

    def test_pending_core_conflict_is_removed_before_failed_window_restore(self):
        _changed, _original, _msg = er.sync(1920, 1080)
        self.reg.values[er.MODE_NAME] = 0
        er._write_values = lambda values: False
        self.assertFalse(er.restore_pending()[0])
        self.assertEqual(set(self._state["v"][0]), set(er.WINDOW_NAMES))
        self.assertEqual(set(self._state["v"][1]), set(er.WINDOW_NAMES))
        self.reg.values[er.MODE_NAME] = er.MODE_WINDOWED
        er._write_values = lambda values: self.reg.values.update(values) or True
        self.assertTrue(er.restore_pending()[0])
        self.assertEqual(self.reg.values[er.MODE_NAME], er.MODE_WINDOWED)
        self.assertEqual(self.reg.values[er.H_NAME], 1080)
        self.assertEqual(self.reg.values[er.WIN_H_NAME], 1440)
        self.assertEqual(self._state, {})

    def test_pending_window_rewrite_still_restores_core(self):
        er.sync(1920, 1080)
        self.reg.values[er.WIN_H_NAME] = 1000
        done, msg = er.restore_pending()
        self.assertTrue(done)
        self.assertEqual(self.reg.values[er.MODE_NAME], 1)
        self.assertEqual(self.reg.values[er.H_NAME], 1440)
        self.assertEqual(self.reg.values[er.WIN_H_NAME], 1000)
        self.assertIn("运行期间", msg)
        self.assertEqual(self._state, {})

    def test_failed_pruned_state_save_never_changes_registry(self):
        er.sync(1920, 1080)
        self.reg.values[er.WIN_H_NAME] = 1000
        self.reg.writes.clear()
        er._write_state = lambda original, target: False
        done, msg = er.restore_pending()
        self.assertFalse(done)
        self.assertIn("恢复记录", msg)
        self.assertEqual(self.reg.writes, [])
        self.assertEqual(self.reg.values[er.MODE_NAME], er.MODE_WINDOWED)

    def test_sync_with_pending_restores_before_recording(self):
        """关键回归:崩溃残留未清时再开跑,原值不被目标值覆盖。"""
        # 模拟上次崩溃现场:注册表停在独占全屏,状态记录里原值是 mode=1
        self.reg.values[er.MODE_NAME] = 0
        self._state["v"] = ({er.MODE_NAME: 1, er.W_NAME: 2560, er.H_NAME: 1440,
                             er.WIN_W_NAME: 2560, er.WIN_H_NAME: 1440},
                            {er.MODE_NAME: 0, er.W_NAME: 2560,
                             er.H_NAME: 1440, er.WIN_W_NAME: 2560,
                             er.WIN_H_NAME: 1440})
        changed, original, _msg = er.sync(2560, 1440)
        # 先还原(mode 回 1)再同步(又改回 0),最终记录的原值必须是 1
        self.assertTrue(changed)
        self.assertEqual(original[er.MODE_NAME], 1,
                         "原值必须是用户的 mode=1,不是残留的独占全屏")

    def test_failed_pending_restore_keeps_original_and_stops_sync(self):
        self.reg.values[er.MODE_NAME] = 0
        self._state["v"] = ({er.MODE_NAME: 1}, {er.MODE_NAME: 0})
        er._write_values = lambda values: False
        changed, _original, msg = er.sync(2560, 1440)
        self.assertFalse(changed)
        self.assertTrue("恢复" in msg or "还原" in msg)
        self.assertEqual(self._state["v"][0][er.MODE_NAME], 1)

    def test_restore_pending_restores_original(self):
        self.reg.values[er.MODE_NAME] = 0
        self._state["v"] = ({er.MODE_NAME: 1, er.W_NAME: 2560, er.H_NAME: 1440,
                             er.WIN_W_NAME: 2560, er.WIN_H_NAME: 1440},
                            {er.MODE_NAME: 0, er.W_NAME: 2560,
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
