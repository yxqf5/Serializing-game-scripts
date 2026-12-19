# -*- coding: utf-8 -*-
"""
运行日志自动保存（与界面解耦的纯逻辑模块）。

- 每天一个 md 文件（logs\\YYYY-MM-DD.md）
- 一天内多次运行，每条记录用「## 运行记录」标题 + 「---」分割线隔开
- 按保留策略清理：最近一周（7 天）/ 最近一个月（30 天）/ 不清理
- 清理只删除本程序生成的日期命名文件，不碰用户手动放进去的文件

用法：
    record = log_saver.build_run_markdown(record_no, start_dt, end_dt,
                                          result, tasks, lines)
    path, record_no = log_saver.append_run_record(log_dir, record)
    removed = log_saver.cleanup_old_logs(log_dir, retention_days("month"))
"""

import os
import re
import datetime

# 保留策略 → 天数（None 表示不清理）
RETENTION_OPTIONS = {"week": 7, "month": 30, "forever": None}

# 运行结果 → 显示文案 / 任务标记
_RESULT_LABELS = {
    "completed": "全部完成",
    "partial": "部分未完成",
    "stopped": "用户停止",
    "failed": "启动失败",
    "skipped": "已跳过",
    "timeout": "超时结束",
    "cleanup_failed": "进程清理异常",
}
_TASK_MARKS = {"completed": "✅", "incomplete": "❌", "unknown": "⚠️",
               "skipped": "⏭", "failed": "❌", "stopped": "⏹"}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.md$")


def retention_days(value):
    """'week'/'month'/'forever'（或中文）→ 天数或 None（不清理）。"""
    key = (value or "month").strip().lower()
    aliases = {"week": "week", "一个月": "month", "最近一周": "week", "最近一个月": "month",
               "不清理": "forever"}
    key = aliases.get(key, key)
    return RETENTION_OPTIONS.get(key, 30)


def today_filename(now=None):
    """今天的日志文件名：YYYY-MM-DD.md。"""
    now = now or datetime.datetime.now()
    return "%s.md" % now.strftime("%Y-%m-%d")


def count_records(md_text):
    """统计 md 文本里的运行记录条数（按「## 运行记录」标题计数）。"""
    return md_text.count("## 运行记录")


def today_record_count(log_dir, now=None):
    """今天 md 文件里已有的运行记录条数（文件不存在返回 0）。"""
    path = os.path.join(log_dir, today_filename(now))
    try:
        with open(path, "r", encoding="utf-8") as f:
            return count_records(f.read())
    except OSError:
        return 0


def build_run_markdown(record_no, start_dt, end_dt, result, tasks, lines):
    """
    构造一次运行记录的 markdown 文本。

    参数：
      record_no 今天第几次运行（从 1 开始）
      start_dt / end_dt  datetime，只取时间部分展示
      result     运行结果：completed / partial / stopped / failed / skipped
      tasks      [(游戏名, 结果), ...]，按执行顺序
      lines      完整日志行列表（保持界面显示顺序）
    """
    # 旧调用方可能仍把“队列流程结束”当作 completed；标题不能与下面
    # 的任务明细矛盾。未知结果也不能算“全部完成”。
    if result == "completed" and any(row[1] != "completed" for row in tasks):
        result = "partial"
    result_label = _RESULT_LABELS.get(result, result)
    if result == "partial" and tasks and all(
            row[1] in ("completed", "unknown") for row in tasks):
        result_label = "完成情况未确认"
    out = []
    out.append("## 运行记录 · 第 %d 次 · %s → %s · %s" % (
        record_no,
        start_dt.strftime("%H:%M:%S"),
        end_dt.strftime("%H:%M:%S"),
        result_label,
    ))
    out.append("")
    out.append("### 摘要")
    out.append("")
    total = len(tasks)
    if total:
        done = sum(1 for t in tasks if t[1] == "completed")
        incomplete = sum(1 for t in tasks if t[1] in
                         ("incomplete", "skipped", "failed"))
        unknown = total - done - incomplete
        counts = ["共 %d 个游戏" % total, "完成 %d 个" % done]
        if incomplete:
            counts.append("%d 个未完成" % incomplete)
        if unknown:
            counts.append("%d 个未能确认" % unknown)
        out.append("- " + "，".join(counts))
        for row in tasks:
            name, r = row[0], row[1]
            # 3 元组行带 📦 领取资源短文本（reward_patterns 提取），2 元组兼容旧调用
            reward = row[2] if len(row) > 2 else None
            line = "- %s %s" % (_TASK_MARKS.get(r, "·"), name)
            if reward:
                line += "　📦 %s" % reward
            out.append(line)
    else:
        out.append("- 未启动任何游戏")
    out.append("")
    out.append("### 日志")
    out.append("")
    out.append("```text")
    out.extend(str(line) for line in lines)
    out.append("```")
    out.append("")
    return "\n".join(out)


