# -*- coding: utf-8 -*-
"""电源与锁屏辅助:防睡眠计数器 / 唤醒计时器 / 锁屏检测(Windows 真机行为)。"""
import datetime
import os
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import power_ctrl as pc


class TestAwakeCounter(unittest.TestCase):
    def tearDown(self):
        while pc.awake_hold_count():
            pc.release_awake()
        while pc.display_hold_count():
            pc.release_display()

    def test_hold_release_round_trip(self):
        self.assertEqual(pc.awake_hold_count(), 0)
        pc.hold_awake()
        pc.hold_awake()
        self.assertEqual(pc.awake_hold_count(), 2)
        pc.release_awake()
        self.assertEqual(pc.awake_hold_count(), 1)
        pc.release_awake()
        self.assertEqual(pc.awake_hold_count(), 0)

    def test_release_below_zero_clamped(self):
        pc.release_awake()
        self.assertEqual(pc.awake_hold_count(), 0)


class TestDisplayHold(unittest.TestCase):
    def tearDown(self):
        while pc.display_hold_count():
            pc.release_display()
        while pc.awake_hold_count():
            pc.release_awake()

    def test_display_hold_round_trip(self):
        self.assertEqual(pc.display_hold_count(), 0)
        pc.hold_display()
        pc.hold_display()
        self.assertEqual(pc.display_hold_count(), 2)
        pc.release_display()
        self.assertEqual(pc.display_hold_count(), 1)
        pc.release_display()
        self.assertEqual(pc.display_hold_count(), 0)

    @unittest.skipIf(os.name != "nt" or pc.ctypes is None,
                     "SetThreadExecutionState 仅 Windows 可用")
    def test_awake_and_display_flags_merge(self):
        """SetThreadExecutionState 是整值覆盖:两个计数器必须合并生效,
        归还显示器后系统保持不得被连带清掉(回归 09-14 关屏修复)。
        该 API 的返回值是调用前的旧线程状态,用它来观测。"""
        k32 = pc.ctypes.windll.kernel32
        k32.SetThreadExecutionState.restype = pc.ctypes.c_uint
        CONT = pc.ES_CONTINUOUS
        pc.hold_awake()
        pc.hold_display()
        prev = k32.SetThreadExecutionState(CONT)   # 观测并临时复位
        self.assertTrue(prev & pc.ES_SYSTEM_REQUIRED)
        self.assertTrue(prev & pc.ES_DISPLAY_REQUIRED)
        pc.release_display()
        prev = k32.SetThreadExecutionState(CONT)
        self.assertTrue(prev & pc.ES_SYSTEM_REQUIRED)     # 系统保持仍在
        self.assertFalse(prev & pc.ES_DISPLAY_REQUIRED)   # 显示器保持已清
        pc.release_awake()
        prev = k32.SetThreadExecutionState(CONT)
        self.assertFalse(prev & (pc.ES_SYSTEM_REQUIRED | pc.ES_DISPLAY_REQUIRED))


class TestInputIdleAndDisplayOff(unittest.TestCase):
    def test_input_idle_seconds_type(self):
        v = pc.input_idle_seconds()
        self.assertTrue(v is None or (isinstance(v, (int, float)) and v >= 0))

    def test_turn_display_off_degrade(self):
        # 真机不能在测试里真关屏:把 os.name 临时改成非 Windows 只验证降级路径
        orig = pc.os.name
        try:
            pc.os.name = "posix"   # type: ignore[misc]
            self.assertFalse(pc.turn_display_off())
        finally:
            pc.os.name = orig

    def test_video_idle_timeout_sec(self):
        # Windows 上应返回 int(秒,0=从不);不假设本机电源计划的具体值。
        # 非 Windows 返回 None。只验证类型,不锁定具体机器的配置值。
        v = pc.video_idle_timeout_sec()
        self.assertTrue(v is None or (isinstance(v, int) and v >= 0))
        if os.name == "nt" and pc.ctypes is not None:
            self.assertIsNotNone(v)
            self.assertGreaterEqual(v, 0)


class TestWakeTimer(unittest.TestCase):
    def tearDown(self):
        pc.cancel_wake_timer()

    def test_none_and_past_cancel(self):
        ok, msg = pc.arm_wake_timer(None)
        self.assertFalse(ok)
        ok, msg = pc.arm_wake_timer(datetime.datetime.now() - datetime.timedelta(hours=1))
        self.assertFalse(ok)

    def test_invalid_type_cancel(self):
        ok, msg = pc.arm_wake_timer("04:00")
        self.assertFalse(ok)

    def test_arm_future_timer(self):
        # 真机路径:Users 组默认持有 SeShutdownPrivilege,应能设置成功
        ok, msg = pc.arm_wake_timer(
            datetime.datetime.now() + datetime.timedelta(hours=1))
        if os.name == "nt" and pc.ctypes is not None:
            self.assertTrue(ok, msg)
        else:
            self.assertFalse(ok)
        # 重新设置(重臂同一句柄)与取消都应安全
        ok, _ = pc.arm_wake_timer(
            datetime.datetime.now() + datetime.timedelta(hours=2))
        if os.name == "nt" and pc.ctypes is not None:
            self.assertTrue(ok)
        pc.cancel_wake_timer()

    def test_cancel_without_arm_safe(self):
        pc.cancel_wake_timer()
        pc.cancel_wake_timer()


class TestLockDetection(unittest.TestCase):
    def test_returns_bool(self):
        self.assertIsInstance(pc.is_session_locked(), bool)


if __name__ == "__main__":
    unittest.main()
