# -*- coding: utf-8 -*-
"""电源与锁屏辅助(定时任务配套):防自动睡眠、显示器电源、唤醒计时器、锁屏检测。

定时任务的两个前提由这里兜底:

- 睡眠(待机):进程挂起后任何定时器都不会触发。两条路:
    1) SetWaitableTimer(fResume=TRUE) 把「唤醒计时器」指到下一次定时时刻,
       系统到点自动唤醒(与任务计划程序「唤醒计算机」同一机制;需要电源计划
       「允许使用唤醒计时器」,台式机默认允许,笔记本用电池时常被禁用);
    2) 设置项「阻止自动睡眠」→ SetThreadExecutionState(ES_CONTINUOUS |
       ES_SYSTEM_REQUIRED) 让电脑等待期间干脆不自动睡。
- 锁屏:机器仍在跑、程序照常触发,但游戏脚本要**截屏 + 模拟键鼠**,锁屏的
  安全桌面上做不到;Windows 没有正规接口自动解锁。到点检测到锁屏只能
  跳过本次(界面日志里说明),正确用法是保持不锁屏(显示器可以关)。
- 显示器:任务运行期间 ES_DISPLAY_REQUIRED 保持常亮(脚本要截屏);
  任务结束后若长时间无人操作,主动广播 SC_MONITORPOWER 关屏——模拟器等
  残留进程可能顶住系统的空闲关屏(实测 MuMu 残留会让屏幕整夜常亮),
  主动关屏不依赖电源计划的空闲超时,任何键鼠输入即唤醒。

注意:SetThreadExecutionState 是**线程相关**且**整值覆盖**(不是按位叠加),
因此系统保持/显示器保持两个计数器必须合并成一次调用,并在长存线程(主线程)
使用;进程退出后自动失效。ctypes 不可用时全部降级为安全空操作,不拖垮
程序启动(模式同 display_ctrl)。
"""
import datetime
import os
import re
import subprocess
import threading

try:
    import ctypes
    from ctypes import wintypes
except Exception:   # 打包环境缺 ffi DLL 等异常:降级为不可用,不拖垮整个程序启动
    ctypes = None

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
SE_SHUTDOWN_NAME = "SeShutdownPrivilege"
SE_PRIVILEGE_ENABLED = 0x00000002
DESKTOP_SWITCHDESKTOP = 0x0100

HWND_BROADCAST = 0xFFFF
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170

# hold_awake/release_awake、hold_display/release_display 可多处叠加,用计数器管理
_state_lock = threading.RLock()
_awake_count = 0
_display_count = 0
_wake_handle = None


def _sync_execution_state():
    """按当前计数器合成一次 SetThreadExecutionState(系统保持 + 显示器保持)。"""
    if ctypes is None or os.name != "nt":
        return
    flags = ES_CONTINUOUS
    if _awake_count > 0:
        flags |= ES_SYSTEM_REQUIRED
    if _display_count > 0:
        flags |= ES_DISPLAY_REQUIRED
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def hold_awake():
    """申请一次防自动睡眠(可叠加;显示器是否常亮由 display 计数器独立控制)。"""
    global _awake_count
    with _state_lock:
        _awake_count += 1
    _sync_execution_state()


def release_awake():
    """归还一次防自动睡眠;全部归还后恢复系统正常的空闲睡眠。"""
    global _awake_count
    with _state_lock:
        _awake_count = max(0, _awake_count - 1)
    _sync_execution_state()


def awake_hold_count():
    with _state_lock:
        return _awake_count


def hold_display():
    """申请一次保持显示器点亮(任务运行期间脚本要截屏;可叠加)。"""
    global _display_count
    with _state_lock:
        _display_count += 1
    _sync_execution_state()


def release_display():
    """归还一次显示器保持;全部归还后显示器按电源计划正常空闲关屏。"""
    global _display_count
    with _state_lock:
        _display_count = max(0, _display_count - 1)
    _sync_execution_state()


def display_hold_count():
    with _state_lock:
        return _display_count


def input_idle_seconds():
    """距上一次键鼠输入(含脚本模拟输入)的秒数;非 Windows/失败返回 None。"""
    if ctypes is None or os.name != "nt":
        return None
    try:
        class _LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return None
        tick = ctypes.windll.kernel32.GetTickCount()
        # GetTickCount 约 49.7 天回绕,按 32 位无符号差值计算
        delta = (int(tick) - int(lii.dwTime)) & 0xFFFFFFFF
        return delta / 1000.0
    except Exception:
        return None