def append_run_record(log_dir, record_text, now=None):
    """
    把一条运行记录追加到今天的 md 文件（不存在则创建并写文件头）。

    返回 (文件绝对路径, 今天第几次运行)。
    """
    os.makedirs(log_dir, exist_ok=True)
    now = now or datetime.datetime.now()
    path = os.path.join(log_dir, today_filename(now))
    record_no = 1
    try:
        with open(path, "r", encoding="utf-8") as f:
            existing = f.read()
        record_no = count_records(existing) + 1
    except OSError:
        existing = ""
    if existing:
        head = "\n---\n\n"
    else:
        head = "# 运行日志 · %s\n\n" % now.strftime("%Y-%m-%d")
    with open(path, "a", encoding="utf-8") as f:
        f.write(head + record_text + "\n")
    return os.path.abspath(path), record_no


def list_log_days(log_dir):
    """返回 logs 目录下的日志文件名列表（YYYY-MM-DD.md），按日期倒序。"""
    try:
        names = os.listdir(log_dir)
    except OSError:
        return []
    days = [n for n in names if _DATE_RE.match(n)]
    days.sort(reverse=True)
    return days


def split_run_records(md_text):
    """把一天的 md 文本拆成运行记录 [(标题, 记录全文), ...]。

    记录以「## 运行记录」行开始，到「---」分隔线或下一个记录标题/文件末尾
    为止。返回 [(去掉「## 」前缀的标题行, 含标题行的完整记录文本), ...]；
    文件头（「# 运行日志 · 日期」等）不属于任何记录，不返回。
    """
    records = []
    cur_title = None
    cur_lines = []
    for line in md_text.splitlines():
        if line.startswith("## 运行记录"):
            if cur_title is not None:
                records.append((cur_title, "\n".join(cur_lines).strip("\n")))
            cur_title = line[3:].strip()
            cur_lines = [line]
        elif cur_title is not None:
            if line.strip() == "---":
                records.append((cur_title, "\n".join(cur_lines).strip("\n")))
                cur_title = None
                cur_lines = []
            else:
                cur_lines.append(line)
    if cur_title is not None:
        records.append((cur_title, "\n".join(cur_lines).strip("\n")))
    return records


def cleanup_old_logs(log_dir, retention, now=None):
    """
    删除超过保留天数的日志文件；retention 为 None 时不清理。

    只处理 YYYY-MM-DD.md 命名的文件（按文件名日期判断，不看修改时间），
    其它文件一律不碰。返回删除的文件数。
    """
    if retention is None or not os.path.isdir(log_dir):
        return 0
    days = max(1, int(retention))
    now = now or datetime.datetime.now()
    deadline = now - datetime.timedelta(days=days)
    removed = 0
    try:
        names = os.listdir(log_dir)
    except OSError:
        return 0
    for name in names:
        if not _DATE_RE.match(name):
            continue
        try:
            fdate = datetime.datetime.strptime(name[:10], "%Y-%m-%d")
        except ValueError:
            continue
        if fdate < deadline:
            try:
                os.remove(os.path.join(log_dir, name))
                removed += 1
            except OSError:
                pass
    return removed
