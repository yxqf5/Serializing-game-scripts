# -*- coding: utf-8 -*-
"""邮件通知核心：任务队列跑完后，把每日完成情况汇总发到用户邮箱。

免费原理：QQ/163 邮箱官方自带 SMTP 发信服务，用邮箱「授权码」登录（不是
登录密码），标准库 smtplib 直接发送，不依赖任何第三方付费服务。手机端装
QQ邮箱 APP、或在微信开启「QQ邮箱提醒」公众号，邮件即可实时推送到手机。

用户手动停止本轮任务时不发邮件——手动停止意味着人就在电脑前，运行情况
直接可见；自然结束（包括部分未完成）和超时强制结束时才发。

发送在 daemon 线程异步进行：绝不阻塞 UI，发送失败只写日志，不影响运行
流程。设置页「邮件通知」分区的写回键（存本机 settings.json）：

  notify_enabled    bool   总开关
  notify_scheduled  bool   定时任务结束通知，默认开
  notify_manual     bool   手动任务结束通知，默认关
  notify_provider   str    "qq" | "163" | "custom"
  notify_smtp_host  str    SMTP 服务器（provider=custom 时手填）
  notify_smtp_port  int    465（SSL）或 587（STARTTLS）
  notify_username   str    发件邮箱（登录名）
  notify_auth_code  str    授权码
  notify_receivers  list   收件邮箱列表，空 = 发给自己；
                          可在设置页动态增删。旧单收件人键
                          notify_receiver(str) 读取时自动迁移，
                          应用设置后从 settings.json 移除
"""
import smtplib
import socket
import threading
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr

# 预设邮箱服务商 →（SMTP 服务器, 端口）。端口 465 走 SSL，587 走 STARTTLS。
PROVIDERS = {
    "qq": ("smtp.qq.com", 465),
    "163": ("smtp.163.com", 465),
}

SMTP_TIMEOUT = 15  # 秒；挂机机器网络波动时尽快放弃，别拖住后台线程

# 与 runner_core 的任务状态常量保持一致（避免为纯文案引入反向依赖）
_STATUS_COMPLETED = "completed"
_STATUS_INCOMPLETE = "incomplete"
_INCOMPLETE_RESULTS = {_STATUS_INCOMPLETE, "failed", "skipped"}


def normalize_receivers(value):
    """收件人列表归一化：list 或逗号/分号/空白分隔字符串均可；去空、
    去重、保持顺序。设置页「添加」也用它拆一次粘贴的多个邮箱。"""
    if value is None:
        return []
    if isinstance(value, str):
        raw = value
    else:
        try:
            raw = ",".join(str(item) for item in value if item is not None)
        except TypeError:
            return []
    for sep in ("；", "，", ";", ",", "\n", "\r", " ", "\t"):
        raw = raw.replace(sep, ",")
    seen, out = set(), []
    for item in raw.split(","):
        item = item.strip()
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


DEFAULT_NOTIFY_SCHEDULED = True
DEFAULT_NOTIFY_MANUAL = False


def notify_config(settings):
    """从 settings 归一化读取通知配置（缺省键回退到服务商默认值）。"""
    provider = str(settings.get("notify_provider", "qq") or "qq")
    if provider not in PROVIDERS:
        provider = "custom"
    host = str(settings.get("notify_smtp_host", "") or "").strip()
    try:
        port = int(settings.get("notify_smtp_port", 0) or 0)
    except (TypeError, ValueError):
        port = 0
    if provider in PROVIDERS:
        d_host, d_port = PROVIDERS[provider]
        host = host or d_host
        port = port or d_port
    username = str(settings.get("notify_username", "") or "").strip()
    # 只填了 QQ 号/163 账号没带 @域名：自动补全成完整邮箱
    # （SMTP 登录名必须是完整地址，只填号码会被服务器拒绝）
    if username and "@" not in username:
        if provider == "qq":
            username += "@qq.com"
        elif provider == "163":
            username += "@163.com"
    # 收件人：新列表键优先；只有键不存在时才读旧单收件人键。特意清空
    # 的列表（发给自己）不会被残留的旧键复活。
    if "notify_receivers" in settings:
        receivers = normalize_receivers(settings.get("notify_receivers"))
    else:
        receivers = normalize_receivers(settings.get("notify_receiver"))
    return {
        "enabled": bool(settings.get("notify_enabled", False)),
        "provider": provider,
        "smtp_host": host,
        "smtp_port": port or 465,
        "username": username,
        "auth_code": str(settings.get("notify_auth_code", "") or "").strip(),
        "receivers": receivers,
    }