def video_idle_timeout_sec():
    """电源计划「在此时间后关闭显示」的交流电源超时(秒)。

    0 = 从不熄屏;读取失败/非 Windows 返回 None。等价于
    powercfg /q SCHEME_CURRENT SUB_VIDEO VIDEOIDLE 的「当前交流电源设置
    索引」。输出里还有最小/最大/增量等 0x 行,须按「交流电源/AC」标签行
    精确匹配(中英文系统都覆盖);其余语言返回 None 走通用文案。
    """
    if os.name != "nt":
        return None
    try:
        out = subprocess.run(
            ["powercfg", "/q", "SCHEME_CURRENT", "SUB_VIDEO", "VIDEOIDLE"],
            capture_output=True, timeout=15,
            creationflags=0x08000000)   # CREATE_NO_WINDOW
        raw = out.stdout or b""
        # 中文系统输出是 GBK:中文标签须按 GBK 解码才能匹配;英文系统为
        # ASCII(GBK 兼容)。两种编码各试一遍。
        for enc in ("gbk", "utf-8"):
            m = re.search(
                r"(?:交流电源设置索引|AC Power Setting Index)[^\r\n]*?"
                r"0x([0-9a-fA-F]+)",
                raw.decode(enc, "replace"))
            if m:
                return int(m.group(1), 16)
    except Exception:
        pass
    return None


def turn_display_off():
    """主动关闭显示器(任何键鼠输入即唤醒);返回是否已发送请求。

    广播 SC_MONITORPOWER,不依赖电源计划的空闲关屏超时,即使有进程持有
    ES_DISPLAY_REQUIRED 也能立即生效;个别虚拟/间接显示驱动可能不响应。
    任务运行期间不要调用(脚本需要截屏)。
    """
    if ctypes is None or os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        res = user32.PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND,
                                  SC_MONITORPOWER, 2)
        return bool(res)
    except Exception:
        return False


def is_session_locked():
    """当前输入桌面是否为锁屏/安全桌面(Winlogon)。

    OpenInputDesktop 打不开「输入桌面」说明输入桌面是安全桌面(已锁屏)。
    """
    if ctypes is None or os.name != "nt":
        return False
    try:
        h = ctypes.windll.user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
        if not h:
            return True
        ctypes.windll.user32.CloseDesktop(h)
        return False
    except Exception:
        return False


def _enable_shutdown_privilege():
    """启用 SeShutdownPrivilege(fResume 唤醒需要);失败不阻断,可能本已启用。"""
    try:
        adv = ctypes.windll.advapi32
        k32 = ctypes.windll.kernel32
        TOKEN_ADJUST_PRIVILEGES = 0x0020
        TOKEN_QUERY = 0x0008
        token = wintypes.HANDLE()
        if not adv.OpenProcessToken(k32.GetCurrentProcess(),
                                    TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
                                    ctypes.byref(token)):
            return
        try:
            luid = wintypes.LUID()
            if not adv.LookupPrivilegeValueW(None, SE_SHUTDOWN_NAME,
                                             ctypes.byref(luid)):
                return

            class _TokenPrivileges(ctypes.Structure):
                _fields_ = [("Count", wintypes.DWORD),
                            ("Luid", wintypes.LUID),
                            ("Attr", wintypes.DWORD)]

            tp = _TokenPrivileges(1, luid, SE_PRIVILEGE_ENABLED)
            adv.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
        finally:
            k32.CloseHandle(token)
    except Exception:
        pass


def arm_wake_timer(when):
    """把系统「唤醒计时器」指到 when,到点把睡眠/休眠中的电脑唤醒。

    返回 (是否成功, 说明)。when 为 None/已过/非 datetime → 取消现有唤醒并
    返回 (False, 说明)。计时器设置成功但电源计划禁用唤醒计时器(笔记本电池
    常见)时系统不会真正唤醒,调用方需在文档/日志中提示该前提。
    """
    global _wake_handle
    if ctypes is None or os.name != "nt":
        return (False, "仅支持 Windows")
    with _state_lock:
        if not isinstance(when, datetime.datetime):
            cancel_wake_timer()
            return (False, "未设置唤醒时刻")
        delay = (when - datetime.datetime.now()).total_seconds()
        if delay <= 0:
            cancel_wake_timer()
            return (False, "唤醒时刻已过去")
        _enable_shutdown_privilege()
        if not _wake_handle:
            _wake_handle = ctypes.windll.kernel32.CreateWaitableTimerW(
                None, False, None)
            if not _wake_handle:
                _wake_handle = None
                return (False, "创建唤醒计时器失败")
        # 负数 = 相对时刻,单位 100ns;最后一参 True = fResume(可从睡眠唤醒)
        due = ctypes.c_longlong(-int(delay * 10_000_000))
        if not ctypes.windll.kernel32.SetWaitableTimer(
                _wake_handle, ctypes.byref(due), 0, None, None, True):
            err = ctypes.windll.kernel32.GetLastError()
            return (False, "设置唤醒计时器失败（错误码 %s）" % err)
        return (True, "已设置 %s 自动唤醒" % when.strftime("%m-%d %H:%M"))


def cancel_wake_timer():
    """取消已设置的唤醒计时器(关闭句柄即失效)。"""
    global _wake_handle
    if ctypes is None or os.name != "nt":
        return
    with _state_lock:
        if _wake_handle:
            try:
                ctypes.windll.kernel32.CancelWaitableTimer(_wake_handle)
                ctypes.windll.kernel32.CloseHandle(_wake_handle)
            except Exception:
                pass
            _wake_handle = None
