# -*- coding: utf-8 -*-
"""
串行执行引擎（与界面解耦）。

负责：按顺序启动每个已启用的游戏插件，等待其完成，再进行下一个。
界面通过传入 log 回调 与 stop 事件 来显示日志、随时中止。

进程等待两种模式：
  - "game"  ：先等游戏进程出现，再等其消失（助手跑完会关游戏），最后杀掉助手进程。
  - "helper"：直接等助手进程自己退出（适用于 MAA 这类：游戏在模拟器里、助手跑完自关）。
"""

import os
import glob
import json
import time
import threading
import subprocess
import datetime
import inspect
import ntpath

try:
    import ctypes
except Exception:
    ctypes = None

try:
    import preset_catalog as _preset_catalog
except ImportError:
    _preset_catalog = None

try:
    import log_watcher as _log_watcher
except ImportError:
    _log_watcher = None

try:
    import maaend_diagnostics as _maaend_diagnostics
except ImportError:
    _maaend_diagnostics = None

# 让所有内部命令（tasklist/taskkill）不弹出黑色控制台窗口
CREATE_NO_WINDOW = 0x08000000

# 结构化日志级别（界面据此着色，不再依赖日志文字里的魔法标记）
LEVEL_INFO = "info"
LEVEL_WARN = "warn"
LEVEL_ERROR = "error"
LEVEL_OK = "ok"
LEVEL_GOLD = "gold"
LEVEL_BLUE = "blue"


# 预设任务完成状态（与 log_watcher 的 task_status 对应）
TASK_COMPLETED = "completed"
TASK_INCOMPLETE = "incomplete"
TASK_UNKNOWN = "unknown"

# 单个任务的等待上限（分钟）：脚本失败后常驻不退（如 MaaEnd 冷启动没找到
# 游戏窗口，启动失败只报错不退出）时，没有上限整个串行队列会被无限拖住
# （2026-09-16 实测挂了 3 小时）。按任务配置 max_run_min 覆盖；
# 也可由调用方按日志统计传入 task_budgets（run_stats.resolve_task_budgets，
# 「该游戏正常耗时的若干倍」级别的动态上限）动态收紧。
DEFAULT_MAX_RUN_MIN = 120

# 日志出现完成证据后，脚本日志再静默该分钟数即视为「跑完没收尾」（脚本
# 不关游戏/不退自身，如 March7th 2026-10-04 起跑完不再关闭游戏），等待循环
# 自动关闭脚本与游戏进程继续队列。按任务配置 idle_close_min 覆盖，0=关闭。
DEFAULT_IDLE_CLOSE_MIN = 5

ONEDRAGON_GAME = "zenlesszonezero.exe"
ONEDRAGON_LAUNCHER = "onedragon-launcher.exe"

# 游戏服务器每日重置时刻（凌晨 4 点）：4 点前属于上一个服务器日
DAILY_RESET_HOUR = 4

# 多个并行任务之间的启动间隔（秒）：错峰拉起，避免同时开多个模拟器挤爆 CPU/磁盘
PARALLEL_STAGGER_SEC = 3.0


def split_queue(plugins):
    """按 parallel 字段把已启用的插件分成（并行组，串行组），各自保持原顺序。"""
    parallel = [p for p in plugins if p.get("parallel")]
    serial = [p for p in plugins if not p.get("parallel")]
    return parallel, serial


def server_day(dt):
    """游戏服务器日：以凌晨 4 点为界，4 点前属于上一个自然日。"""
    return (dt - datetime.timedelta(hours=DAILY_RESET_HOUR)).date()


def resolve_daily_repeat(task_status, last_done_dt, now_dt):
    """同一服务器日内已完成过的任务再次运行时，「未完成」降级为「已完成」。

    返回 (status, repeated)。白天领取过每日奖励后，当天再跑一次，
    脚本检测不到可领取内容会报「未领取」——这是预期现象，不是失败。

    返回值：
      status    调整后的任务状态（仅 TASK_INCOMPLETE 可能被降级）
      repeated  是否发生了同日重复降级（界面据此改用 ℹ️ 措辞而非 ❌ 报警）
    """
    if task_status != TASK_INCOMPLETE or last_done_dt is None:
        return task_status, False
    if server_day(last_done_dt) == server_day(now_dt):
        return TASK_COMPLETED, True
    return task_status, False


class DailyDoneState:
    """记录每个游戏最近一次判定「已完成」的时间，JSON 持久化（跨重启）。

    path 为 None 时仅保存在内存中（测试用），不落盘。
    """

    def __init__(self, path=None):
        self.path = path
        self._lock = threading.Lock()  # 并行任务线程会并发记录完成状态
        self._done = {}
        self._load()

    def _load(self):
        if not self.path:
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            games = data.get("games") if isinstance(data, dict) else None
            if isinstance(games, dict):
                self._done = {str(k): v for k, v in games.items()
                              if isinstance(v, str)}
        except Exception:
            self._done = {}

    def last_done(self, key):
        """返回该游戏最近一次完成时间（datetime）；无记录/损坏返回 None。"""
        raw = self._done.get(str(key))
        if not raw:
            return None
        try:
            return datetime.datetime.fromisoformat(raw)
        except ValueError:
            return None

    def mark_done(self, key, dt=None):
        with self._lock:
            self._done[str(key)] = (dt or datetime.datetime.now()).isoformat(
                timespec="seconds")
            self._save()

    def _save(self):
        if not self.path:
            return
        tmp = "%s.tmp" % self.path
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "games": self._done}, f,
                          ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass


def _func_accepts_kwarg(func, name):
    """判断 log 回调是否接受额外的 level 关键字参数（旧回调只有 msg 也能用）。"""
    try:
        sig = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    for p in sig.parameters.values():
        if p.kind == inspect.Parameter.VAR_KEYWORD or p.name == name:
            return True
    return False

if ctypes and os.name == "nt":
    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_ulong),
            ("cntUsage", ctypes.c_ulong),
            ("th32ProcessID", ctypes.c_ulong),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", ctypes.c_ulong),
            ("cntThreads", ctypes.c_ulong),
            ("th32ParentProcessID", ctypes.c_ulong),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_ulong),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_ulong),
                    ("dwHighDateTime", ctypes.c_ulong)]


def _snapshot_process_tree():
    """返回 Windows 进程快照 {pid: (小写进程名, 父 pid)}；失败时返回 None。

    清理进程需要 PID 和父子关系。枚举失败时不能退回按进程名结束。
    """
    if os.name != "nt" or ctypes is None:
        return None
    try:
        kernel = ctypes.windll.kernel32
        kernel.CreateToolhelp32Snapshot.argtypes = [ctypes.c_ulong, ctypes.c_ulong]
        kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        kernel.Process32FirstW.argtypes = [ctypes.c_void_p,
                                           ctypes.POINTER(_PROCESSENTRY32W)]
        kernel.Process32FirstW.restype = ctypes.c_int
        kernel.Process32NextW.argtypes = [ctypes.c_void_p,
                                          ctypes.POINTER(_PROCESSENTRY32W)]
        kernel.Process32NextW.restype = ctypes.c_int
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        snap = kernel.CreateToolhelp32Snapshot(0x00000002, 0)
        if snap in (None, ctypes.c_void_p(-1).value):
            return None
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(entry)
            if not kernel.Process32FirstW(snap, ctypes.byref(entry)):
                return None
            processes = {}
            while True:
                processes[int(entry.th32ProcessID)] = (
                    entry.szExeFile.lower(), int(entry.th32ParentProcessID))
                if not kernel.Process32NextW(snap, ctypes.byref(entry)):
                    return processes
        finally:
            kernel.CloseHandle(snap)
    except Exception:
        return None


def _process_creation_time(pid):
    """Windows FILETIME 用于核对 PID 是否仍指向同一个进程。"""
    if os.name != "nt" or ctypes is None:
        return None
    try:
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int,
                                       ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.GetProcessTimes.argtypes = [ctypes.c_void_p,
                                           ctypes.POINTER(_FILETIME),
                                           ctypes.POINTER(_FILETIME),
                                           ctypes.POINTER(_FILETIME),
                                           ctypes.POINTER(_FILETIME)]
        kernel.GetProcessTimes.restype = ctypes.c_int
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x1000, 0, int(pid))
        if not handle:
            return None
        try:
            created, exited, kernel_time, user_time = (
                _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME())
            if not kernel.GetProcessTimes(handle, ctypes.byref(created),
                                          ctypes.byref(exited),
                                          ctypes.byref(kernel_time),
                                          ctypes.byref(user_time)):
                return None
            return ((int(created.dwHighDateTime) << 32)
                    | int(created.dwLowDateTime))
        finally:
            kernel.CloseHandle(handle)
    except Exception:
        return None


def _normal_executable_path(path):
    if not path:
        return ""
    path = str(path).strip().strip('"')
    if path.startswith("\\\\?\\"):
        path = path[4:]
    return ntpath.normcase(ntpath.normpath(path))


def _query_handle_executable_path(kernel, handle):
    kernel.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                                  ctypes.c_wchar_p,
                                                  ctypes.POINTER(ctypes.c_ulong)]
    kernel.QueryFullProcessImageNameW.restype = ctypes.c_int
    buffer = ctypes.create_unicode_buffer(32768)
    size = ctypes.c_ulong(len(buffer))
    if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
        return None
    return buffer.value


def _process_executable_path(pid):
    """从进程句柄读取完整镜像路径；查询失败时不猜测。"""
    if os.name != "nt" or ctypes is None:
        return None
    try:
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int,
                                       ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x1000, 0, int(pid))
        if not handle:
            return None
        try:
            return _query_handle_executable_path(kernel, handle)
        finally:
            kernel.CloseHandle(handle)
    except Exception:
        return None


