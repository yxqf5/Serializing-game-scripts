# -*- coding: utf-8 -*-
"""
脚本日志监控（与执行引擎解耦的独立模块）。

串行助手启动脚本后，增量读取脚本自身写下的日志文件，只提取三类用户关心的信息：
  - 每日奖励已完成（daily_done）      -> 金色
  - 每日奖励未完成/未领取（daily_pending）-> 红色
  - 剩余体力/理智（stamina）          -> 蓝色，只保留最新一条

用法：
    w = ScriptLogWatcher(log_file=r"...\\logs\\*.log",
                         encoding="auto",
                         daily_done_patterns=["每日实训已完成"],
                         daily_pending_patterns=["未检测到每日实训奖励"],
                         stamina_patterns=["开拓力"])
    w.start()          # 记录起始位置
    w.poll()           # 等待期间周期性调用，增量读取
    result = w.finish()# 返回 {"daily_done": [...], "daily_pending": [...], "stamina": [...], "task_status": "completed"}
"""

import os
import glob
import gzip
import json
from datetime import datetime
import re
import time

try:
    import ctypes
except Exception:
    ctypes = None

DEFAULT_ENCODINGS = ["utf-8", "gbk"]

# 多字节编码一个字符最多占 3 个字节（utf-8 三字节序列 / gbk 双字节）
MAX_INCOMPLETE_TAIL = 3

# 单次 poll 最多读入的字节数：脚本异常时一次性倾泻超大日志也不会内存爆涨，
# 剩余增量由后续 poll 分批消化
MAX_POLL_READ = 8 * 1024 * 1024

# OneDragon / March7th 的本轮启动记录，用来识别脱离启动器进程树的游戏。
_GAME_LAUNCH_RE = re.compile(
    r'(?:尝试自动启动游戏\s+路径为\s+|游戏启动[：:]\s*)"?(.+?\.exe)"?(?:\s|$)',
    re.IGNORECASE,
)

# MAA 掉落行(StageDropsTask 的 JSON)里的 物品名+数量 对，用于压缩成
# 「龙门币×40000」一类的短文本放进汇总行
_ITEM_QTY_RE = re.compile(r'"itemName":"([^"]+)","quantity":(\d+)')
# 汇总行展示用的纯文本行：去掉常见的时间戳前缀
_TS_PREFIX_RES = (
    re.compile(r"^\[[0-9:.\-/ ,]+\]\s*"),
    re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\s*\|?\s*"),
    re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\s*\|?\s*"),
)
# 时间戳之后的日志级别词（INFO | 等）
_LEVEL_RE = re.compile(r"^(?:DEBUG|TRACE|WARN(?:ING)?|ERROR|INFO|TRC|DBG|INF)\b\s*\|?\s*")

# 预设任务完成状态（runner_core 据此输出「已完成 / 未完成」）
TASK_COMPLETED = "completed"
TASK_INCOMPLETE = "incomplete"
TASK_UNKNOWN = "unknown"

if ctypes and os.name == "nt":
    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_ulong),
                    ("dwHighDateTime", ctypes.c_ulong)]

    class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", ctypes.c_ulong),
            ("ftCreationTime", _FILETIME),
            ("ftLastAccessTime", _FILETIME),
            ("ftLastWriteTime", _FILETIME),
            ("dwVolumeSerialNumber", ctypes.c_ulong),
            ("nFileSizeHigh", ctypes.c_ulong),
            ("nFileSizeLow", ctypes.c_ulong),
            ("nNumberOfLinks", ctypes.c_ulong),
            ("nFileIndexHigh", ctypes.c_ulong),
            ("nFileIndexLow", ctypes.c_ulong),
        ]


