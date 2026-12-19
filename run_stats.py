# -*- coding: utf-8 -*-
"""运行日志统计:从 logs/*.md 估算耗时(纯逻辑,与界面解耦)。

两类口径:
1. 整轮「正常完整运行」耗时 → 单轮运行总时长上限(queue_timeout_min)的
   默认值与一键重置:
   - 只统计结果为「全部完成」的运行记录(队列自然跑完且没有任务未完成)。
   - 只统计游戏数等于日志中最大队列的记录,过滤掉只补跑一两个游戏的短记录。
   - 用户停止/启动失败/部分未完成的记录不代表正常耗时,不参与统计。
2. 单个游戏(任务块)的成功耗时 → 该游戏的单任务超时预算
   (resolve_task_budgets):任务结论、每日完成证据一致且没有强制收尾才算成功；
   同一天同一游戏的后续补跑不参与平均，避免短补跑拉低上限。

设置键:settings.json 的 queue_timeout_min(整数分钟;0 = 不限制)。
"""

import os
import re
import datetime
import statistics
import threading
import math

import log_saver

# 设置键与取值范围
QUEUE_TIMEOUT_KEY = "queue_timeout_min"
MAX_TIMEOUT_MIN = 1440        # 上限 24 小时(手工改 settings.json 时兜底)
OFF_VALUE = 0                 # 0 = 不限制
# 无任何可统计日志时的兜底默认(与单任务 DEFAULT_MAX_RUN_MIN 同量级,宁大勿小:
# 上限设低了会把跑得慢但正常的整轮误杀)
FALLBACK_TIMEOUT_MIN = 120

# 「## 运行记录 · 第 N 次 · HH:MM:SS → HH:MM:SS · 结果」(log_saver 生成)
_TITLE_RE = re.compile(
    r"^运行记录 · 第 \d+ 次 · (\d{2}:\d{2}:\d{2}) → (\d{2}:\d{2}:\d{2}) · (.+)$")
# 摘要行「- 共 5 个游戏，完成 3 个，2 个未完成」
_GAMES_RE = re.compile(r"- 共 (\d+) 个游戏，完成 (\d+) 个")
_NORMAL_RESULT = "全部完成"


def parse_record_title(title):
    """解析运行记录标题 → (start_dt, end_dt, result)；格式不符返回 None。

    title 为 split_run_records 返回的去掉「## 」前缀的标题行。
    跨天运行（结束时刻小于开始时刻，如 23:59 → 00:25）按 +1 天计。
    """
    m = _TITLE_RE.match((title or "").strip())
    if not m:
        return None
    try:
        start = datetime.datetime.strptime(m.group(1), "%H:%M:%S")
        end = datetime.datetime.strptime(m.group(2), "%H:%M:%S")
    except ValueError:
        return None
    if end < start:
        end += datetime.timedelta(days=1)
    return start, end, m.group(3).strip()


def _read_log_texts(log_dir):
    """逐个读出日志目录里全部日志文本(文件名, 文本)，按日期升序。

    读失败的文件跳过。两类统计(整轮记录/任务块)共用，也是缓存计数
    的观测点(每次未命中缓存的收集恰好调用一次)。
    """
    for name in reversed(log_saver.list_log_days(log_dir)):   # 倒序 → 升序
        path = os.path.join(log_dir, name)
        try:
            with open(path, "r", encoding="utf-8") as f:
                yield name, f.read()
        except OSError:
            continue


# ---------- 目录指纹缓存 ----------
# 设置页 refresh 一次会对同一目录连做 resolve_queue_timeout_min +
# estimate_stats(两次全量读盘+正则),开跑线程也要 collect 任务块;
# 日志目录几十个文件、每个上百 KB,每次全读在 UI 线程上会卡顿,保留
# 策略「一直保存」时更明显。指纹 = 文件名+mtime+大小 的集合,新日志
# 落盘/清理旧文件都会改变指纹自动失效,命中缓存读的仍是最新数据。
_CACHE_MAX_DIRS = 8
_collect_lock = threading.Lock()
_collect_cache = {"run": {}, "task": {}}   # kind -> {log_dir: (指纹, 记录列表)}


