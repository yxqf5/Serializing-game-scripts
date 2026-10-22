# -*- coding: utf-8 -*-
"""邮件通知核心:配置归一化、汇总文案生成、SMTP 打桩发送(不真发网络)。"""
import base64
import datetime
import os
import smtplib
import sys
import threading
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import notify_core as nc


def _fake_smtp_class(recorder, auth_error=False, send_error=False):
    """构造一个可注入的假 SMTP 类:记录调用,可按需抛认证/发送异常。"""

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            self.host, self.port, self.timeout = host, port, timeout
            self.started_tls = False
            self.logged = None
            self.mail_from = None
            self.mail_to = None
            self.msg = None
            self.quit_called = False
            recorder.append(self)

        def starttls(self):
            self.started_tls = True

        def login(self, user, code):
            if auth_error:
                raise smtplib.SMTPAuthenticationError(535, b"auth fail")
            self.logged = (user, code)

        def sendmail(self, mail_from, mail_to, msg):
            if send_error:
                raise smtplib.SMTPException("relay denied")
            self.mail_from, self.mail_to, self.msg = mail_from, mail_to, msg

        def quit(self):
            self.quit_called = True

    return FakeSMTP


class TestNotifyConfig(unittest.TestCase):
    def test_defaults(self):
        cfg = nc.notify_config({})
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["provider"], "qq")
        self.assertEqual(cfg["smtp_host"], "smtp.qq.com")
        self.assertEqual(cfg["smtp_port"], 465)
        self.assertEqual(cfg["username"], "")
        self.assertEqual(cfg["auth_code"], "")
        self.assertEqual(cfg["receiver"], "")

    def test_provider_163(self):
        cfg = nc.notify_config({"notify_provider": "163",
                                "notify_username": "a@163.com"})
        self.assertEqual(cfg["smtp_host"], "smtp.163.com")
        self.assertEqual(cfg["smtp_port"], 465)
        # 收件留空 = 发给自己
        self.assertEqual(cfg["receiver"], "a@163.com")

    def test_unknown_provider_falls_back_to_custom(self):
        cfg = nc.notify_config({"notify_provider": "gmail",
                                "notify_smtp_host": "smtp.gmail.com",
                                "notify_smtp_port": 587})
        self.assertEqual(cfg["provider"], "custom")
        self.assertEqual(cfg["smtp_host"], "smtp.gmail.com")
        self.assertEqual(cfg["smtp_port"], 587)

    def test_bad_port_falls_back(self):
        cfg = nc.notify_config({"notify_smtp_port": "abc"})
        self.assertEqual(cfg["smtp_port"], 465)

    def test_receiver_overrides(self):
        cfg = nc.notify_config({"notify_username": "a@qq.com",
                                "notify_receiver": "b@qq.com"})
        self.assertEqual(cfg["receiver"], "b@qq.com")

    def test_bare_account_autocompletes_domain(self):
        # 只填 QQ 号/163 账号:自动补全成完整邮箱(SMTP 登录名必须是完整地址)
        cfg = nc.notify_config({"notify_provider": "qq",
                                "notify_username": "12345"})
        self.assertEqual(cfg["username"], "12345@qq.com")
        self.assertEqual(cfg["receiver"], "12345@qq.com")
        cfg = nc.notify_config({"notify_provider": "163",
                                "notify_username": "12345"})
        self.assertEqual(cfg["username"], "12345@163.com")
        # 自定义服务商无法猜域名,保持原样
        cfg = nc.notify_config({"notify_provider": "custom",
                                "notify_username": "12345"})
        self.assertEqual(cfg["username"], "12345")


class TestBuildSummaryMail(unittest.TestCase):
    def test_all_completed(self):
        started = datetime.datetime(2026, 9, 15, 5, 0)
        subject, body = nc.build_summary_mail(
            [("绝区零", "completed"), ("崩坏:星穹铁道", "completed")],
            "completed", started)
        self.assertIn("全部完成 2/2", subject)
        self.assertIn("✅ 已完成 · 绝区零", body)
        self.assertNotIn("❌", body)
        self.assertIn("结论：完成 2 个", body)
        self.assertIn("运行时间：09-15 05:00", body)

    def test_partial_with_unknown(self):
        subject, body = nc.build_summary_mail(
            [("绝区零", "completed"), ("原神", "incomplete"),
             ("崩坏:星穹铁道", "unknown")],
            "completed", None)
        self.assertIn("完成 1/3", subject)
        self.assertIn("❌ 未完成 · 原神", body)
        self.assertIn("⚠ 未能确认 · 崩坏:星穹铁道", body)
        self.assertIn("未完成 1 个，未能确认 1 个", body)

    def test_stopped_run(self):
        subject, body = nc.build_summary_mail(
            [("原神", "incomplete")], "stopped", None)
        self.assertIn("已停止", subject)
        self.assertIn("用户手动停止", body)