def _file_identity(path):
    """
    Windows 下返回文件的身份标识 (卷序列号, 文件索引高, 低)。

    同一路径被替换成新文件时索引必然变化，与创建时间戳精度无关；
    失败（文件不存在等）返回 None。非 Windows 平台也返回 None。
    """
    if os.name != "nt" or not ctypes:
        return None
    GENERIC_READ = 0x80000000
    FILE_SHARE_READ = 0x1
    FILE_SHARE_WRITE = 0x2
    FILE_SHARE_DELETE = 0x4
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    handle = ctypes.windll.kernel32.CreateFileW(
        path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
    if handle == INVALID_HANDLE_VALUE:
        return None
    try:
        info = _BY_HANDLE_FILE_INFORMATION()
        if not ctypes.windll.kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)):
            return None
        return (info.dwVolumeSerialNumber, info.nFileIndexHigh, info.nFileIndexLow)
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _decode_incremental(data, encodings):
    """
    增量解码新增字节，处理「多字节字符被两次 poll 截断」的情况。

    返回 (text, pending)：
      - text    本块能完整解码出的文本
      - pending 可能属于下一个多字节字符的尾部字节，须与下次读到的数据拼接后再解码

    解码失败时先尝试去掉末尾 1..3 字节重试（截断的多字节字符会让整体解码报错）；
    若仍失败（文件本身混入坏字节）则 utf-8 容错兜底且不保留 pending。
    """
    if not data:
        return "", b""
    text, enc = _try_decode(data, encodings)
    if text is not None:
        return text, b""
    for drop in range(1, min(MAX_INCOMPLETE_TAIL, len(data)) + 1):
        text, enc = _try_decode(data[:-drop], encodings)
        if text is not None:
            return text, data[-drop:]
    return data.decode("utf-8", errors="replace"), b""


def _try_decode(data, encodings):
    """按候选编码顺序严格解码；全部失败返回 (None, None)。"""
    for enc in encodings:
        try:
            return data.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return None, None


def _decode_lossy(data, encodings):
    """按候选编码顺序容错解码（用于流末尾的残留字节）；绝不抛异常。"""
    for enc in encodings:
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def resolve_log_file(pattern):
    """
    解析 log_file 配置（支持 glob 通配，多个匹配时取修改时间最新者）。
    返回规范化绝对路径；找不到返回 None。
    """
    pattern = (pattern or "").strip().strip('"')
    if not pattern:
        return None
    if not glob.has_magic(pattern):
        path = os.path.normpath(pattern)
        return path if os.path.isfile(path) else None
    matches = [os.path.normpath(f) for f in glob.glob(pattern) if os.path.isfile(f)]
    if not matches:
        return None
    return max(matches, key=lambda f: os.path.getmtime(f))


def _trim_reward_text(line):
    """数量行 → 汇总行展示文本：去时间戳/日志级别前缀。

    OneDragon 式的指令行（「指令[体力刷本] 执行成功 返回状态 剩余电量 48」）
    只保留最后一个「返回状态」之后的结果，避免整行指令链进汇总行。
    """
    line = line.strip()
    for ts_re in _TS_PREFIX_RES:
        line = ts_re.sub("", line)
    line = _LEVEL_RE.sub("", line).strip()
    if "返回状态" in line:
        line = line.split("返回状态")[-1].strip()
    return line


def compact_reward_lines(lines, max_items=4):
    """把匹配到的数量行压缩成适合放进汇总行的短文本列表。

    MAA 掉落行（StageDropsTask 的 JSON）提取 itemName/quantity 并跨行
    累计同名物品（一天多次剿灭的总量）；其它行去时间戳/级别前缀后保留
    （如「开拓力剩余26/300」「剩余电量 48」）。
    返回最多 max_items 条（如 ["龙门币×160000", "声望×6912"]）。
    """
    totals, order, others = {}, [], []
    for raw in lines:
        pairs = _ITEM_QTY_RE.findall(raw)
        if pairs:
            for name, qty in pairs:
                if name not in totals:
                    totals[name] = 0
                    order.append(name)
                try:
                    totals[name] += int(qty)
                except ValueError:
                    continue
        else:
            text = _trim_reward_text(raw)
            if text and text not in others:
                others.append(text)
    out = ["%s×%d" % (name, totals[name]) for name in order]
    return (out + others)[:max_items]


def _dedup_keep_order(lines):
    seen = set()
    out = []
    for line in lines:
        if line not in seen:
            seen.add(line)
            out.append(line)
    return out