def _dir_fingerprint(log_dir):
    parts = []
    for name in log_saver.list_log_days(log_dir):
        try:
            st = os.stat(os.path.join(log_dir, name))
            parts.append("%s:%d:%d" % (name, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    return "|".join(parts)


def _cached_collect(kind, log_dir, collect_fn):
    """带指纹缓存的收集入口:目录未变时直接返回上次解析结果。"""
    key = os.path.abspath(log_dir or "")
    fp = _dir_fingerprint(log_dir)
    with _collect_lock:
        hit = _collect_cache[kind].get(key)
        if hit is not None and hit[0] == fp:
            return hit[1]
    records = collect_fn(log_dir)
    with _collect_lock:
        cache = _collect_cache[kind]
        cache[key] = (fp, records)
        while len(cache) > _CACHE_MAX_DIRS:   # 逐出最旧目录(测试临时目录会累积)
            cache.pop(next(iter(cache)))
    return records


def collect_run_records(log_dir):
    """读取 logs 目录全部日志，返回运行记录列表（按文件日期升序）。

    每条：{"date", "minutes", "result", "games", "done"}。标题或摘要
    解析失败的记录跳过（旧版本日志可能缺「共 N 个游戏」行）。
    目录未变化时走指纹缓存,不再重复读盘解析。
    """
    return _cached_collect("run", log_dir, _collect_run_records_uncached)


def _collect_run_records_uncached(log_dir):
    records = []
    for name, text in _read_log_texts(log_dir):
        for title, body in log_saver.split_run_records(text):
            parsed = parse_record_title(title)
            if parsed is None:
                continue
            start, end, result = parsed
            g = _GAMES_RE.search(body)
            records.append({
                "date": name[:10],
                "minutes": (end - start).total_seconds() / 60.0,
                "result": result,
                "games": int(g.group(1)) if g else 0,
                "done": int(g.group(2)) if g else 0,
            })
    return records


def normal_full_minutes(records):
    """「正常完整运行」的耗时列表（分钟）。

    口径：结果为「全部完成」且游戏数等于日志中出现的最大队列规模——
    小队列的记录多半是补跑个别游戏的短运行，混进来会把平均耗时拉得
    远低于一次完整挂机，导致上限误杀正常任务。
    """
    if not records:
        return []
    max_games = max(r["games"] for r in records)
    if max_games <= 0:
        return []
    return [r["minutes"] for r in records
            if r["result"] == _NORMAL_RESULT and r["games"] == max_games]


def estimate_stats(log_dir):
    """汇总统计：{n, avg, median, max, min}（分钟，一位小数）；无数据 n=0。"""
    minutes = normal_full_minutes(collect_run_records(log_dir))
    if not minutes:
        return {"n": 0, "avg": None, "median": None, "max": None, "min": None}
    return {"n": len(minutes),
            "avg": round(statistics.mean(minutes), 1),
            "median": round(statistics.median(minutes), 1),
            "max": round(max(minutes), 1),
            "min": round(min(minutes), 1)}


def suggest_timeout_min(log_dir):
    """建议的总时长上限（分钟）= 正常完整运行的平均耗时；无数据返回 None。"""
    stats = estimate_stats(log_dir)
    if not stats["n"]:
        return None
    return int(round(stats["avg"]))


def normalize_timeout_min(value, default=None):
    """settings 里的 queue_timeout_min → 合法分钟数（0 = 不限制）。

    缺省/非法/负数回退 default（可为 None，由调用方再兜底）；超过
    MAX_TIMEOUT_MIN 时夹回上限。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if v < 0:
        return default
    return min(int(round(v)), MAX_TIMEOUT_MIN)


def resolve_queue_timeout_min(settings, log_dir):
    """最终生效的单轮时长上限：设置值优先，否则按日志估算，再否则兜底默认。"""
    fallback = suggest_timeout_min(log_dir)
    if fallback is None:
        fallback = FALLBACK_TIMEOUT_MIN
    return normalize_timeout_min(settings.get(QUEUE_TIMEOUT_KEY), default=fallback)


# ---------- 单游戏(任务块)耗时统计 ----------

# 自动上限按每日首次任务尝试中的真实成功块平均耗时 × 1.5，向上取整。
# 旧日志里有「已完成」但实际上强制超时的记录；收集阶段先剔除。
TASK_BUDGET_FACTOR = 1.5

# 任务块行(Runner 输出、log_saver 原样保存):
#   串行: [HH:MM:SS] ========== (1/3) 游戏名 ==========
#   并行: [游戏名] [HH:MM:SS] ========== ⇉ [并行] 游戏名 ==========
#   成功: [HH:MM:SS] [任务完成] 游戏名 · 已完成
#   失败: [HH:MM:SS] [任务未完成] 游戏名 · 未完成
# 结论行自身带游戏名,块归属按名字匹配——并行任务的行会与串行任务交错,
# 单指针无法跟踪并发块(旧的 cur 指针会把 A 的耗时记到 B 头上)。
_TASK_TS_RE = re.compile(r"\[(\d{2}:\d{2}:\d{2})\]")
# 插件名本身常含「·」（如“绝区零 · OneDragon · 一条龙”）。
# 必须以末尾状态词定位分隔符；只取第一个「·」会让标题与结论无法配对，
# 从而把全部历史成功样本丢掉，单任务预算失效。
_TASK_DONE_NAME_RE = re.compile(r"\[任务完成\]\s*(.+)\s*·\s*已完成(?:\s|$)")
_TASK_FAIL_NAME_RE = re.compile(r"\[任务未完成\]\s*(.+)\s*·\s*未完成(?:\s|$)")


def _task_header_name(line):
    """任务块标题行 → 游戏名;非标题行返回 None。

    标题行按连续「=」切段,取中间段并去掉序号「(1/3)」与「⇉ [并行]」前缀。
    """
    if "=" * 5 not in line:
        return None
    parts = re.split(r"={5,}", line)
    if len(parts) < 3:
        return None
    name = parts[1].strip()
    name = re.sub(r"^\(\d+/\d+\)\s*", "", name)
    name = re.sub(r"^⇉\s*\[并行\]\s*", "", name)
    return name.strip() or None


def _task_conclusion_name(line):
    """结论行 → (游戏名, 是否成功);非结论行返回 (None, None)。

    成功/失败结论行自身都带游戏名(「[任务完成] 名字 · 已完成」),
    从行内解析,与块标题按名字配对,交错书写也能正确归属。
    """
    m = _TASK_DONE_NAME_RE.search(line)
    if m:
        return m.group(1).strip(), True
    m = _TASK_FAIL_NAME_RE.search(line)
    if m:
        return (m.group(1) or "").strip(), False
    return None, None


def collect_task_records(log_dir):
    """读取全部日志,返回按时间升序的任务块记录列表。

    每条:{"date", "name", "minutes", "ok"}。块起点 = 「==========' 标题行
    时间戳,终点 = 「[任务完成]/[任务未完成]」结论行时间戳(与 Runner 单
    任务预算的计时口径一致:含前置启动、等待启动、运行与收尾全过程)。
    没有结论行的块(用户中止/日志截断)丢弃;并行任务行带线程名前缀,
    时间戳不在行首,所以用搜索而非行首匹配。并行任务与串行任务的行会
    交错,未决块按游戏名各自跟踪(pending dict),互不串块。只有完成结论、
    每日完成证据一致且没有强制收尾的任务才标记 ok。
    目录未变化时走指纹缓存,不再重复读盘解析。
    """
    return _cached_collect("task", log_dir, _collect_task_records_uncached)


def _collect_task_records_uncached(log_dir):
    records = []
    for fname, text in _read_log_texts(log_dir):
        pending = {}   # 游戏名 → {start, daily, forced}
        serial_active = None
        for line in text.splitlines():
            if line.startswith("## 运行记录"):
                # 同日多次运行的未收尾块不能向下一轮借完成证据。
                pending = {}
                serial_active = None
                continue
            owner = _task_line_owner(line, pending, serial_active)
            if "[每日完成]" in line and owner is not None:
                pending[owner]["daily"] = True
            if "[警告]" in line and ("强制收尾" in line or
                                  "等待游戏启动已超过" in line):
                # 整轮总时长到点会同时强制结束所有未决任务；普通告警
                # 按并行任务前缀或当前串行任务归属，避免串块。
                targets = (list(pending) if "本次运行总时长" in line else
                           [owner] if owner is not None else [])
                for task_name in targets:
                    pending[task_name]["forced"] = True
            ts = _TASK_TS_RE.search(line)
            if not ts:
                continue
            t = datetime.datetime.strptime(ts.group(1), "%H:%M:%S")
            hdr = _task_header_name(line)
            if hdr:
                pending[hdr] = {"start": t, "daily": False, "forced": False}
                if "⇉ [并行]" not in line:
                    serial_active = hdr
                continue
            task_name, ok = _task_conclusion_name(line)
            if task_name is None:
                continue
            if not task_name and len(pending) == 1:
                # 极旧格式结论行没带名字:唯一未决块兜底
                task_name = next(iter(pending))
            state = pending.pop(task_name, None)
            if state is None:
                continue
            if task_name == serial_active:
                serial_active = None
            start = state["start"]
            end = t
            if end < start:  # 任务块跨午夜
                end += datetime.timedelta(days=1)
            records.append({
                "date": fname[:10],
                "name": task_name,
                "minutes": (end - start).total_seconds() / 60.0,
                "ok": bool(ok and state["daily"] and not state["forced"]),
            })
    return records


def _task_line_owner(line, pending, serial_active):
    """给日志证据归属任务；并行前缀优先，无前缀归当前串行任务。"""
    for name in pending:
        if line.startswith("[%s] " % name):
            return name
    if serial_active in pending:
        return serial_active
    if len(pending) == 1:
        return next(iter(pending))
    return None


def task_success_minutes(records):
    """任务记录 → 每个游戏每日首次尝试的成功耗时；同日补跑不计。"""
    out = {}
    seen_days = set()
    for r in records:
        key = (r["name"], r["date"])
        if key in seen_days:
            continue
        seen_days.add(key)
        if r.get("ok"):
            out.setdefault(r["name"], []).append(r["minutes"])
    return out


def suggest_task_budget_min(minutes):
    """真实成功耗时的平均值 × 1.5，向上取整；无样本返回 None。"""
    if not minutes:
        return None
    return max(1, math.ceil(statistics.mean(minutes) * TASK_BUDGET_FACTOR))


def resolve_task_budgets(log_dir, names=None):
    """从日志得出各游戏的单任务超时预算。

    返回 {游戏名: {"min": 预算分钟, "avg": 历史成功平均分钟(一位小数), "n": 样本数}}。
    names 给定时只返回列表内的游戏(插件名匹配);统计不出预算的游戏不含在内,
    这些任务维持旧的宽松兜底(DEFAULT_MAX_RUN_MIN/插件 max_run_min)。
    """
    wanted = set(names) if names is not None else None
    out = {}
    for task_name, minutes in task_success_minutes(collect_task_records(log_dir)).items():
        if wanted is not None and task_name not in wanted:
            continue
        budget = suggest_task_budget_min(minutes)
        if budget is None:
            continue
        out[task_name] = {
            "min": budget,
            "avg": round(statistics.mean(minutes), 1),
            "n": len(minutes),
        }
    return out


def format_minutes(m):
    """分钟数 → 展示文本（「75 分钟」/「1 小时 15 分钟」/「2 小时」）。"""
    m = int(round(m))
    if m >= 60 and m % 60:
        return "%d 小时 %d 分钟" % (m // 60, m % 60)
    if m >= 60:
        return "%d 小时" % (m // 60)
    return "%d 分钟" % m


def describe_estimate(stats):
    """统计结果 → 设置页提示文案。"""
    if not stats or not stats.get("n"):
        return ("暂无可统计的「全部完成」完整运行记录，默认上限 %s；"
                "跑出完整记录后可点「重置为平均值」。"
                % format_minutes(FALLBACK_TIMEOUT_MIN))
    return ("按现有日志：正常完整运行 %d 次，平均 %s（最快 %s，最慢 %s）。"
            % (stats["n"], format_minutes(stats["avg"]),
               format_minutes(stats["min"]), format_minutes(stats["max"])))