def build_summary_mail(run_tasks, run_result, started_at, ended_at=None):
    """把一轮运行结果生成（邮件主题, 正文）的纯函数（便于测试）。

    run_tasks：[(游戏名, task_status)]，status 为 completed/incomplete/
    unknown（与 runner_core.TASK_* 一致）；run_result："completed" /
    "partial" / "stopped" / "timeout"。文案风格与 runner_core._log_daily_summary
    保持一致。
    """
    ended_at = ended_at or _now()
    # 行可能是 (name, status) 或 (name, status, reward_text)
    done = sum(1 for row in run_tasks if row[1] == _STATUS_COMPLETED)
    incomplete = sum(1 for row in run_tasks if row[1] in _INCOMPLETE_RESULTS)
    unknown = len(run_tasks) - done - incomplete
    total = len(run_tasks)
    stopped = run_result == "stopped"
    timed_out = run_result == "timeout"

    # 主题：一眼看到结论
    head = "完成 %d/%d" % (done, total)
    if stopped:
        head += "（已停止）"
    elif timed_out:
        head += "（超时强制结束）"
    elif run_result == "cleanup_failed":
        head += "（进程清理异常）"
    elif run_result == "failed":
        head += "（运行失败）"
    elif run_result == "partial" or done < total:
        head += "（有任务未完成或未确认）"
    elif total and run_result == "completed":
        head = "✅ 全部完成 %d/%d" % (done, total)
    subject = "「一键长草助手」今日任务：%s" % head

    # 正文：逐游戏状态 + 结论 + 运行时段
    lines = ["", "  每日奖励完成情况汇总", ""]
    for row in run_tasks:
        name, st = row[0], row[1]
        reward = row[2] if len(row) > 2 else None
        suffix = "（📦 %s）" % reward if reward else ""
        if st == _STATUS_COMPLETED:
            lines.append("  ✅ 已完成 · %s%s" % (name, suffix))
        elif st in _INCOMPLETE_RESULTS:
            lines.append("  ❌ 未完成 · %s%s" % (name, suffix))
        else:
            lines.append("  ⚠ 未能确认 · %s%s" % (name, suffix))
    lines.append("  ──────────────────────────")
    parts = ["完成 %d 个" % done]
    if incomplete:
        parts.append("未完成 %d 个" % incomplete)
    if unknown:
        parts.append("未能确认 %d 个" % unknown)
    lines.append("  结论：%s" % "，".join(parts))
    lines.append("")
    if started_at is not None:
        lines.append("运行时间：%s → %s" % (
            started_at.strftime("%m-%d %H:%M"), ended_at.strftime("%H:%M")))
    if stopped:
        run_status = "用户手动停止"
    elif timed_out:
        run_status = "总时长超限，强制结束"
    elif run_result == "cleanup_failed":
        run_status = "仍有进程未确认关闭，请查看本轮日志"
    elif run_result == "failed":
        run_status = "运行失败"
    elif run_result == "completed" and total and done == total:
        run_status = "全部完成"
    elif incomplete and unknown:
        run_status = "有任务未完成或未确认"
    elif incomplete:
        run_status = "有任务未完成"
    elif unknown:
        run_status = "有任务未能确认"
    else:
        run_status = "完成情况未确认"
    lines.append("本轮状态：%s" % run_status)
    lines.append("")
    lines.append("（本邮件由 一键长草助手 自动发送）")
    body = "\n".join(lines)
    return subject, body