def _terminate_verified_process(pid, born, expected_path=None):
    """核验同一进程句柄并等待其退出，避免 PID 复用与过早结束清理。"""
    if os.name != "nt" or ctypes is None or born is None:
        return False
    try:
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int,
                                       ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.GetProcessTimes.argtypes = [ctypes.c_void_p,
                                           ctypes.POINTER(_FILETIME),
                                           ctypes.POINTER(_FILETIME),
                                           ctypes.POINTER(_FILETIME),
                                           ctypes.POINTER(_FILETIME)]
        kernel.GetProcessTimes.restype = ctypes.c_int
        kernel.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        kernel.TerminateProcess.restype = ctypes.c_int
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel.WaitForSingleObject.restype = ctypes.c_ulong
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        # 查询权限和结束权限绑定到同一个句柄；后续不再按 PID 重新定位进程。
        handle = kernel.OpenProcess(0x1000 | 0x0001 | 0x00100000, 0, int(pid))
        if not handle:
            return False
        try:
            created, exited, kernel_time, user_time = (
                _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME())
            if not kernel.GetProcessTimes(handle, ctypes.byref(created),
                                          ctypes.byref(exited),
                                          ctypes.byref(kernel_time),
                                          ctypes.byref(user_time)):
                return False
            actual = ((int(created.dwHighDateTime) << 32)
                      | int(created.dwLowDateTime))
            if actual != born:
                return False
            if expected_path is not None:
                actual_path = _query_handle_executable_path(kernel, handle)
                if (_normal_executable_path(actual_path)
                        != _normal_executable_path(expected_path)):
                    return False
            if not kernel.TerminateProcess(handle, 1):
                return False
            return kernel.WaitForSingleObject(handle, 3000) == 0
        finally:
            kernel.CloseHandle(handle)
    except Exception:
        return False


class _ProcessOwnership:
    """跟踪当前任务亲自启动的进程及可验证的子进程。"""

    def __init__(self):
        before = _snapshot_process_tree()
        self._baseline = set(before) if before is not None else None
        self._baseline_names = {name for name, _ in before.values()} if before is not None else set()
        self._roots = {}  # pid -> (Popen 对象, 创建时间)
        self._owned = {}  # 子进程 pid -> 创建时间；防止 PID 复用时误杀
        self._detached_paths = {}  # 脱离进程树的游戏 pid -> 本轮日志证明的完整路径
        self._claimed_launches = set()  # 一条日志启动证据只能认领一次
        self._unverified = {}  # 任务结束时出现、但未能确认身份的清理目标

    def add_root(self, process):
        pid = getattr(process, "pid", None)
        if not isinstance(pid, int) or pid <= 0:
            return
        self._roots[pid] = (process, _process_creation_time(pid))
        self.observe()

    def observe(self):
        current = _snapshot_process_tree()
        if current is None or self._baseline is None:
            return None
        # 查询临时失败时保留登记供复查，但不能拿它来证明新子进程的归属。
        surviving = {}
        ancestors = {}
        for pid, born in self._owned.items():
            if pid not in current:
                continue
            actual = _process_creation_time(pid)
            if actual is None or actual == born:
                surviving[pid] = born
            if actual == born:
                ancestors[pid] = born
        self._owned = surviving
        self._detached_paths = {
            pid: path for pid, path in self._detached_paths.items()
            if pid in self._owned
        }
        for pid, (process, born) in self._roots.items():
            if pid not in current:
                # 根 PID 消失后可能被复用，不能再凭这个数字认领新后代。
                continue
            if born is not None and _process_creation_time(pid) == born:
                ancestors[pid] = born
            # 只有 Popen 句柄、无法查询创建时间时仍可安全结束根进程，
            # 但不能凭父 PID 猜测子进程归属。
        # 快照顺序不保证父进程在子进程前，迭代直到不再发现子进程。
        changed = True
        while changed:
            changed = False
            for pid, (_, parent) in current.items():
                if (pid in ancestors or pid in self._baseline
                        or parent not in ancestors):
                    continue
                born = _process_creation_time(pid)
                if born is None or born < ancestors[parent]:
                    continue  # 无法核验 PID 身份时跳过
                self._owned[pid] = born
                ancestors[pid] = born
                changed = True
        return current

    def claim_detached_game(self, image_name, launch_path, launch_sequence=None):
        """仅在本轮日志给出启动路径，且唯一新进程身份吻合时认领游戏。"""
        expected = _normal_executable_path(launch_path)
        wanted = str(image_name or "").lower()
        if launch_sequence is not None and launch_sequence in self._claimed_launches:
            return None
        if (self._baseline is None or not expected
                or ntpath.basename(expected).lower() != wanted
                or wanted in self._baseline_names):
            return None
        current = self.observe()
        if current is None:
            return None
        candidates = [pid for pid, (name, _) in current.items()
                      if name == wanted and pid not in self._baseline]
        if len(candidates) != 1:
            return None
        pid = candidates[0]
        if pid in self._owned or pid in self._roots:
            # 常规父子链已确认这个游戏，也消耗这条启动证据；否则它退出后
            # 同一路径的新进程会被旧日志再次认领。
            if launch_sequence is not None:
                self._claimed_launches.add(launch_sequence)
            return None
        root_births = [born for _, born in self._roots.values() if born is not None]
        if not root_births:
            return None
        born = _process_creation_time(pid)
        if born is None or born < max(root_births):
            return None
        if _normal_executable_path(_process_executable_path(pid)) != expected:
            return None
        self._owned[pid] = born
        self._detached_paths[pid] = launch_path
        if launch_sequence is not None:
            self._claimed_launches.add(launch_sequence)
        return pid

    def detached_path(self, pid):
        return self._detached_paths.get(pid)

    def capture_queue_cleanup_paths(self, paths, watched_names=(), latest_birth=None):
        """登记任务期间出现的进程，保留未能验证的候选供最终复查。"""
        if not self._roots:
            return
        paths_by_name = {}
        for path in paths if isinstance(paths, (list, tuple)) else ():
            expected = _normal_executable_path(path)
            if ntpath.splitdrive(expected)[0] and ntpath.isabs(expected):
                paths_by_name.setdefault(ntpath.basename(expected), {})[expected] = path
        names = set(paths_by_name).union(name.lower() for name in watched_names)
        if not names:
            return
        current = self.observe()
        if current is None:
            return
        root_births = [born for _, born in self._roots.values() if born is not None]
        first_launch = min(root_births, default=None)
        for pid, (name, _) in current.items():
            if (name not in names or pid in self._baseline
                    or pid in self._roots or pid in self._owned):
                continue
            born = _process_creation_time(pid)
            if latest_birth is not None and (born is None or born > latest_birth):
                continue
            if born is not None and first_launch is not None and born < first_launch:
                continue
            configured = paths_by_name.get(name)
            path = _normal_executable_path(_process_executable_path(pid)) if configured else ""
            if configured and path and path not in configured:
                continue
            if (configured and path in configured and born is not None
                    and first_launch is not None and _process_creation_time(pid) == born):
                self._owned[pid] = born
                self._detached_paths[pid] = configured[path]
                self._unverified.pop(pid, None)
            else:
                self._unverified[pid] = (name, born)
        self.observe()  # 补登记启动器及模拟器的后代，即使它们的名字不在清单中

    def remaining_processes(self):
        """复核登记过的 PID；创建时间暂时读不到也不能宣告清理成功。"""
        current = self.observe()
        if current is None:
            return ["无法读取 Windows 进程快照"] if os.name == "nt" else []
        live = {pid: current[pid][0] for pid in self._owned}
        for pid, (name, born) in self._unverified.items():
            if current.get(pid, (None, None))[0] != name:
                continue
            actual = _process_creation_time(pid)
            if born is None or actual is None or born == actual:
                live[pid] = name
        for pid, (process, _) in self._roots.items():
            if process.poll() is None:
                live[pid] = current.get(pid, ("启动进程", None))[0]
        return ["%s (PID %d)" % (name, pid) for pid, name in sorted(live.items())]

    def matching_targets(self, image_name):
        current = self.observe()
        if current is None:
            return []
        wanted = image_name.lower()
        matching = set()
        for pid, (name, _) in current.items():
            if name != wanted:
                continue
            if pid in self._owned:
                if _process_creation_time(pid) == self._owned[pid]:
                    matching.add(pid)
            elif pid in self._roots:
                process, born = self._roots[pid]
                if ((born is not None and _process_creation_time(pid) == born)
                        or (born is None and process.poll() is None)):
                    matching.add(pid)
        # /t 会顺带杀未核验的后代；只把已确认归属的后代加入清理目标。
        targets = set(matching)
        for pid in self._owned:
            parent = current.get(pid, (None, None))[1]
            seen = set()
            while parent in current and parent not in seen:
                if parent in matching:
                    targets.add(pid)
                    break
                seen.add(parent)
                parent = current[parent][1]
        # 优先清理叶子，随后清理父进程。
        def depth(pid):
            result, parent, seen = 0, current[pid][1], set()
            while parent in current and parent not in seen:
                result += 1
                seen.add(parent)
                parent = current[parent][1]
            return result

        return [(pid, self._roots[pid][1], self._roots[pid][0])
                if pid in self._roots else (pid, self._owned[pid], None)
                for pid in sorted(targets, key=depth, reverse=True)]

    def may_restart_startup_game(self):
        """只允许重试本轮唯一已核验的绝区零实例。"""
        if self._baseline_names.intersection({ONEDRAGON_GAME, ONEDRAGON_LAUNCHER}):
            return False
        current = self.observe()
        if current is None:
            return False
        games = [pid for pid, (name, _) in current.items() if name == ONEDRAGON_GAME]
        return len(games) == 1 and games[0] in self._owned

    def startup_relaunch_ready(self):
        """重启前确认旧游戏、启动器和已登记子进程都已退出。"""
        current = self.observe()
        return (current is not None and not self._owned
                and not any(name in {ONEDRAGON_GAME, ONEDRAGON_LAUNCHER}
                            for name, _ in current.values())
                and all(process.poll() is not None for process, _ in self._roots.values()))

    def matching_pids(self, image_name):
        """诊断辅助：返回将被清理的 PID（包含已核验的后代）。"""
        return [pid for pid, _, _ in self.matching_targets(image_name)]

    def cleanup_owned(self, log):
        """清理本任务启动的根进程、已核验后代及已登记的清单进程。"""
        current = self.observe()
        if current is not None:
            # 子进程先于父进程结束；只用创建时间再次核验身份，防 PID 复用。
            def depth(pid):
                count, parent, seen = 0, current[pid][1], set()
                while parent in current and parent not in seen:
                    count += 1
                    seen.add(parent)
                    parent = current[parent][1]
                return count

            for pid in sorted(self._owned, key=depth, reverse=True):
                born = self._owned[pid]
                expected = self._detached_paths.get(pid)
                closed = (_terminate_verified_process(pid, born, expected)
                          if expected else _terminate_verified_process(pid, born))
                if closed:
                    log("  已关闭本轮启动的进程：%s (PID %d)" % (current[pid][0], pid),
                        level=LEVEL_INFO)
                else:
                    log("  无法核验或关闭本轮进程：%s (PID %d)" % (current[pid][0], pid),
                        level=LEVEL_WARN)
        elif self._owned:
            log("  无法读取进程快照，未能复查本轮已登记的进程。", level=LEVEL_WARN)
        for pid, (process, _born) in self._roots.items():
            try:
                if process.poll() is None:
                    process.terminate()  # 原始句柄绑定进程，避免 PID 复用误杀。
                    if hasattr(process, "wait"):
                        process.wait(timeout=3)
                    log("  已关闭本轮启动的程序 (PID %d)" % pid,
                        level=LEVEL_INFO)
            except subprocess.TimeoutExpired:
                log("  已请求关闭本轮程序 (PID %d)，但 3 秒内未确认退出" % pid,
                    level=LEVEL_WARN)
            except Exception as exc:
                log("  关闭本轮启动的程序 (PID %d) 失败：%s" % (pid, exc),
                    level=LEVEL_WARN)