def resolve_task_status(done_lines, pending_lines,
                        done_configured=True, pending_configured=True):
    """
    根据提取到的完成/失败行，判断脚本预设任务是否完成。

    规则（与各脚本实测日志约定保持一致）：
    - 两类关键词都没配置：无法从日志判断，返回 unknown。
    - 同时命中完成和失败：按已完成处理。崩铁 March7th 完成后会再次
      检测奖励并打印「未检测到」，这不是真正的失败。
    - 配置了完成关键词：只要没看到完成行，就视为未完成。
    - 只配置了失败关键词（MaaEnd/OneDragon 等）：看到失败行才算未完成，
      没有失败行视为已完成（这些脚本正常跑完不会写失败日志）。
    """
    if not done_configured and not pending_configured:
        return TASK_UNKNOWN
    if done_configured and done_lines:
        return TASK_COMPLETED
    if pending_configured and pending_lines:
        return TASK_INCOMPLETE
    if done_configured:
        return TASK_INCOMPLETE
    # 只配置了失败关键词，且没有命中失败行
    return TASK_COMPLETED


class ScriptLogWatcher:
    """跟踪一个日志文件的增量变化，按三类语义关键词提取本次运行的关键信息。"""

    def __init__(self, log_file="", encoding="auto",
                 daily_done_patterns=None, daily_pending_patterns=None,
                 stamina_patterns=None, reward_patterns=None,
                 max_per_category=20, diagnostic_patterns=None):
        self.pattern = (log_file or "").strip().strip('"')
        self.encoding = encoding or "auto"
        self.daily_done_re = self._compile(daily_done_patterns)
        self.daily_pending_re = self._compile(daily_pending_patterns)
        self.stamina_re = self._compile(stamina_patterns)
        self.reward_re = self._compile(reward_patterns)
        self.diagnostic_re = self._compile(diagnostic_patterns)
        self.max_per_category = max(1, int(max_per_category))

        self.path = None
        self._offset = 0
        self._pending = b""     # 上次 poll 未解完的多字节尾部
        self._partial = ""      # 上次 poll 未写完（无换行结尾）的半行
        self._identity = None   # Windows 文件身份（卷序列号+文件索引），识别替换
        self._last_activity = None  # 最后一次读到新内容的时间（供执行引擎判静默）
        self._daily_done = []
        self._daily_pending = []
        self._stamina = []
        self._rewards = []
        self._diagnostics = []
        self.game_launch_path = None
        self.game_launch_sequence = 0

    @staticmethod
    def _compile(patterns):
        parts = []
        for p in patterns or []:
            p = (p or "").strip()
            if not p:
                continue
            try:
                parts.append(re.compile(p, re.IGNORECASE))
            except re.error:
                parts.append(re.compile(re.escape(p), re.IGNORECASE))
        return parts

    def _encodings(self):
        enc = (self.encoding or "auto").strip().lower()
        if enc in ("gbk", "gb2312", "gb18030", "cp936"):
            return ["gbk"]
        if enc == "utf-8":
            return ["utf-8"]
        return DEFAULT_ENCODINGS

    def start(self):
        """记录起始位置；返回监控是否就绪（含「等待文件出现」的待跟随态）。

        日志文件可能要等脚本启动后才创建（固定路径的首次运行、脚本启动时
        先清理旧日志再建新文件的窗口期）。此时不再整轮放弃提取，而是进入
        待跟随状态（path=None），poll() 探测到文件出现后自动从头监控。
        """
        self.game_launch_path = None
        self.game_launch_sequence = 0
        self.path = resolve_log_file(self.pattern)
        self._offset = 0
        self._pending = b""
        self._partial = ""
        self._identity = None
        # 本次运行开始的墙钟时刻：轮转跟随只认这之后创建的文件
        self._started_at = time.time()
        # 静默计时锚点：从启动起算，读到新内容时刷新
        self._last_activity = self._started_at
        if self.path:
            try:
                self._offset = os.path.getsize(self.path)
            except OSError:
                self._offset = 0
            self._identity = _file_identity(self.path)
        return True

    def _should_follow(self, path):
        """是否跟随切换到候选日志文件：只认本次运行期间创建的文件。

        轮转探测按 mtime 取最新，旧文件若被外部触碰（其他实例、编辑器、
        同步盘）会被误选；从头读会把整份旧日志当成本次新增行，造成关键词
        误判。当前文件已不存在（被删除/改名）时必须跟随，否则监控中断。
        """
        if self.path is None or not os.path.exists(self.path):
            return True
        try:
            ctime = os.path.getctime(path)
        except OSError:
            return True
        return ctime >= self._started_at - 2.0

    def poll(self):
        """增量读取新增行；自动识别日志轮转（文件被替换/清空时从头读）。

        path 为 None（待跟随态）时先探测文件是否已出现，出现即接管。
        """
        path = resolve_log_file(self.pattern)
        if not path:
            return
        if self.path is not None and path != self.path and not self._should_follow(path):
            path = self.path
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        identity = _file_identity(path)
        if path != self.path or size < self._offset or (
                self._identity is not None and identity is not None
                and identity != self._identity):
            # 日志轮转：换文件/被替换/被清空（含新文件比旧 offset 更大的情况）。
            # 先把旧流自上次读取以来的未读尾部找回来（改名归档/复制截断都会
            # 让这段内容从当前路径消失），再从头读新文件，避免恰好落在
            # 轮转窗口里的关键行永久丢失（runner 轮询间隔 5 秒，高频日志
            # 每次轮转平均有上百 KB 积压）。
            self._drain_before_rotation()
            self.path = path
            self._offset = 0
            self._pending = b""
            self._partial = ""
            self._identity = identity
        if size <= self._offset:
            return
        try:
            with open(path, "rb") as f:
                f.seek(self._offset)
                data = f.read(MAX_POLL_READ)
        except OSError:
            return
        self._offset += len(data)
        if data:
            # 有新内容即刷新静默计时（轮转从头读也算新内容）
            self._last_activity = time.time()
        if self._pending:
            data = self._pending + data
        text, self._pending = _decode_incremental(data, self._encodings())
        if self._partial:
            # 上次未写完的半行拼到本次文本前，凑成完整行再分类
            text = self._partial + text
            self._partial = ""
        parts = text.splitlines()
        if text and not text.endswith(("\n", "\r")) and parts:
            # 最后一行还没写完（无换行结尾），与下一块拼成完整行再分类，
            # 避免一行被两次 poll 截断时漏报/误报
            self._partial = parts.pop()
        for line in parts:
            self._classify_line(line)

    def _drain_stream(self, path, offset):
        """一次性读出 path 自 offset 起的剩余字节并分类（不改动路径/偏移簿记）。

        轮转找回专用：供 _drain_before_rotation 在重置前把旧流尾部收进来。
        复用与 poll 相同的解码与半行拼接状态（_pending/_partial 属于旧流）。
        """
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        if size <= offset:
            return
        try:
            with open(path, "rb") as f:
                f.seek(offset)
                data = f.read(MAX_POLL_READ)
        except OSError:
            return
        if data:
            self._last_activity = time.time()
        if self._pending:
            data = self._pending + data
        text, self._pending = _decode_incremental(data, self._encodings())
        if self._partial:
            text = self._partial + text
        parts = text.splitlines()
        # 归档文件的最后半行不再等待拼接（随后轮转分支会清空拼接状态）
        for line in parts:
            self._classify_line(line)

    def _drain_before_rotation(self):
        """轮转重置前的旧流尾部找回钩子，默认尝试当前路径的剩余字节。

        旧文件还在（复制后截断、被替换前的瞬间）时直接读完；改名式轮转
        由子类按归档命名规则扩展（见 _ArchiveFollowLogWatcher）。
        """
        if not self.path or self._offset <= 0:
            return
        self._drain_stream(self.path, self._offset)

    def _classify_line(self, line):
        line = line.strip()
        if not line:
            return
        launch = _GAME_LAUNCH_RE.search(line)
        if launch:
            self.game_launch_path = launch.group(1).strip().strip('"')
            self.game_launch_sequence += 1
        if self.diagnostic_re and any(r.search(line) for r in self.diagnostic_re):
            # 诊断独立于完成判定：暂时错误不能推翻稍后真正的领奖成功。
            self._diagnostics.append(line)
            self._diagnostics = _dedup_keep_order(self._diagnostics)[-self.max_per_category:]
        if self.reward_re and any(r.search(line) for r in self.reward_re):
            # 数量行独立记录，不占用其它分类：同一行可同时是体力行
            # （如崩铁「开拓力剩余26/300」既进 ⚡ 也进汇总行的 📦）
            self._rewards.append(line)
        if self.stamina_re and any(r.search(line) for r in self.stamina_re):
            # 体力/理智：只保留最新一条
            self._stamina = [line]
        elif self.daily_pending_re and any(r.search(line) for r in self.daily_pending_re):
            self._daily_pending.append(line)
        elif self.daily_done_re and any(r.search(line) for r in self.daily_done_re):
            self._daily_done.append(line)

    def _flush_tail(self):
        """流结束时处理尚未成行的残留（未完成的多字节尾部 + 未换行的最后一行）。"""
        if not self._pending and not self._partial:
            return
        tail = self._partial
        self._partial = ""
        if self._pending:
            tail += _decode_lossy(self._pending, self._encodings())
            self._pending = b""
        if tail:
            self._classify_line(tail)

    def has_pending_evidence(self):
        """等待期间快速判定：是否已提取到「每日未完成/失败」证据行。

        供执行引擎在等待循环里提前收尾（任务配置 abort_on_pending 时）：
        脚本自己在日志里报了失败，就没必要再等它退出。
        """
        return bool(self._daily_pending)

    def has_done_evidence(self):
        """等待期间快速判定：是否已提取到「每日完成」证据行。

        供执行引擎在等待循环里提前收尾（任务配置 finish_on_done 时）：
        脚本日志已报告完成但进程常驻不退（如 MaaEnd 跑完不自动退出），
        就没必要再空等它退出。
        """
        return bool(self._daily_done)

    def idle_seconds(self):
        """距脚本日志最后一次新增内容的秒数（尚未 start 过时返回 0）。

        供执行引擎判定「完成证据已出现 + 日志长时间静默」：脚本跑完了
        却没收尾（不关游戏/不退自身）时，等待循环据此自动收尾。
        """
        if self._last_activity is None:
            return 0.0
        return max(0.0, time.time() - self._last_activity)

    def finish(self):
        """
        返回本次运行提取的信息（每类去重后最多保留最新 max_per_category 条）。

        返回 dict：daily_done / daily_pending / stamina / reward 为行列表
        （reward 另有 reward_compact：压缩聚合后的短文本，供汇总行展示），
        truncated 为 {分类: bool}，标记该分类是否因超出上限被截断；
        task_status 为 completed / incomplete / unknown，供运行器输出
        明确的「任务已完成 / 任务未完成」结论。
        """
        self._flush_tail()
        out = {}
        truncated = {"daily_done": False, "daily_pending": False,
                     "stamina": False, "reward": False}
        for key, collected in (
            ("daily_done", self._daily_done),
            ("daily_pending", self._daily_pending),
            ("stamina", self._stamina),
            ("reward", self._rewards),
        ):
            uniq = _dedup_keep_order(collected)
            if len(uniq) > self.max_per_category:
                truncated[key] = True
                uniq = uniq[-self.max_per_category:]
            out[key] = uniq
        out["truncated"] = truncated
        out["diagnostics"] = list(self._diagnostics)
        out["reward_compact"] = compact_reward_lines(out["reward"])
        out["task_status"] = resolve_task_status(
            out["daily_done"], out["daily_pending"],
            done_configured=bool(self.daily_done_re),
            pending_configured=bool(self.daily_pending_re),
        )
        return out