class _Recorder:
    pass


class TestSendEmail(unittest.TestCase):
    def _cfg(self, **over):
        cfg = {"smtp_host": "smtp.qq.com", "smtp_port": 465,
               "username": "a@qq.com", "auth_code": "code123",
               "receiver": "b@qq.com"}
        cfg.update(over)
        return cfg

    def test_ok(self):
        recorder = []
        ok, msg = nc.send_email(
            self._cfg(), "主题", "正文内容",
            smtp_factory=_fake_smtp_class(recorder))
        self.assertTrue(ok, msg)
        server = recorder[0]
        self.assertEqual(server.host, "smtp.qq.com")
        self.assertEqual(server.port, 465)
        self.assertFalse(server.started_tls)   # 465 = SSL,不再 starttls
        self.assertEqual(server.logged, ("a@qq.com", "code123"))
        self.assertEqual(server.mail_from, "a@qq.com")
        self.assertEqual(server.mail_to, ["b@qq.com"])
        # MIMEText utf-8 正文走 base64:解码后核对内容
        payload = server.msg.split("\n\n", 1)[1]
        self.assertIn("正文内容", base64.b64decode(payload).decode("utf-8"))
        self.assertTrue(server.quit_called)

    def test_port_587_uses_starttls(self):
        recorder = []
        ok, _ = nc.send_email(
            self._cfg(smtp_port=587), "主题", "正文",
            smtp_factory=_fake_smtp_class(recorder))
        self.assertTrue(ok)
        self.assertTrue(recorder[0].started_tls)

    def test_incomplete_config_never_connects(self):
        recorder = []
        ok, msg = nc.send_email(
            self._cfg(auth_code=""), "主题", "正文",
            smtp_factory=_fake_smtp_class(recorder))
        self.assertFalse(ok)
        self.assertIn("配置不完整", msg)
        self.assertEqual(recorder, [])

    def test_auth_error_translated(self):
        ok, msg = nc.send_email(
            self._cfg(), "主题", "正文",
            smtp_factory=_fake_smtp_class([], auth_error=True))
        self.assertFalse(ok)
        self.assertIn("授权码", msg)

    def test_smtp_error_translated(self):
        ok, msg = nc.send_email(
            self._cfg(), "主题", "正文",
            smtp_factory=_fake_smtp_class([], send_error=True))
        self.assertFalse(ok)
        self.assertIn("发送失败", msg)


class TestNotifyRunFinished(unittest.TestCase):
    def test_disabled_skips(self):
        sent = []

        def fake_send(cfg, subject, body, smtp_factory=None):
            sent.append(subject)
            return True, "ok"

        orig = nc.send_email
        nc.send_email = fake_send
        try:
            scheduled = nc.notify_run_finished(
                {"notify_enabled": False}, [("原神", "completed")],
                "completed", None)
            self.assertFalse(scheduled)
            self.assertEqual(sent, [])
        finally:
            nc.send_email = orig

    def test_enabled_sends_async(self):
        sent = []
        done = threading.Event()

        def fake_send(cfg, subject, body, smtp_factory=None):
            sent.append((subject, body))
            done.set()
            return True, "已发送"

        orig = nc.send_email
        nc.send_email = fake_send
        logs = []
        try:
            scheduled = nc.notify_run_finished(
                {"notify_enabled": True, "notify_username": "a@qq.com",
                 "notify_auth_code": "x"},
                [("原神", "completed")], "completed", None,
                log=lambda m, level=None: logs.append((m, level)))
            self.assertTrue(scheduled)
            self.assertTrue(done.wait(2), "发送线程未在 2 秒内完成")
            self.assertIn("1/1", sent[0][0])
            self.assertTrue(any("📧" in m for m, _ in logs))
        finally:
            nc.send_email = orig

    def test_empty_tasks_skips(self):
        self.assertFalse(nc.notify_run_finished(
            {"notify_enabled": True}, [], "completed", None))

    def test_send_threads_are_not_daemon(self):
        """发送线程必须非守护:用户在邮件发出前退出助手时,解释器等它发完
        (socket 超时封顶)而不是直接杀掉——否则收工即关机的邮件会静默丢失。"""
        created = []
        orig_thread = nc.threading.Thread

        def spy(*args, **kw):
            created.append(kw)
            return orig_thread(*args, **kw)

        nc.threading.Thread = spy
        try:
            settings = {"notify_enabled": True, "notify_username": "a@qq.com",
                        "notify_auth_code": "x"}
            nc.notify_run_finished(settings, [("原神", "completed")],
                                   "completed", None, log=None)
            nc.send_test_email(nc.notify_config(settings), log=None)
        finally:
            nc.threading.Thread = orig_thread
        self.assertEqual(len(created), 2)
        for kw in created:
            self.assertFalse(kw.get("daemon", False),
                             "邮件发送线程不应是 daemon")


if __name__ == "__main__":
    unittest.main()