_process_scope = threading.local()


def _snapshot_via_toolhelp():
    """Windows API 枚举进程，比反复 tasklist 快且不占 UI 线程。"""
    names = set()
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE = ctypes.c_void_p(-1).value
    snap = ctypes.windll.kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE:
        return None
    try:
        pe = _PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not ctypes.windll.kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            return None
        while True:
            names.add(pe.szExeFile.lower())
            if not ctypes.windll.kernel32.Process32NextW(snap, ctypes.byref(pe)):
                break
        return names
    finally:
        ctypes.windll.kernel32.CloseHandle(snap)


def _minimize_maaend_window(process):
    """ScreenDC 直接截取屏幕，收起本轮的 MaaEnd 界面以免遮住游戏。"""
    if os.name != "nt" or ctypes is None or process.poll() is not None:
        return
    from ctypes import wintypes

    user = ctypes.WinDLL("user32")
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.IsIconic.argtypes = [wintypes.HWND]
    user.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]

    @callback_type
    def minimize(hwnd, _):
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if (pid.value == process.pid and process.poll() is None
                and user.IsWindowVisible(hwnd) and not user.IsIconic(hwnd)):
            user.ShowWindowAsync(hwnd, 7)  # SW_SHOWMINNOACTIVE
        return True

    user.EnumWindows(minimize, 0)


def _hidden_kwargs():
    kw = dict(capture_output=True, text=True, encoding="gbk", errors="ignore")
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        kw["startupinfo"] = si
        kw["creationflags"] = CREATE_NO_WINDOW
    return kw


def now_str():
    return datetime.datetime.now().strftime("%H:%M:%S")