class OneDragonLogWatcher(ScriptLogWatcher):
    """识别首次进游戏时最后一个有意义的操作及其后的静默。"""

    STARTUP_IDLE_SECONDS = 120
    _OPERATION = re.compile(
        r"指令\[\s*(.*?)\s*\]\s+(节点 .+?|执行成功|执行失败)\s+返回状态\s*(.*)$")
    _WAIT_STATES = {"返回重试", "未知画面", "未获取到游戏截图"}

    def start(self):
        self._startup_line = None
        self._startup_finished = False
        return super().start()

    def _classify_line(self, line):
        super()._classify_line(line)
        if self._startup_finished or not self.game_launch_sequence:
            return
        match = self._OPERATION.search(line.strip())
        if not match:
            return
        operation, step, status = match.groups()
        if operation == "进入游戏" and step.endswith("画面识别") and status in self._WAIT_STATES:
            self._startup_line = line.strip()
        elif self._startup_line is not None or (
                operation == "进入游戏" and (step.startswith("执行") or "点击进入游戏" in (step + status))):
            # 一旦越过首次识别等待，后续登录、更新、切号和日常都不整项重跑。
            self._startup_finished = True
            self._startup_line = None

    def startup_stall_line(self):
        if (self._startup_line and not self.has_done_evidence()
                and self.idle_seconds() >= self.STARTUP_IDLE_SECONDS):
            return self._startup_line
        return None


