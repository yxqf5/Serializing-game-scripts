# -*- coding: utf-8 -*-
"""Keep the packaged desktop assistant outside a short-lived launcher's Job.

Only jobs explicitly allowing breakaway AND killing children on close qualify.
The launcher keeps running if the replacement cannot be verified outside all
jobs.  A one-shot child waits for its parent to exit before acquiring the GUI's
single-instance lock; it never launches another replacement.
"""
from dataclasses import dataclass
import os
import subprocess
import sys


JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
HANDOFF_ENV = "_GAME_ASSISTANT_JOB_HANDOFF_PARENT"
HANDOFF_TIMEOUT_MS = 10000


@dataclass(frozen=True)
class JobInfo:
    in_job: bool
    limit_flags: int = 0


def _kernel32():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE,
                                     ctypes.POINTER(wintypes.BOOL)]
    kernel.IsProcessInJob.restype = wintypes.BOOL
    kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                 wintypes.LPVOID, wintypes.DWORD,
                                                 ctypes.POINTER(wintypes.DWORD)]
    kernel.QueryInformationJobObject.restype = wintypes.BOOL
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def process_in_job(process_handle=None):
    """Whether a process belongs to ANY Job, including an enclosing Job."""
    import ctypes
    from ctypes import wintypes

    kernel = _kernel32()
    answer = wintypes.BOOL()
    handle = (kernel.GetCurrentProcess() if process_handle is None
              else process_handle)
    if not kernel.IsProcessInJob(handle, None, ctypes.byref(answer)):
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(answer.value)


def current_job_info():
    """Read the current process's innermost Job limits, without changing them."""
    if os.name != "nt":
        return JobInfo(False)
    if not process_in_job():
        return JobInfo(False)
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    limits = ExtendedLimits()
    if not _kernel32().QueryInformationJobObject(
            None, 9, ctypes.byref(limits), ctypes.sizeof(limits), None):
        raise ctypes.WinError(ctypes.get_last_error())
    return JobInfo(True, int(limits.BasicLimitInformation.LimitFlags))


def _wait_parent_exit(parent_pid):
    """Hold the replacement before GUI startup until the first process exits."""
    import ctypes

    kernel = _kernel32()
    handle = kernel.OpenProcess(0x00100000, False, parent_pid)  # SYNCHRONIZE
    if not handle:
        error = ctypes.get_last_error()
        if error == 87:  # ERROR_INVALID_PARAMETER: parent has already exited.
            return True
        raise ctypes.WinError(error)
    try:
        result = kernel.WaitForSingleObject(handle, HANDOFF_TIMEOUT_MS)
        if result == 0:  # WAIT_OBJECT_0
            return True
        if result == 258:  # WAIT_TIMEOUT
            return False
        raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def _write_log(log, message):
    try:
        if log is not None:
            log(message)
    except Exception:
        pass


def _stop_rejected_child(child, log):
    try:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=2)
    except Exception as exc:
        _write_log(log, "Job 交接子进程清理失败：%s" % exc)


def maybe_relaunch_outside_kill_job(*, frozen=None, smoke=False, argv=None,
                                   log=None):
    """Return True only when this process must exit immediately with code 0.

    ``argv`` contains application arguments WITHOUT the executable.  Call this
    before creating QApplication or the single-instance server.  Source runs,
    smoke runs, non-Windows, and jobs not explicitly allowing breakaway remain
    unchanged.  No elevation, Job mutation, watchdog, or retry is performed.
    """
    if (os.name != "nt" or smoke or
            not (getattr(sys, "frozen", False) if frozen is None else frozen)):
        return False

    handoff_parent = os.environ.pop(HANDOFF_ENV, None)
    if handoff_parent is not None:
        # A replacement may never relaunch itself, even inside a nested Job.
        try:
            parent_pid = int(handoff_parent)
            if parent_pid <= 0 or parent_pid == os.getpid():
                raise ValueError("无效的交接父进程")
            if process_in_job():
                _write_log(log, "Job 交接取消：子进程仍处于 Job，禁止再次重启。")
                return True
            if not _wait_parent_exit(parent_pid):
                _write_log(log, "Job 交接取消：等待父进程退出超时，禁止重复实例。")
                return True
            _write_log(log, "Job 交接成功：本进程已脱离启动器 Job，继续启动。")
            return False
        except Exception as exc:
            _write_log(log, "Job 交接取消：%s；禁止再次重启。" % exc)
            return True

    try:
        info = current_job_info()
    except Exception as exc:
        _write_log(log, "无法读取启动器 Job：%s；保留当前进程。" % exc)
        return False
    required = (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE |
                JOB_OBJECT_LIMIT_BREAKAWAY_OK)
    if not info.in_job or info.limit_flags & required != required:
        return False

    child = None
    try:
        env = os.environ.copy()
        env[HANDOFF_ENV] = str(os.getpid())
        # This is a new application instance, not a PyInstaller worker.  The
        # bootloader must reset its private process-level state for a child
        # intended to outlive this process.
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        args = list(sys.argv[1:] if argv is None else argv)
        _write_log(log, "检测到启动器 Job flags=0x%x；尝试一次脱离交接。" %
                   info.limit_flags)
        child = subprocess.Popen(
            [sys.executable, *args], env=env, close_fds=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=CREATE_BREAKAWAY_FROM_JOB)
        if process_in_job(int(child._handle)):
            raise RuntimeError("子进程仍处于 Job（可能存在外层 Job）")
        if child.poll() is not None:
            raise RuntimeError("子进程已提前退出，退出码 %s" % child.returncode)
        _write_log(log, "已验证交接子进程 PID %s 脱离所有 Job；当前进程退出。" %
                   child.pid)
        return True
    except Exception as exc:
        if child is not None:
            _stop_rejected_child(child, log)
        _write_log(log, "Job 脱离失败：%s；保留当前进程继续启动。" % exc)
        return False