def _fmt_min(minutes):
    """分钟数（浮点）→ 日志展示文本（「约 15 分钟」/「约 1 小时 14 分钟」）。"""
    m = int(round(float(minutes or 0)))
    if m >= 60 and m % 60:
        return "%d 小时 %d 分钟" % (m // 60, m % 60)
    if m >= 60:
        return "%d 小时" % (m // 60)
    return "%d 分钟" % m


def _tasklist_running(image_name):
    """判断给定进程名是否在运行（Windows tasklist，无黑窗口）。"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq %s" % image_name],
            **_hidden_kwargs()
        )
        return image_name.lower() in (out.stdout or "").lower()
    except Exception:
        return False


def snapshot_running_processes():
    """返回当前进程 image name 小写集合。"""
    if os.name == "nt" and ctypes:
        names = _snapshot_via_toolhelp()
        if names is not None:
            return names
    names = set()
    try:
        out = subprocess.run(
            ["tasklist"],
            timeout=8,
            **_hidden_kwargs(),
        )
        for line in (out.stdout or "").splitlines():
            parts = line.split()
            if parts and parts[0].lower().endswith(".exe"):
                names.add(parts[0].lower())
    except Exception:
        pass
    return names


def _kill(image_name, log, label="助手", level=LEVEL_INFO):
    owner = getattr(_process_scope, "owner", None)
    targets = owner.matching_targets(image_name) if owner is not None else []
    if not targets:
        log("  跳过关闭%s进程：无法确认 %s 属于本次启动，避免误关其他实例。"
            % (label, image_name), level=LEVEL_WARN)
        return
    # 清理目标包含已核验后代；其镜像名可能不同，日志不能全写成请求根名。
    # 这个快照仅用于显示，关闭权限仍由原有的归属及句柄校验决定。
    display_snapshot = _snapshot_process_tree() or {}
    for pid, born, process in targets:
        actual_name = display_snapshot.get(pid, (None, None))[0]
        if actual_name and actual_name.lower() != image_name.lower():
            display_name = "%s（%s 的后代）" % (actual_name, image_name)
        elif actual_name:
            display_name = image_name
        else:
            display_name = "%s 相关进程（含已核验后代）" % image_name
        try:
            if process is not None:
                # Popen 的原始句柄绑定进程对象，避免按 PID 重找时误杀复用者。
                if process.poll() is None:
                    process.terminate()
                    closed = True
                else:
                    closed = False
            else:
                expected = (owner.detached_path(pid)
                            if hasattr(owner, "detached_path") else None)
                closed = (_terminate_verified_process(pid, born, expected)
                          if expected else _terminate_verified_process(pid, born))
            if closed:
                log("  已关闭%s进程：%s (PID %d)" % (label, display_name, pid),
                    level=level)
            else:
                log("  跳过关闭%s进程：无法再次核验 %s (PID %d) 的身份或权限不足。"
                    % (label, display_name, pid), level=LEVEL_WARN)
        except Exception as e:
            log("  关闭 %s (PID %d) 失败：%s" % (display_name, pid, e),
                level=LEVEL_WARN)


def plugin_skip_reason(p):
    """未配置好则返回跳过原因，否则 None。"""
    launcher = (p.get("launcher") or "").strip().strip('"')
    if not launcher:
        return "未配置启动器路径"
    if not os.path.isfile(launcher):
        return "启动器不存在：%s" % launcher
    return None


def build_pre_cmd(pre, pre_args, method="explorer"):
    """
    组装前置程序启动命令。

    默认走 explorer 代理：由资源管理器（普通权限、标准父进程链）拉起目标，
    与手动双击完全一致，避免继承助手的管理员令牌触发反作弊（如终末地 ACE）。
    explorer 无法转发参数：带参数或 method="direct" 时直接启动。
    """
    pre_args = list(pre_args or [])
    if method == "direct" or pre_args:
        return [pre] + pre_args, "direct"
    windir = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    return [os.path.join(windir, "explorer.exe"), pre], "explorer"


class Runner:
    def __init__(self, log_func, stop_event=None, event_func=None, settle_sec=1.0,
                 daily_state_file=None, queue_timeout_min=0, task_budgets=None,
                 prepare_task=None, diagnostics_dir=None):
        self.log = log_func
        self.stop_event = stop_event
        self.event_func = event_func
        # 任务结束后给脚本日志落盘留出的缓冲秒数（最终 poll 前等待）
        self.settle_sec = max(0.0, float(settle_sec))
        # 整轮运行（串行+并行全部任务）总时长上限（分钟）：<=0 不限制。
        # 单任务 max_run_min 只兜单个任务常驻不退，总上限兜「整轮被反复
        # 卡顿拖得太长」。默认值由调用方按日志统计给出
        # （run_stats.resolve_queue_timeout_min），0 时完全保持旧行为。
        try:
            self._queue_timeout_min = max(0.0, float(queue_timeout_min or 0))
        except (TypeError, ValueError):
            self._queue_timeout_min = 0.0
        # 各游戏的单任务超时预算（分钟）：{游戏名: {"min", "avg", "n"}}，
        # 由调用方按日志统计给出（run_stats.resolve_task_budgets）。
        # 任务超过预算仍未结束 = 该游戏本次卡住（异常），立即收尾（关游戏
        # 与助手）继续下一个任务，而不是拖到整轮总上限。插件显式配置
        # max_run_min 的任务不套用预算（用户手工指定优先）。
        self._task_budgets = dict(task_budgets) if task_budgets else {}
        # 真正启动某个任务时同步准备；整轮开始的设置可能已被前序游戏改写。
        self._prepare_task = prepare_task
        self._diagnostics_dir = diagnostics_dir
        self._queue_deadline = None   # run_all 每次开始时重算
        self._serial_cleanup = None
        self._log_accepts_level = _func_accepts_kwarg(log_func, "level")
        self._last_task_status = None
        # 并行任务线程各自的日志前缀与最终状态（线程本地，互不干扰）
        self._tls = threading.local()
        # 同服务器日重复运行判定所需的完成记录（不传则仅内存，测试用）
        self.daily_state = DailyDoneState(daily_state_file)

    def _emit(self, event_type, **payload):
        """发送结构化运行事件；界面回调失败不能打断串行任务。"""
        if not self.event_func:
            return
        event = {"type": event_type}
        event.update(payload)
        try:
            self.event_func(event)
        except Exception:
            pass

    def _stage(self, stage, message, **payload):
        payload.update({"stage": stage, "message": message})
        self._emit("stage_changed", **payload)

    def _stopped(self):
        return self.stop_event is not None and self.stop_event.is_set()

    def _queue_timeout_expired(self):
        """整轮总时长是否已到上限（未启用上限时恒为 False）。"""
        return (self._queue_deadline is not None
                and time.time() >= self._queue_deadline)

    def _queue_cap_text(self):
        return "%d 分钟" % int(round(self._queue_timeout_min))

    def _task_budget(self, p):
        """任务的单任务超时预算 → (分钟数或 None, 来源)。

        来源：manual（自定义或旧插件显式 max_run_min）/ stats（历史成功
        平均×1.5）/ fallback（无成功样本，默认 120 分钟）/ off（无单任务
        上限，但整轮上限仍生效）。启用的预算到点都按
        「卡住」收尾：关游戏+助手、报未完成、继续下一个任务。
        """
        mode = str(p.get("max_run_mode") or "").strip().lower()
        if mode == "off":
            return None, "off"
        try:
            explicit = float(p.get("max_run_min", 0) or 0)
        except (TypeError, ValueError):
            explicit = 0.0
        if mode != "auto" and explicit > 0:
            return explicit, "manual"
        info = self._task_budgets.get(p.get("name", p.get("id", "未知")))
        if not info:
            return DEFAULT_MAX_RUN_MIN, "fallback"
        try:
            budget = float(info.get("min", 0) or 0)
        except (TypeError, ValueError):
            return DEFAULT_MAX_RUN_MIN, "fallback"
        return ((budget, "stats") if budget > 0 else
                (DEFAULT_MAX_RUN_MIN, "fallback"))

    def _task_timeout_expired(self):
        """当前任务是否已超它的单任务预算（未设预算恒为 False）。"""
        deadline = getattr(self._tls, "task_deadline", None)
        return deadline is not None and time.time() >= deadline

    def _log(self, msg, level=LEVEL_INFO):
        """输出日志；兼容只接受 msg 的旧回调。并行任务线程自动带名字前缀。"""
        prefix = getattr(self._tls, "prefix", "")
        if prefix:
            msg = prefix + msg
        if self._log_accepts_level:
            self.log(msg, level=level)
        else:
            self.log(msg)

    def _tlog(self, msg, level=LEVEL_INFO):
        """带时间戳输出。"""
        self._log("[%s] %s" % (now_str(), msg), level)

    def _log_checklist_warnings(self, p):
        """未完成脚本侧待办时输出警告（界面会以黄色显示）。"""
        if not _preset_catalog:
            return
        pending = _preset_catalog.pending_checklist_items(p)
        if not pending:
            return
        name = p.get("name", p.get("id", "未知"))
        doc = (p.get("doc_url") or "").strip()
        self._tlog("[警告] %s 有 %d 项脚本侧设置未完成，可能影响运行或无法自动切换下一个：" % (
            name, len(pending)), level=LEVEL_WARN)
        for i, item in enumerate(pending, 1):
            self._tlog("[警告]   %d. %s" % (i, item), level=LEVEL_WARN)
        self._tlog("[警告]   修改方法：主页点该游戏「编辑」→ 按待办说明在脚本内完成设置 → 勾选待办。",
                   level=LEVEL_WARN)
        if doc:
            self._tlog("[警告]   官方文档：%s" % doc, level=LEVEL_WARN)

    def run_all(self, plugins):
        """plugins：已按 order 排序、且只含 enabled 的插件 dict 列表。

        带 parallel=True 的任务（模拟器/后台类脚本，不抢鼠标）在队列开始时
        同时启动，与串行任务并行执行；其余任务仍按顺序逐个运行。
        串行 + 并行全部结束后才输出汇总。
        整轮总时长超过 queue_timeout_min（构造参数，0=不限制）时：
        当前任务强制收尾（关游戏/脚本），剩余任务不再启动，
        queue_finished 事件带 result="timeout"。
        """
        parallel_plugins, serial_plugins = split_queue(plugins)
        self._serial_cleanup = []
        total_serial = len(serial_plugins)
        n_parallel = len(parallel_plugins)
        self._queue_deadline = (time.time() + self._queue_timeout_min * 60
                                if self._queue_timeout_min > 0 else None)
        self._emit("queue_started", total=total_serial, parallel_total=n_parallel)
        if n_parallel:
            self._tlog("开始执行：共 %d 个游戏，其中 %d 个并行同时启动。"
                       % (len(plugins), n_parallel))
        else:
            self._tlog("开始串行执行，共 %d 个游戏。" % total_serial)
        if self._queue_deadline is not None:
            self._tlog("本次运行总时长上限：%s，到点自动结束并尝试关闭本轮启动的游戏/脚本。"
                       % self._queue_cap_text())
        budget_parts = []
        disabled_parts = []
        for p in plugins:
            budget, src = self._task_budget(p)
            if budget:
                budget_parts.append("%s %d 分钟(%s)" % (
                    p.get("name", p.get("id", "未知")),
                    int(round(budget)), {"manual": "手动", "stats": "统计",
                                         "fallback": "默认兜底"}[src]))
            elif src == "off":
                disabled_parts.append(p.get("name", p.get("id", "未知")))
        if budget_parts:
            self._tlog("[预算] 单任务超时上限：%s。"
                       "单个游戏卡住会按各自上限提前收尾，不再拖到整轮总上限。"
                       % "；".join(budget_parts))
        if disabled_parts:
            self._tlog("[预算] 以下任务已关闭单任务时长上限：%s。"
                       "整轮总上限仍可生效。" % "；".join(disabled_parts))
        self._log("")

        summary_rows = []
        results_lock = threading.Lock()
        parallel_results = []  # [(name, result, task_status)]
        threads = []
        for j, p in enumerate(parallel_plugins):
            t = threading.Thread(
                target=self._run_parallel_plugin,
                args=(j, p, parallel_results, results_lock,
                      PARALLEL_STAGGER_SEC * j),
                daemon=True)
            threads.append(t)
            t.start()

        stopped_early = False
        timed_out = False
        for idx, p in enumerate(serial_plugins, 1):
            if self._stopped():
                self._tlog("已被用户中止。", level=LEVEL_WARN)
                stopped_early = True
                break
            if self._queue_timeout_expired():
                self._tlog("[超时] 本次运行总时长已达上限（%s），剩余 %d 个游戏不再运行。"
                           % (self._queue_cap_text(), total_serial - idx + 1),
                           level=LEVEL_WARN)
                timed_out = True
                break
            name = p.get("name", p.get("id", "未知"))
            self._emit("task_started", index=idx, total=total_serial, name=name)
            out = {}
            try:
                result = self._run_one(idx, total_serial, p, out=out)
            except Exception as e:
                # 与并行任务同待遇:单个任务内部异常(如插件数据畸形)只记失败,
                # 队列继续跑后面的游戏,而不是中止整轮、跳过剩余任务且无汇总
                self._tlog("[失败] %s 发生错误：%s" % (name, e), level=LEVEL_ERROR)
                result = "failed"
            task_status = out.get("task_status") or TASK_UNKNOWN
            if result in ("failed", "skipped"):
                task_status = TASK_INCOMPLETE
            summary_rows.append((name, task_status, out.get("reward_text")))
            self._emit("task_finished", index=idx, total=total_serial, name=name, result=result,
                       task_status=task_status, rewards=out.get("reward_text"))
            self._log("")
            if result == "stopped":
                self._tlog("已被用户中止。", level=LEVEL_WARN)
                stopped_early = True
                break
            if self._queue_timeout_expired():
                self._tlog("[超时] 本次运行总时长已达上限（%s），剩余任务不再运行。"
                           % self._queue_cap_text(), level=LEVEL_WARN)
                timed_out = True
                break

        # 等并行任务结束，再清理串行任务进程，避免提前关掉仍在使用的模拟器。
        for t in threads:
            t.join()
        timed_out = timed_out or self._queue_timeout_expired()
        cleanup, self._serial_cleanup = self._serial_cleanup, None
        remaining = set()
        if cleanup:
            self._tlog("[收尾清理] 复查本轮串行任务启动的游戏、启动器和模拟器。")
            for attempt in range(3):
                if attempt:
                    time.sleep(1)
                for owner, paths, names, latest_birth in reversed(cleanup):
                    owner.capture_queue_cleanup_paths(paths, names, latest_birth)
                    owner.cleanup_owned(self._tlog)
                remaining = {item for owner, *_ in cleanup
                             for item in owner.remaining_processes()}
                if not remaining:
                    break
        if self._stopped():
            self._tlog("已被用户中止。", level=LEVEL_WARN)
            stopped_early = True

        for name, result, task_status, reward_text in parallel_results:
            if result in ("failed", "skipped"):
                task_status = TASK_INCOMPLETE
            summary_rows.append((name, task_status, reward_text))

        completed = sum(1 for _, status, *_ in summary_rows
                        if status == TASK_COMPLETED)
        incomplete = sum(1 for _, status, *_ in summary_rows
                         if status == TASK_INCOMPLETE)
        # 并行线程若意外没有回填结果，该任务也必须按未确认计入；
        # 只有每个入队任务都明确完成，整轮才能显示“全部完成”。
        unknown = len(plugins) - completed - incomplete
        status_counts = dict(completed_count=completed,
                             incomplete_count=incomplete,
                             unknown_count=unknown)
        if remaining:
            self._tlog("[收尾异常] 未确认以下游戏或脚本已关闭：" +
                       "、".join(sorted(remaining)), level=LEVEL_ERROR)
            self._log_daily_summary(summary_rows)
            self._emit("queue_finished", result="cleanup_failed", total=total_serial,
                       **status_counts)
            return
        if stopped_early:
            self._emit("queue_finished", result="stopped", total=total_serial,
                       **status_counts)
            return
        self._log_daily_summary(summary_rows)
        if timed_out:
            self._tlog("本次运行已达总时长上限（%s），队列提前结束：已尝试关闭本轮可核验的"
                       "游戏/脚本，未运行的任务已跳过；关闭失败请查看上方警告。"
                       % self._queue_cap_text(), level=LEVEL_WARN)
        elif incomplete or unknown:
            details = []
            if incomplete:
                details.append("%d 个游戏任务未完成" % incomplete)
            if unknown:
                details.append("%d 个游戏任务未能确认" % unknown)
            if n_parallel:
                self._tlog("全部队列执行完毕：%s。" % "，".join(details), level=LEVEL_WARN)
            else:
                self._tlog("串行队列执行完毕：%s。" % "，".join(details), level=LEVEL_WARN)
        else:
            self._tlog("全部任务执行完成。", level=LEVEL_OK)
        self._emit("queue_finished",
                   result=("timeout" if timed_out else
                           "partial" if incomplete or unknown else "completed"),
                   total=total_serial, **status_counts)

    def _run_parallel_plugin(self, j, p, results, lock, delay_sec):
        """并行任务线程体：错峰启动 → 执行 → 结果写入共享列表。"""
        name = p.get("name", p.get("id", "未知"))
        reward_text = None
        if self._stopped():
            result, task_status = "stopped", TASK_UNKNOWN
        else:
            if delay_sec > 0:
                self._tlog("[并行] %s 将在 %d 秒后启动..." % (name, int(delay_sec)))
                self._sleep_interruptible(delay_sec)
            if self._stopped():
                result, task_status = "stopped", TASK_UNKNOWN
            elif self._queue_timeout_expired():
                # 错峰等待期间整轮总时长到点：不再拉起新的游戏/脚本
                self._tlog("[并行] [超时] 本次运行总时长已达上限（%s），%s 不再启动。"
                           % (self._queue_cap_text(), name), level=LEVEL_WARN)
                result, task_status = "skipped", TASK_UNKNOWN
            else:
                self._emit("task_started", index=0, total=0, name=name, parallel=True)
                out = {}
                try:
                    result = self._run_one(j + 1, 0, p, parallel=True, out=out)
                    task_status = out.get("task_status") or TASK_UNKNOWN
                    if result in ("failed", "skipped"):
                        task_status = TASK_INCOMPLETE
                except Exception as e:
                    self._tlog("[失败] %s 发生错误：%s" % (name, e), level=LEVEL_ERROR)
                    result, task_status = "failed", TASK_INCOMPLETE
                reward_text = out.get("reward_text")
        if result in ("failed", "skipped"):
            task_status = TASK_INCOMPLETE
        self._emit("task_finished", index=0, total=0, name=name, result=result,
                   task_status=task_status, parallel=True, rewards=reward_text)
        with lock:
            results.append((name, result, task_status, reward_text))

    def _run_one(self, idx, total, p, parallel=False, out=None):
        name = p.get("name", p.get("id", "未知"))
        self._last_task_status = None
        self._tls.final_status = None
        self._tls.reward_text = None
        if parallel:
            # 并行任务的所有日志行加名字前缀：多任务日志交错时仍可分辨归属
            self._tls.prefix = "[%s] " % name
            self._tlog("========== ⇉ [并行] %s ==========" % name, level=LEVEL_OK)
        else:
            self._tlog("========== (%d/%d) %s ==========" % (idx, total, name), level=LEVEL_OK)
        event_base = {"index": idx, "total": total, "name": name}
        if parallel:
            event_base["parallel"] = True
        prior_owner = getattr(_process_scope, "owner", None)
        owner = _ProcessOwnership()
        _process_scope.owner = owner
        failed = False
        try:
            return self._run_one_body(idx, total, p, name, event_base)
        except BaseException:
            failed = True
            raise
        finally:
            try:
                if not parallel and self._serial_cleanup is not None and owner._roots:
                    games = p.get("game_processes") or []
                    helpers = p.get("helper_processes") or []
                    paths = p.get("queue_cleanup_paths")
                    names = [*games, *helpers]
                    # FILETIME 使用 1601 年起算的 100ns。最终复查只追溯本项时窗。
                    latest_birth = time.time_ns() // 100 + 116444736000000000
                    self._serial_cleanup.append((owner, paths, names, latest_birth))
                    owner.capture_queue_cleanup_paths(paths, names)
                    for images, label in ((games, "游戏"), (helpers, "助手")):
                        for image in images:
                            if owner.matching_pids(image):
                                _kill(image, self._tlog, label=label)
                if failed or self._stopped():
                    owner.cleanup_owned(self._tlog)
            finally:
                _process_scope.owner = prior_owner
            if parallel:
                self._tls.prefix = ""
            if out is not None:
                out["task_status"] = getattr(self._tls, "final_status", None)
                out["reward_text"] = getattr(self._tls, "reward_text", None)

    def _run_one_body(self, idx, total, p, name, event_base):
        # 单任务预算死线：与本任务块的历史统计口径一致（从前置启动/启动
        # 脚本起，到任务结论止的整块耗时），每个任务开始时重置。
        # 手动 max_run_min 与统计预算同待遇：到点都按「卡住」收尾
        self._tls.task_deadline = None
        self._tls.task_budget_min = None
        budget, src = self._task_budget(p)
        if budget:
            self._tls.task_deadline = time.time() + budget * 60
            self._tls.task_budget_min = budget
            info = self._task_budgets.get(name) or {}
            if src == "manual":
                self._tlog("[预算] 本任务上限 %d 分钟（手动设定），"
                           "超时判定为卡住并自动收尾。"
                           % int(round(budget)))
            elif info.get("n"):
                self._tlog("[预算] 该游戏历史 %d 次成功平均约 %s，按平均值×1.5"
                           "设本次上限 %d 分钟，"
                           "超时判定为卡住并自动收尾。" % (
                               info["n"], _fmt_min(info.get("avg")),
                               int(round(budget))))
            else:
                self._tlog("[预算] 尚无可用的成功记录，本任务启用默认 %d 分钟"
                           "上限；超时判定为卡住并自动收尾。" % int(round(budget)))
        elif src == "off":
            self._tlog("[预算] 本任务已关闭单任务时长上限；整轮总上限仍可生效。")

        self._stage("checking", "正在检查配置", **event_base)

        skip = plugin_skip_reason(p)
        if skip:
            self._tlog("[跳过] %s — %s" % (name, skip), level=LEVEL_ERROR)
            return "skipped"

        if self._stopped():
            return "stopped"
        if self._prepare_task is not None:
            self._prepare_task(p)
        if self._stopped():
            return "stopped"
        if self._prepare_task is not None and (
                self._task_timeout_expired() or self._queue_timeout_expired()):
            self._tlog("[警告] 任务准备期间已达时长上限，本任务不再启动。",
                       level=LEVEL_WARN)
            self._log_task_final(name, TASK_INCOMPLETE,
                                 bool((p.get("log_file") or "").strip()))
            return "completed"

        self._log_checklist_warnings(p)

        pre = (p.get("pre_launcher") or "").strip().strip('"')
        if pre:
            self._stage("preparing", "正在启动前置程序", **event_base)
            self._run_pre_launch(p, pre)
            if self._stopped():
                return "stopped"

        launcher = p.get("launcher", "").strip().strip('"')
        if self._stopped():
            return "stopped"  # 退出请求已到达，不再启动新的脚本/游戏
        owner = _process_scope.owner
        for attempt in range(2):
            result = self._run_task_attempt(p, name, event_base, launcher)
            if result != "startup_stalled":
                return result
            self._tlog("[警告] 绝区零首次进游戏时日志停止更新，"
                       "强制收尾本次启动。", level=LEVEL_WARN)
            owner.cleanup_owned(self._tlog)
            if self._stopped():
                return "stopped"
            if attempt:
                break
            if self._task_timeout_expired() or self._queue_timeout_expired():
                self._tlog("[提示] 当前运行已达到时长上限，结束绝区零任务。")
                break
            if not owner.startup_relaunch_ready():
                self._tlog("[警告] 未确认本轮游戏和启动器全部关闭，跳过重试。", level=LEVEL_WARN)
                break
            if self._stopped():
                return "stopped"
            self._tlog("[重试] 重新启动绝区零一次，继续使用本任务原有时限。", level=LEVEL_WARN)
        self._log_task_final(name, TASK_INCOMPLETE, True)
        return "completed"

    def _run_task_attempt(self, p, name, event_base, launcher):
        args = p.get("args", [])
        cmd = [launcher] + list(args)
        workdir = os.path.dirname(launcher)
        # 先记住脚本日志当前位置，再启动程序；否则启动过快时会错过
        # 启动日志中的游戏路径，无法核验脱离父进程树的游戏。
        watcher = self._start_log_watcher(p)
        watcher_start_path = watcher.path if watcher else None
        try:
            self._stage("launching", "正在启动脚本", **event_base)
            process = subprocess.Popen(cmd, cwd=workdir)
            _process_scope.owner.add_root(process)
            self._tlog("[启动] %s %s" % (os.path.basename(launcher), " ".join(args)))
        except Exception as e:
            self._tlog("[失败] 启动出错：%s" % e, level=LEVEL_ERROR)
            return "failed"

        wait_mode = p.get("wait_mode", "game")
        log_configured = bool((p.get("log_file") or "").strip())
        helper_procs = p.get("helper_processes", [])

        minimize_maaend = (p.get("preset_game_id") == "endfield"
                           and ntpath.basename(launcher).lower() == "maaend.exe")

        def tick():
            if watcher is not None:
                watcher.poll()
            if minimize_maaend and not self._stopped():
                _minimize_maaend_window(process)
            if not p.get("adopt_detached_game") or watcher is None:
                return
            launch_path = getattr(watcher, "game_launch_path", None)
            if not launch_path:
                return
            launch_sequence = getattr(watcher, "game_launch_sequence", None)
            owner = getattr(_process_scope, "owner", None)
            if owner is None:
                return
            for gp in p.get("game_processes", []):
                pid = owner.claim_detached_game(gp, launch_path,
                                                launch_sequence=(watcher, launch_sequence)
                                                if launch_sequence is not None else None)
                if pid is not None:
                    self._tlog("[进程] 已核验本轮脚本启动的游戏：%s (PID %d)，"
                               "超时或停止时可自动关闭。" % (gp, pid))

        if wait_mode == "helper":
            # 等助手自己退出。五道兜底防「脚本失败后常驻不退」拖死整个队列：
            #   (a) 总时长超 max_run_min（默认 DEFAULT_MAX_RUN_MIN 分钟）
            #   (b) 日志出现失败证据且任务开启 abort_on_pending → 立即收尾
            #   (c) 整轮运行总时长到 queue_timeout_min → 立即收尾并结束本轮
            #   (d) 日志出现完成证据且任务开启 finish_on_done → 立即收尾
            #      （MaaEnd 跑完不自动退出，等它退出纯浪费）
            #   (e) 日志有完成证据且已 idle_close_min 分钟无新输出（默认 5
            #      分钟）→ 自动收尾（脚本跑完没收尾，如不退自身/不关游戏）
            self._stage("waiting", "等待助手运行完成", **event_base)
            self._tlog("[等待] 等待助手运行完成并自动退出...")
            wait_result = self._wait_until_all_gone(
                helper_procs, on_tick=tick, timeout_min=self._max_run_min(p),
                abort_on_pending=bool(p.get("abort_on_pending")),
                watcher=watcher,
                finish_on_done=bool(p.get("finish_on_done")),
                idle_close_min=self._idle_close_min(p))
            stopped = self._stopped()
            self._handle_wait_anomaly(p, wait_result, stopped)
            task_status = self._report_task_result(p, watcher) or TASK_UNKNOWN
            # 收尾：脚本没帮忙关游戏时兜底关闭
            for gp in p.get("game_processes", []):
                if _tasklist_running(gp):
                    _kill(gp, self._tlog, label="游戏")
            if not stopped:
                if wait_result in ("timeout", "task_timeout", "queue_timeout",
                                   "failed") and task_status == TASK_UNKNOWN:
                    # 强制收尾时日志给不出结论：宁可报未完成，也不假装完成
                    task_status = TASK_INCOMPLETE
                self._log_task_final(name, task_status, log_configured)

            return "stopped" if stopped else "completed"

        # wait_mode == "game"
        game_procs = p.get("game_processes", [])
        timeout_min = int(p.get("start_timeout_min", 15))
        self._stage("waiting_start", "等待游戏启动", **event_base)
        self._tlog("[等待] 游戏启动中（最多 %d 分钟）..." % timeout_min)
        appeared = self._wait_until_any_appear(game_procs, timeout_min, on_tick=tick)
        stopped = self._stopped()
        wait_result = "gone"
        if not stopped and self._task_timeout_expired():
            # 等游戏启动期间就超了该游戏的单任务预算（启动器卡死等）：
            # 按卡住收尾，不进入运行等待
            wait_result = "task_timeout"
        elif not stopped and self._queue_timeout_expired():
            # 等游戏启动期间整轮总时长到点：不再等，也不再拉起后续任务
            self._tlog("[超时] 本次运行总时长已达上限（%s），结束当前任务。"
                       % self._queue_cap_text(), level=LEVEL_WARN)
        elif not stopped and not appeared:
            self._tlog("[提示] 超时未检测到游戏进程，可能本次无任务或已直接结束，继续下一步。")
        elif not stopped:
            self._stage("running", "游戏运行中，等待任务完成", **event_base)
            self._tlog("[运行] 游戏已启动，等待助手完成并关闭游戏...")
            # 启动前探测的多半是旧日志，游戏起来后监控应已跟随到当天新文件
            if watcher is not None and watcher.path and watcher.path != watcher_start_path:
                self._tlog("[日志] 已跟随到脚本日志：%s" % watcher.path)
            wait_result = self._wait_until_all_gone(
                game_procs, on_tick=tick, timeout_min=self._max_run_min(p),
                abort_on_pending=bool(p.get("abort_on_pending")),
                watcher=watcher,
                finish_on_done=bool(p.get("finish_on_done")),
                idle_close_min=self._idle_close_min(p))
            stopped = self._stopped()
            if wait_result == "startup_stalled" and not stopped:
                evidence = watcher.startup_stall_line()
                if evidence:
                    self._tlog("[诊断] 绝区零启动最后一个操作：" + evidence)
                return wait_result
            if wait_result in ("done", "idle_done") and not stopped:
                if wait_result == "idle_done":
                    self._tlog("[提示] 脚本日志已报告任务完成，且已 %d 分钟无新日志，"
                               "自动关闭游戏与助手进程，继续后续任务。"
                               % int(round(self._idle_close_min(p))))
                else:
                    self._tlog("[提示] 脚本日志已报告任务完成，结束等待并关闭游戏。")
                for gp in game_procs:
                    if _tasklist_running(gp):
                        _kill(gp, self._tlog, label="游戏")
            elif wait_result in ("timeout", "task_timeout", "queue_timeout",
                                 "failed") and not stopped:
                if wait_result == "failed":
                    reason = "脚本日志已报告任务失败"
                elif wait_result == "queue_timeout":
                    reason = "本次运行总时长已达上限（%s）" % self._queue_cap_text()
                elif wait_result == "task_timeout":
                    reason = "本任务耗时已超过该游戏正常上限（单任务上限 %d 分钟）" \
                             % int(round(self._tls.task_budget_min or 0))
                else:
                    reason = "等待游戏关闭超过 %d 分钟" % self._max_run_min(p)
                self._tlog("[警告] %s，尝试强制收尾并关闭游戏，继续后续任务。"
                           % reason, level=LEVEL_WARN)
                for gp in game_procs:
                    if _tasklist_running(gp):
                        _kill(gp, self._tlog, label="游戏")
        if not stopped and wait_result == "task_timeout" and not appeared:
            # 启动等待阶段就超预算：游戏可能刚拉起或启动器卡死，统一清掉
            self._tlog("[警告] 等待游戏启动已超过该游戏正常上限（单任务上限 %d 分钟），"
                       "判定为卡住，强制收尾并继续下一个任务。"
                       % int(round(self._tls.task_budget_min or 0)), level=LEVEL_WARN)
            for gp in game_procs:
                if _tasklist_running(gp):
                    _kill(gp, self._tlog, label="游戏")
        task_status = self._report_task_result(p, watcher)
        task_status = task_status or TASK_UNKNOWN
        if not stopped and task_status == TASK_UNKNOWN and (
                not appeared or wait_result in ("timeout", "task_timeout",
                                                "queue_timeout", "failed")):
            # 游戏从未出现/强制收尾且日志无法给结论：宁可报未完成，也不假装完成
            task_status = TASK_INCOMPLETE
        # 收尾：关闭助手进程
        for hp in helper_procs:
            _kill(hp, self._tlog)
        if not stopped:
            self._log_task_final(name, task_status, log_configured)

        return "stopped" if stopped else "completed"

    def _run_pre_launch(self, p, pre):
        """先启动前置程序（如游戏本体），供 MaaEnd 这类无法自行开游戏的脚本使用。"""
        pre_name = os.path.basename(pre)
        if not os.path.isfile(pre):
            self._tlog("[警告] 前置程序不存在，已跳过：%s" % pre, level=LEVEL_WARN)
            return
        pre_args = [str(a) for a in (p.get("pre_args") or [])]
        skip_if_running = bool(p.get("pre_skip_if_running", True))
        if skip_if_running and _tasklist_running(pre_name):
            self._tlog("[前置] %s 已在运行，跳过启动。" % pre_name)
            return
        method = (p.get("pre_launch_method") or "explorer").strip().lower()
        cmd, used = build_pre_cmd(pre, pre_args, method)
        try:
            process = subprocess.Popen(cmd, cwd=os.path.dirname(pre))
            # explorer 只是系统代理，不能把它及其其他子进程作为本任务
            # 可批量清理的根进程；直接启动的程序才登记所有权。
            if used != "explorer":
                _process_scope.owner.add_root(process)
            if used == "explorer":
                self._tlog("[前置] 已通过 explorer 代理启动（普通权限，同手动双击）：%s" % pre_name)
            else:
                self._tlog("[前置] 已启动：%s %s" % (pre_name, " ".join(pre_args)))
        except Exception as e:
            self._tlog("[警告] 前置程序启动失败：%s" % e, level=LEVEL_WARN)
            return
        delay = 0
        try:
            delay = int(p.get("pre_delay_sec", 0) or 0)
        except Exception:
            delay = 0
        if delay > 0:
            self._tlog("[前置] 等待 %d 秒让游戏就绪，再启动脚本..." % delay)
            self._sleep_interruptible(delay)

    def _sleep_interruptible(self, seconds):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if (self._stopped() or self._queue_timeout_expired()
                    or self._task_timeout_expired()):
                return
            time.sleep(min(1.0, max(0.0, deadline - time.time())))

    # ---------- 脚本日志监控（任务结果汇总） ----------

    def _start_log_watcher(self, p):
        """按插件配置启动日志监控；未配置或文件不可用时返回 None。"""
        if not _log_watcher or not (p.get("log_file") or "").strip():
            return None
        watcher_class = (_log_watcher.MaaEndLogWatcher
                         if p.get("completion_mode") == "maaend_two_accounts"
                         else _log_watcher.ScriptLogWatcher)
        launcher = (p.get("launcher") or "").strip().strip('"')
        if (watcher_class is _log_watcher.ScriptLogWatcher
                and p.get("adopt_detached_game")
                and p.get("wait_mode", "game") == "game"
                and ntpath.basename(launcher).lower() == ONEDRAGON_LAUNCHER
                and [name.lower() for name in p.get("game_processes", [])] == [ONEDRAGON_GAME]):
            watcher_class = _log_watcher.OneDragonLogWatcher
        extra = {}
        if watcher_class is _log_watcher.MaaEndLogWatcher:
            debug_dir = os.path.join(os.path.dirname(launcher), "debug")
            plan, error = _log_watcher.maaend_daily_plan(launcher)
            if error:
                self._tlog("[终末地] %s，本轮无法确认全部完成。" % error, level=LEVEL_WARN)
            else:
                self._tlog("[终末地] 当前实例启用 %d 轮日常领奖，需核对 %d 次切号。" %
                           (len(plan), sum(plan)))
            extra = {
                "daily_plan": plan, "plan_error": error,
                "task_log_file": os.path.join(debug_dir, "maafw.log"),
                "service_log_file": os.path.join(debug_dir, "go-service.log"),
                "client_log_file": os.path.join(debug_dir, "mxu-tauri.log"),
            }
        watcher = watcher_class(
            log_file=p.get("log_file"),
            encoding=p.get("log_encoding", "auto"),
            daily_done_patterns=p.get("daily_done_patterns") or [],
            daily_pending_patterns=p.get("daily_pending_patterns") or [],
            stamina_patterns=p.get("stamina_patterns") or [],
            reward_patterns=p.get("reward_patterns") or [],
            diagnostic_patterns=p.get("diagnostic_patterns") or [],
            **extra,
        )
        if watcher.start():
            if watcher.path:
                # glob 监控显示的是启动前探测到的文件（当天新日志多半还没生成），
                # 运行中会自动跟随到新文件，注明避免用户误解。
                note = "（脚本新建日志时会自动跟随）" if glob.has_magic(p.get("log_file") or "") else ""
                self._tlog("[日志] 正在监控脚本日志：%s%s" % (watcher.path, note))
            else:
                # 文件还没出现（固定路径首跑/脚本启动时先清旧日志）：
                # 待跟随，脚本建文件后自动从头监控，不放弃提取
                self._tlog("[日志] 等待脚本日志文件出现：%s" % p.get("log_file"))
            return watcher
        self._tlog("[日志] 未找到日志文件：%s" % p.get("log_file"))
        return None

    def _report_task_result_legacy(self, p, watcher):
        """脚本退出后输出任务结果：每日奖励完成/未完成 + 最新体力剩余。

        只输出配置了提取关键词的分类；输出前等 settle_sec 让脚本最后几行
        日志落盘，并强制 poll 一次，避免最后一截日志漏读。
        """
        if watcher is None:
            return
        if not self._stopped() and self.settle_sec > 0:
            self._sleep_interruptible(self.settle_sec)
        watcher.poll()  # 确保读完最后一截增量
        result = watcher.finish()
        name = p.get("name", p.get("id", "未知"))

        sections = []
        if p.get("daily_done_patterns"):
            sections.append(("daily_done", "  🎁 [每日完成] 每日奖励 · 已完成：", LEVEL_GOLD))
        if p.get("daily_pending_patterns"):
            sections.append(("daily_pending", "  ❌ [每日未完成] 每日奖励 · 未完成/未领取：", LEVEL_ERROR))
        if p.get("stamina_patterns"):
            sections.append(("stamina", "  ⚡ [体力] 剩余体力/理智：", LEVEL_BLUE))
        if not sections:
            # 配了日志文件但没配任何提取关键词：不输出结果区，避免纯噪音
            return
        self._tlog("──────── 任务结果 · %s ────────" % name, level=LEVEL_OK)
        truncated = result.get("truncated", {})
        for key, title, level in sections:
            self._log(title, level=level)
            lines = result.get(key) or []
            if lines:
                for line in lines:
                    self._log("    · %s" % line, level=level)
            else:
                self._log("    · 未捕捉到相关记录", level=level)
            if truncated.get(key):
                self._log("    · （匹配行过多，仅显示最新 %d 条）" % watcher.max_per_category,
                          level=level)
        self._tlog("──────── 结果输出完毕 ────────", level=LEVEL_OK)

    def _report_task_result(self, p, watcher):
        """脚本退出后汇总日志提取结果。

        返回预设任务完成状态：TASK_COMPLETED / TASK_INCOMPLETE /
        TASK_UNKNOWN；未启动日志监控时返回 None（由调用方按 unknown 处理）。

        这里只输出实际匹配到的证据行，不再为每个未命中的分类打印
        「未捕捉到相关记录」——旧逻辑会在已完成时同时打印红色未完成行，
        用户无法一眼看出任务到底完成没有。最终结论由 _log_task_final 输出。
        """
        if watcher is None:
            return None
        if (getattr(watcher, "path", "") is None
                and p.get("completion_mode") != "maaend_two_accounts"):
            # 日志文件整轮都没出现（路径配错/脚本根本没跑）：无法判断，
            # 不硬判「未完成」，交给调用方的 unknown 兜底文案
            return TASK_UNKNOWN
        if not self._stopped() and self.settle_sec > 0:
            self._sleep_interruptible(self.settle_sec)
        watcher.poll()  # 确保读完最后一截增量
        result = watcher.finish()
        name = p.get("name", p.get("id", "未知"))
        # 数量行（reward_patterns 命中）压缩成短文本，供队列汇总行展示；
        # 没配置或没命中则为 None（汇总行不追加 📦）。放在 sections 早退
        # 之前：只配 reward_patterns 的插件也能把数量带上。
        reward_compact = result.get("reward_compact") or []
        self._tls.reward_text = " ".join(reward_compact) if reward_compact else None

        sections = []
        if p.get("daily_done_patterns"):
            sections.append(("daily_done", "  🎁 [每日完成] 每日奖励 · 已完成：", LEVEL_GOLD))
        if p.get("daily_pending_patterns"):
            sections.append(("daily_pending", "  ❌ [每日未完成] 每日奖励 · 未完成/未领取：", LEVEL_ERROR))
        if p.get("stamina_patterns"):
            sections.append(("stamina", "  ⚡ [体力] 剩余体力/理智：", LEVEL_BLUE))
        if not sections:
            # 配了日志文件但没配任何提取关键词：无法判断，交给 _log_task_final 提示
            return TASK_UNKNOWN

        status = result.get("task_status")
        if status not in (TASK_COMPLETED, TASK_INCOMPLETE, TASK_UNKNOWN):
            if _log_watcher and hasattr(_log_watcher, "resolve_task_status"):
                status = _log_watcher.resolve_task_status(
                    result.get("daily_done") or [],
                    result.get("daily_pending") or [],
                    done_configured=bool(p.get("daily_done_patterns")),
                    pending_configured=bool(p.get("daily_pending_patterns")),
                )
            else:
                status = TASK_UNKNOWN

        if (p.get("completion_mode") == "maaend_two_accounts"
                and status == TASK_INCOMPLETE):
            # 日常证据不足时，本次失败不能由当天较早的成功记录覆盖。
            repeated = False
        else:
            status, repeated = self._apply_daily_repeat(p, status)

        done_lines = result.get("daily_done") or []
        self._tlog("──────── 任务结果 · %s ────────" % name, level=LEVEL_OK)
        if status == TASK_COMPLETED and done_lines and (result.get("daily_pending") or []):
            self._log("  ℹ️ [判定说明] 完成与未完成关键词都出现，按已完成处理（部分脚本完成后会复查奖励）。",
                      level=LEVEL_WARN)
        truncated = result.get("truncated", {})
        for key, title, level in sections:
            lines = result.get(key) or []
            if not lines:
                continue
            if key == "daily_pending" and status == TASK_COMPLETED and done_lines:
                # 崩铁等脚本完成后会再次检测奖励并打印「未检测到」；
                # 这是复查记录，不是未完成，所以不再用红色 ❌ 显示。
                self._log("  ℹ️ [复查记录] 完成后复查（不是未完成）：", level=LEVEL_WARN)
                for line in lines:
                    self._log("    · %s" % line, level=LEVEL_WARN)
                if truncated.get(key):
                    self._log("    · （匹配行过多，仅显示最新 %d 条）" % watcher.max_per_category,
                              level=LEVEL_WARN)
                continue
            if key == "daily_pending" and repeated:
                # 同一服务器日内已完成过：脚本此时必然无可领取内容，
                # 「未领取」是预期现象，用 ℹ️ 说明代替红色 ❌ 报警。
                self._log("  ℹ️ [当日已完成] 今天 %02d:00 重置后已成功完成过每日，"
                          "本次未再匹配到领取记录，不计为未完成：" % DAILY_RESET_HOUR,
                          level=LEVEL_WARN)
                for line in lines:
                    self._log("    · %s" % line, level=LEVEL_WARN)
                continue
            self._log(title, level=level)
            for line in lines:
                self._log("    · %s" % line, level=level)
            if truncated.get(key):
                self._log("    · （匹配行过多，仅显示最新 %d 条）" % watcher.max_per_category,
                          level=level)
        diagnostic_lines = result.get("diagnostics") or []
        if diagnostic_lines:
            self._log("  ℹ️ [诊断] 脚本任务异常记录：", level=LEVEL_WARN)
            for line in diagnostic_lines[:8]:
                self._log("    · %s" % line, level=LEVEL_WARN)
            if len(diagnostic_lines) > 8:
                self._log("    · 另有 %d 条异常记录。" %
                          (len(diagnostic_lines) - 8), level=LEVEL_WARN)
        if (p.get("completion_mode") == "maaend_two_accounts"
                and status == TASK_INCOMPLETE and self._diagnostics_dir):
            self._save_maaend_failure_bundle(p, watcher, result)
        self._tlog("──────── 结果输出完毕 ────────", level=LEVEL_OK)
        return status

    def _save_maaend_failure_bundle(self, p, watcher, result):
        """脚本下次启动会清旧日志；失败时先留下本次关键证据供复核。"""
        if _maaend_diagnostics is None:
            return
        started_at = getattr(watcher, "_started_at", None)
        if not isinstance(started_at, (int, float)):
            return
        try:
            bundle = _maaend_diagnostics.save_failure_bundle(
                os.path.join(os.path.dirname(p.get("launcher", "")), "debug"),
                self._diagnostics_dir, started_at,
                json.dumps({key: result.get(key) for key in
                            ("task_status", "daily_pending", "diagnostics")},
                           ensure_ascii=False, indent=2))
            if bundle:
                self._tlog("[诊断] 已保存终末地失败现场：%s" % bundle,
                           level=LEVEL_WARN)
            else:
                self._tlog("[警告] 未能保存终末地失败现场，请保留脚本 debug 日志。",
                           level=LEVEL_WARN)
        except Exception as exc:
            self._tlog("[警告] 保存终末地失败现场失败：%s" % exc,
                       level=LEVEL_WARN)

    def _apply_daily_repeat(self, p, status):
        """记录/查询同服务器日完成状态：当天已完成的游戏再跑不再报未完成。

        判定为已完成时记录时间；判定为未完成但本服务器日（凌晨 4 点起）
        已完成过时，降级为已完成并标记 repeated，让调用方用 ℹ️ 措辞输出。
        """
        if status not in (TASK_COMPLETED, TASK_INCOMPLETE):
            return status, False
        key = p.get("id") or p.get("name") or "未知"
        now = datetime.datetime.now()
        if status == TASK_COMPLETED:
            self.daily_state.mark_done(key, now)
            return status, False
        status2, repeated = resolve_daily_repeat(
            status, self.daily_state.last_done(key), now)
        if repeated:
            self.daily_state.mark_done(key, now)
        return status2, repeated

    def _log_task_final(self, name, task_status, log_configured):
        """输出每个游戏脚本的最终结论：已完成 / 未完成（或无法判断）。"""
        self._last_task_status = task_status
        self._tls.final_status = task_status
        reward = getattr(self._tls, "reward_text", None)
        suffix = "　📦 %s" % reward if reward else ""
        if task_status == TASK_COMPLETED:
            self._tlog("[任务完成] %s · 已完成%s" % (name, suffix), level=LEVEL_OK)
        elif task_status == TASK_INCOMPLETE:
            self._tlog("[任务未完成] %s · 未完成%s" % (name, suffix), level=LEVEL_ERROR)
        elif log_configured:
            self._tlog("[提示] %s 已结束，但无法从脚本日志确认任务是否完成。" % name, level=LEVEL_WARN)
        else:
            self._tlog("[运行结束] %s · 任务完成状态未确认" % name,
                       level=LEVEL_WARN)

    def _log_daily_summary(self, rows):
        """在队列结束前输出一眼可懂的每日完成情况汇总。"""
        if not rows:
            return
        bar = "★━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        self._log("")
        self._log(bar, level=LEVEL_BLUE)
        self._log("  每日奖励完成情况汇总", level=LEVEL_BLUE)
        self._log(bar, level=LEVEL_BLUE)

        done = sum(1 for _, status, *_ in rows if status == TASK_COMPLETED)
        incomplete = sum(1 for _, status, *_ in rows if status == TASK_INCOMPLETE)
        unknown = len(rows) - done - incomplete
        for row in rows:
            name, status = row[0], row[1]
            reward = row[2] if len(row) > 2 else None
            suffix = "　📦 %s" % reward if reward else ""
            if status == TASK_COMPLETED:
                self._log("  ✅ 已完成 · %s%s" % (name, suffix), level=LEVEL_OK)
            elif status == TASK_INCOMPLETE:
                self._log("  ❌ 未完成 · %s%s" % (name, suffix), level=LEVEL_ERROR)
            else:
                self._log("  ⚠ 未能确认 · %s%s" % (name, suffix), level=LEVEL_WARN)

        self._log("  ──────────────────────────────────", level=LEVEL_BLUE)
        parts = ["完成 %d 个" % done]
        if incomplete:
            parts.append("未完成 %d 个" % incomplete)
        if unknown:
            parts.append("未能确认 %d 个" % unknown)
        level = LEVEL_OK if done == len(rows) else LEVEL_WARN
        self._log("  结论：%s" % "，".join(parts), level=level)
        self._log(bar, level=LEVEL_BLUE)
        self._log("")

    @staticmethod
    def _max_run_min(p):
        """等待阶段兜底上限；off 模式不施加单任务等待上限。"""
        mode = str(p.get("max_run_mode") or "").strip().lower()
        if mode == "off":
            return None
        try:
            value = float(p.get("max_run_min", 0) or 0)
        except (TypeError, ValueError):
            value = 0.0
        return value if mode != "auto" and value > 0 else DEFAULT_MAX_RUN_MIN

    @staticmethod
    def _idle_close_min(p):
        """完成证据出现后日志静默多久自动收尾（分钟，支持小数）：
        idle_close_min 配置优先，否则 DEFAULT_IDLE_CLOSE_MIN；显式 0 = 关闭
        该判定（日志仍有新输出时永远不会触发，可放心保持默认开启）。"""
        try:
            value = float(p.get("idle_close_min", -1))
        except (TypeError, ValueError):
            value = -1.0
        return DEFAULT_IDLE_CLOSE_MIN if value < 0 else value

    def _handle_wait_anomaly(self, p, wait_result, stopped):
        """helper 模式等待异常（超时/失败证据/完成证据）时的提示与清理。

        脚本助手还挂着（超时）、已确认失败、已确认完成但常驻不退、或已
        完成且长时间无新日志时，把助手和游戏都收掉，后续任务才能正常
        串行，而不是被常驻脚本拖到天亮。
        """
        if stopped or wait_result not in ("timeout", "task_timeout",
                                          "queue_timeout", "failed",
                                          "done", "idle_done"):
            return
        if wait_result == "failed":
            self._tlog("[警告] 脚本日志已报告任务失败，结束等待并清理进程。",
                       level=LEVEL_WARN)
        elif wait_result == "done":
            self._tlog("[提示] 脚本日志已报告任务完成，结束等待并清理常驻进程。")
        elif wait_result == "idle_done":
            self._tlog("[提示] 脚本日志已报告任务完成且已 %d 分钟无新日志，"
                       "结束等待并清理常驻进程。"
                       % int(round(self._idle_close_min(p))))
        elif wait_result == "queue_timeout":
            self._tlog("[警告] 本次运行总时长已达上限（%s），强制收尾当前任务。"
                       % self._queue_cap_text(), level=LEVEL_WARN)
        elif wait_result == "task_timeout":
            self._tlog("[警告] 本任务耗时已超过该游戏正常上限（单任务上限 %d 分钟），"
                       "判定为卡住，强制收尾并继续下一个任务。"
                       % int(round(getattr(self._tls, "task_budget_min", 0) or 0)),
                       level=LEVEL_WARN)
        else:
            self._tlog("[警告] 等待超过 %d 分钟仍未结束，疑似脚本异常后常驻"
                       "不退，强制收尾。" % self._max_run_min(p), level=LEVEL_WARN)
        for hp in p.get("helper_processes", []):
            if _tasklist_running(hp):
                _kill(hp, self._tlog)
        for gp in p.get("game_processes", []):
            if _tasklist_running(gp):
                _kill(gp, self._tlog, label="游戏")

    def _wait_until_any_appear(self, procs, timeout_min, on_tick=None):
        if on_tick:
            on_tick()  # 即使进程列表为空也至少 poll 一次，避免日志完全没被读
        if not procs:
            return False
        deadline = time.time() + timeout_min * 60
        while time.time() < deadline:
            owner = getattr(_process_scope, "owner", None)
            if owner is not None:
                owner.observe()
            if (self._stopped() or self._queue_timeout_expired()
                    or self._task_timeout_expired()):
                return False
            if on_tick:
                on_tick()
            for proc in procs:
                if _tasklist_running(proc):
                    return True
            time.sleep(2)
        return False

    def _wait_until_all_gone(self, procs, on_tick=None, timeout_min=None,
                             abort_on_pending=False, watcher=None,
                             finish_on_done=False, idle_close_min=None):
        """等待进程全部消失，返回等待结局：
        "gone"（正常退出）/ "stopped"（用户停止）/ "timeout"（超过
        timeout_min 分钟）/ "task_timeout"（超过该游戏的单任务预算：
        本次卡住，按异常收尾继续下一个任务，而不是拖到整轮总上限）/
        "queue_timeout"（整轮运行总时长到上限）/
        "done"（日志出现完成证据且 finish_on_done 开启，脚本常驻不退）/
        "idle_done"（日志有完成证据且已 idle_close_min 分钟无新输出：
        脚本跑完没收尾——不关游戏/不退自身，等它纯浪费整轮预算）/
        "failed"（脚本日志出现失败证据且 abort_on_pending 开启）。

        timeout_min 为空时保持旧行为（无限等）；失败证据判定需要
        watcher 配合（log_watcher 的 has_pending_evidence）。
        """
        if on_tick:
            on_tick()  # 即使进程列表为空也至少 poll 一次
        if not procs:
            return "gone"
        deadline = (time.time() + timeout_min * 60) if timeout_min else None
        while True:
            owner = getattr(_process_scope, "owner", None)
            if owner is not None:
                owner.observe()
            if self._stopped():
                return "stopped"
            if on_tick:
                on_tick()
            if not any(_tasklist_running(proc) for proc in procs):
                return "gone"
            if (finish_on_done and watcher is not None
                    and watcher.has_done_evidence()):
                return "done"
            if (idle_close_min and watcher is not None
                    and watcher.has_done_evidence()
                    and watcher.idle_seconds() >= idle_close_min * 60):
                return "idle_done"
            if self._task_timeout_expired():
                return "task_timeout"
            if self._queue_timeout_expired():
                return "queue_timeout"
            if (abort_on_pending and watcher is not None
                    and getattr(watcher, "has_abort_evidence",
                                watcher.has_pending_evidence)()):
                return "failed"
            if deadline is not None and time.time() >= deadline:
                return "timeout"
            startup_stall = getattr(watcher, "startup_stall_line", None)
            if (startup_stall is not None and startup_stall() and owner is not None
                    and owner.may_restart_startup_game()):
                watcher.poll()
                if startup_stall():
                    return "startup_stalled"
            time.sleep(5)


# ---------- 管理员权限相关 ----------

def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False