class _ArchiveFollowLogWatcher(ScriptLogWatcher):
    """改名归档式轮转的找回监控：旧文件被改名后仍能续读未读尾部。

    MaaEnd 的 maafw.log 每 5 分钟左右整体改名为 maafw.bak.<时间>.log 并
    新建同名文件。轮转检测触发时旧路径已不存在，基类排水读不到任何东西；
    本类按归档通配符找到刚归档的文件，从上次偏移继续读——无论轮转是
    改名式还是复制式都恰好覆盖未读积压（旧归档因比偏移短而自然空读）。

    只认本次运行期间写过的归档（mtime ≥ 启动时刻）：若某天轮转改为原地
    清空、不再产生新归档，目录里上次运行留下的更大旧归档会被误当作续读
    目标，把昨天的事件行注入本次判定（假成功）。
    """

    _archive_glob = ""
    _TIMESTAMP = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\]")

    def start(self):
        self._read_compressed = set()
        return super().start()

    def poll(self):
        super().poll()
        if not (self._archive_glob and self.path):
            return
        folder = os.path.dirname(os.path.abspath(self.path))
        cutoff = datetime.fromtimestamp(self._started_at).isoformat(sep=" ", timespec="milliseconds")
        # MaaFramework 可能在轮转之后才生成 .gz，不能只在替换当下找归档。
        for path in glob.glob(os.path.join(folder, self._archive_glob + ".gz")):
            if path in self._read_compressed:
                continue
            try:
                if os.path.getmtime(path) < self._started_at - 2.0:
                    continue
                with gzip.open(path, "rt", encoding="utf-8", errors="replace") as stream:
                    events = []
                    for line in stream:
                        if ("[msg=Tasker.Task." not in line
                                and "[msg=Node.PipelineNode.Failed]" not in line):
                            continue
                        timestamp = self._TIMESTAMP.match(line)
                        if timestamp and timestamp.group(1) >= cutoff:
                            events.append(line)
            except (OSError, EOFError):
                continue  # 压缩还没写完，等下次轮询。
            self._read_compressed.add(path)
            for line in events:
                self._classify_line(line)

    def _drain_before_rotation(self):
        super()._drain_before_rotation()
        if not (self._archive_glob and self.path):
            return
        folder = os.path.dirname(os.path.abspath(self.path))
        newest, newest_mtime = None, None
        for cand in glob.glob(os.path.join(folder, self._archive_glob)):
            try:
                mtime = os.path.getmtime(cand)
            except OSError:
                continue
            if mtime < self._started_at - 2.0:
                continue   # 上次运行留下的旧归档：不是本次轮转的产物
            if newest is None or mtime > newest_mtime:
                newest, newest_mtime = cand, mtime
        if newest is not None:
            self._drain_stream(newest, self._offset)