def send_email(cfg, subject, body, smtp_factory=None):
    """同步发送一封邮件（群发全部收件人），返回（ok, 结果说明）。
    网络/SMTP 错误都转成中文。

    smtp_factory 仅供测试注入：（host, port, timeout=...）→ server 对象；
    生产路径不传，按端口自动选 SMTP_SSL（465）或 SMTP+STARTTLS（587）。
    """
    if not cfg.get("smtp_host") or not cfg.get("username") \
            or not cfg.get("auth_code"):
        return False, "通知配置不完整：需要登录邮箱和授权码"
    # 收件人列表；兼容旧式 cfg 只带单个 receiver 的写法。
    # 列表为空 = 发给登录邮箱自己。
    receivers = [r for r in (cfg.get("receivers") or []) if r]
    if not receivers:
        legacy = str(cfg.get("receiver") or "").strip()
        receivers = [legacy] if legacy else [cfg["username"]]
    port = int(cfg.get("smtp_port") or 465)
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr((str(Header("一键长草助手", "utf-8")),
                              cfg["username"]))
    msg["To"] = ", ".join(receivers)
    if smtp_factory is None:
        smtp_factory = smtplib.SMTP if port == 587 else smtplib.SMTP_SSL
    try:
        server = smtp_factory(cfg["smtp_host"], port, timeout=SMTP_TIMEOUT)
        try:
            if port == 587:
                server.starttls()
            server.login(cfg["username"], cfg["auth_code"])
            server.sendmail(cfg["username"], receivers, msg.as_string())
        finally:
            try:
                server.quit()
            except Exception:
                pass
        return True, "邮件已发送至 %s" % ", ".join(receivers)
    except smtplib.SMTPAuthenticationError as e:
        code = getattr(e, "smtp_code", "")
        return False, ("登录被拒绝（%s）：授权码可能不正确，或邮箱未开启 "
                       "SMTP 服务" % code)
    except smtplib.SMTPException as e:
        # 注意 SMTPException 是 OSError 子类，必须先于 OSError 分支
        return False, "发送失败：%s" % e
    except (socket.timeout, TimeoutError):
        return False, "连接超时：请检查网络和 SMTP 端口（%d）" % port
    except OSError as e:
        return False, "网络错误：%s" % e


def notify_run_finished(settings, run_tasks, run_result, started_at, log=None, *,
                        scheduled=False):
    """运行结束时对外发送汇总邮件（异步，不阻塞；失败只写日志）。

    由 RunController._finish_run 调用；开关关闭、本轮没有跑任何任务、
    或用户手动停止（人就在电脑前，无需邮件）时直接跳过。返回是否真的
    安排了发送。
    """
    cfg = notify_config(settings)
    if not cfg["enabled"] or not run_tasks:
        return False
    if run_result == "stopped":
        if log:
            log("本轮为用户手动停止，跳过邮件通知", level="info")
        return False
    source_enabled = (settings.get("notify_scheduled", DEFAULT_NOTIFY_SCHEDULED)
                      if scheduled else settings.get("notify_manual", DEFAULT_NOTIFY_MANUAL))
    if not source_enabled:
        return False
    subject, body = build_summary_mail(run_tasks, run_result, started_at)

    def worker():
        ok, msg = send_email(cfg, subject, body)
        if log:
            log(("📧 邮件通知：%s" if ok else "[警告] 邮件通知发送失败：%s") % msg,
                level="ok" if ok else "warn")

    # 非守护线程:任务刚结束用户就退出助手时,解释器会等邮件发完再退出
    # (socket 超时 SMTP_TIMEOUT 封顶,不会挂死);daemon 会被直接杀掉,
    # 「跑完收到通知就关机」的场景邮件就静默丢了。
    threading.Thread(target=worker, daemon=False,
                     name="notify-email").start()
    return True


def send_test_email(cfg, log=None):
    """设置页「发送测试邮件」：异步发一封验证邮件，结果经 log 回调写出。"""
    subject = "「一键长草助手」测试邮件"
    body = ("收到这封邮件，说明邮件通知配置成功。\n\n"
            "启用了邮件通知的任务结束后，这里会收到「每日奖励完成情况汇总」。")

    def worker():
        ok, msg = send_email(cfg, subject, body)
        if log:
            log(("📧 %s" if ok else "[警告] 测试邮件发送失败：%s") % msg,
                level="ok" if ok else "warn")

    # 同 notify_run_finished:非守护,退出助手时等待发送完成(超时封顶)
    threading.Thread(target=worker, daemon=False,
                     name="notify-test").start()


def _now():
    import datetime
    return datetime.datetime.now()