class _MaaEndServiceLogWatcher(ScriptLogWatcher):
    """按 JSON 字段捕捉明确的任务中止，不依赖字段顺序或空格。"""

    def _classify_line(self, line):
        try:
            detail = json.loads(line)
        except (ValueError, TypeError):
            return
        if isinstance(detail, dict) and detail.get("stop_task") is True:
            self._daily_pending.append(line)


class _MaaEndClientLogWatcher(ScriptLogWatcher):
    """客户端的任务失败事件只留时间、任务编号和节点名。"""

    _FAILURE = re.compile(
        r"\[telemetry\] task failure\b.*?\btask_id=(\d+)\s+task=([A-Za-z_][A-Za-z_0-9]*)\b")
    _TIME = re.compile(r"^\[\d{4}-\d{2}-\d{2}\]\[(\d{2}:\d{2}:\d{2})\]")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.failures = {}

    def start(self):
        self.failures.clear()
        return super().start()

    def _classify_line(self, line):
        match = self._FAILURE.search(line)
        if not match:
            return
        timestamp = self._TIME.search(line)
        self.failures[int(match.group(1))] = (
            match.group(2), timestamp.group(1) if timestamp else "")


def maaend_daily_plan(launcher):
    """按启用顺序读取活动实例，每轮记录领奖前是否配置了切号。"""
    path = os.path.join(os.path.dirname(launcher), "config", "mxu-MaaEnd.json")
    try:
        with open(path, encoding="utf-8-sig") as stream:
            config = json.load(stream)
        instances = config["instances"]
        active = config.get("lastActiveInstanceId")
        if active:
            instances = [i for i in instances if i["id"] == active]
        if len(instances) != 1:
            return (), "无法确定 MaaEnd 当前实例"
        instance = instances[0]
        controller = instance.get("controllerName")
        plan = []
        switch = False
        for task in instance["tasks"]:
            enabled = task.get("enabledByController", {}).get(controller, task.get("enabled"))
            if not isinstance(enabled, bool):
                return (), "无法读取 MaaEnd 任务开关"
            if not enabled:
                continue
            if task["taskName"] == "AccountSwitch":
                switch = True
            elif task["taskName"] == "DailyRewards":
                plan.append(switch)
                switch = False
        if not plan:
            return (), "MaaEnd 当前实例未启用日常领奖"
        return tuple(plan), ""
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return (), "读取 MaaEnd 当前任务配置失败"


class MaaEndLogWatcher(ScriptLogWatcher):
    """以本轮启动前的任务计划、原生任务事件和整队列收尾共同判定。"""

    _EVENT = re.compile(r"\[msg=(Tasker\.Task\.(?:Succeeded|Failed)|Node\.PipelineNode\.Failed)\]"
                        r"\s+\[details=")
    _CRITICAL = {"AccountSwitchStart", "DailyRewardStart", "AccountSwitch", "DailyRewards"}

    def __init__(self, *args, task_log_file="", service_log_file="",
                 client_log_file="", daily_plan=(), plan_error="", **kwargs):
        self.daily_plan = daily_plan
        self.plan_error = plan_error
        self.expected = len(daily_plan)
        super().__init__(*args, **kwargs)
        self.task_log = _ArchiveFollowLogWatcher(
            log_file=task_log_file, encoding="utf-8",
            daily_done_patterns=[r'\[msg=Tasker\.Task\.Succeeded\].*"entry"\s*:\s*"(?:AccountSwitchStart|DailyRewardStart)"'],
            daily_pending_patterns=[
                r'\[msg=Tasker\.Task\.Failed\]',
                r'\[msg=Node\.PipelineNode\.Failed\].*"name"\s*:\s*"(?:AccountSwitchStart|DailyRewardStart)"',
            ],
        )
        self.task_log._archive_glob = "maafw.bak.*.log"
        self.service_log = _MaaEndServiceLogWatcher(
            log_file=service_log_file, encoding="utf-8")
        self.client_log = _MaaEndClientLogWatcher(
            log_file=client_log_file, encoding="utf-8",
        )

    def start(self):
        ready = super().start()
        self.task_log.start()
        self.service_log.start()
        self.client_log.start()
        return ready

    def poll(self):
        super().poll()
        self.task_log.poll()
        self.service_log.poll()
        self.client_log.poll()

    def _framework_events(self):
        for line in self.task_log._daily_done + self.task_log._daily_pending:
            match = self._EVENT.search(line)
            if not match:
                continue
            try:
                details, _ = json.JSONDecoder().raw_decode(line[match.end():])
                task_id = int(details["task_id"])
            except (ValueError, TypeError, KeyError):
                continue
            entry = details.get("entry", details.get("name", ""))
            if isinstance(entry, str) and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,100}", entry):
                yield match.group(1), task_id, entry

    def _events(self):
        successes = {}
        failed = set()
        for event, task_id, entry in self._framework_events():
            if event == "Tasker.Task.Succeeded":
                successes[task_id] = entry
            elif entry in self._CRITICAL:
                failed.add(task_id)
        for task_id, (entry, _) in self.client_log.failures.items():
            if entry in self._CRITICAL:
                failed.add(task_id)
        return successes, failed

    def _completed_accounts(self):
        """按原生递增任务编号去重。首轮可直接在线，切号失败仍由关键失败拦截。"""
        successes, failed = self._events()
        count = 0
        switched = False
        for task_id, entry in sorted(successes.items()):
            if task_id in failed:
                continue
            if entry == "AccountSwitchStart":
                switched = True
            elif entry == "DailyRewardStart":
                if count >= self.expected:
                    break
                if self.daily_plan[count] and not switched:
                    continue
                count += 1
                switched = False
        return count

    def has_pending_evidence(self):
        return (super().has_pending_evidence()
                or any(event != "Tasker.Task.Succeeded" and entry in self._CRITICAL
                       for event, _, entry in self._framework_events())
                or self.service_log.has_pending_evidence()
                or any(entry in self._CRITICAL
                       for entry, _ in self.client_log.failures.values()))

    def has_abort_evidence(self):
        """只有启动失败或服务明确请求中止，才提前结束外层等待。"""
        return (super().has_pending_evidence()
                or self.service_log.has_pending_evidence())

    def has_done_evidence(self):
        return (not self.has_pending_evidence()
                and self.expected > 0 and not self.plan_error
                and self._completed_accounts() >= self.expected
                and super().has_done_evidence())

    def finish(self):
        # 自退前最后一条任务事件可能刚写盘，收尾时再读一次各日志。
        self.poll()
        result = super().finish()
        self.task_log._flush_tail()
        self.service_log._flush_tail()
        self.client_log._flush_tail()
        completed = self._completed_accounts()
        pending = list(result["daily_pending"])
        diagnostics = list(result.get("diagnostics") or [])
        for line in self.service_log._daily_pending:
            try:
                detail = json.loads(line)
            except (ValueError, TypeError):
                continue
            # 只输出明确错误和数值尺寸，不持久化原始 JSON 或账号字段。
            message = str(detail.get("message", "任务请求中止")).split("{", 1)[0][:240]
            message = re.sub(r"https?://\S+", "[链接]", message)
            message = re.sub(r"\b\d{6,}\b|\b[A-Za-z0-9_-]{24,}\b", "[标识]", message)
            reason = "MaaEnd 中止：" + message
            dimensions = [detail.get(key) for key in ("width", "height")]
            if all(isinstance(value, (int, float)) and not isinstance(value, bool)
                   for value in dimensions):
                reason += "，游戏窗口 %s×%s" % tuple(dimensions)
                if "resolution" in message.lower():
                    reason += "，要求 16:9"
            pending.append(reason)
            diagnostics.append(reason)
        for event, task_id, entry in self._framework_events():
            if event != "Tasker.Task.Succeeded":
                reason = "MaaEnd 任务失败：%s（任务 %d，%s）" % (entry, task_id, event)
                diagnostics.append(reason)
                if entry in self._CRITICAL:
                    pending.append(reason)
        for task_id, (entry, timestamp) in self.client_log.failures.items():
            reason = "MaaEnd %s任务失败：%s（任务 %d）" % (
                (timestamp + " ") if timestamp else "", entry, task_id)
            diagnostics.append(reason)
            if entry in self._CRITICAL:
                pending.append(reason)
        result["diagnostics"] = _dedup_keep_order(diagnostics)[-self.max_per_category:]
        if self.plan_error or not self.expected:
            pending.append(self.plan_error or "无法确认 MaaEnd 日常计划")
        elif completed < self.expected:
            pending.append("终末地日常仅确认 %d/%d 轮完成。" % (completed, self.expected))
        elif not pending and result["daily_done"]:
            result["daily_done"].append("终末地日常已确认 %d/%d 轮完成。" % (completed, self.expected))
        if pending:
            result["daily_pending"] = _dedup_keep_order(pending)[-self.max_per_category:]
        if pending or not result["daily_done"]:
            result["daily_done"] = []
            result["task_status"] = TASK_INCOMPLETE
        return result
