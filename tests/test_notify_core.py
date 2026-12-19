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
        self.assertEqual(cfg["receivers"], [])

    def test_provider_163(self):
        cfg = nc.notify_config({"notify_provider": "163",
                                "notify_username": "a@163.com"})
        self.assertEqual(cfg["smtp_host"], "smtp.163.com")
        self.assertEqual(cfg["smtp_port"], 465)
        # 收件留空 = 发给自己（这个回退发生在 send_email，不在配置层）
        self.assertEqual(cfg["receivers"], [])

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

    def test_legacy_receiver_key_migrates(self):
        # 旧单收件人键：读取时自动变成单元素列表（老用户无感）
        cfg = nc.notify_config({"notify_username": "a@qq.com",
                                "notify_receiver": "b@qq.com"})
        self.assertEqual(cfg["receivers"], ["b@qq.com"])

    def test_receivers_list_key(self):
        cfg = nc.notify_config({"notify_username": "a@qq.com",
                                "notify_receivers":
                                    ["b@qq.com", " c@163.com ", "b@qq.com", ""]})
        # 去空格、去空项、去重、保序
        self.assertEqual(cfg["receivers"], ["b@qq.com", "c@163.com"])

    def test_receivers_string_value_compat(self):
        # 手改 settings.json 把列表写成了逗号分隔字符串，也能读
        cfg = nc.notify_config({"notify_username": "a@qq.com",
                                "notify_receivers": "b@qq.com；c@163.com"})
        self.assertEqual(cfg["receivers"], ["b@qq.com", "c@163.com"])

    def test_empty_list_beats_legacy_key(self):
        # 特意清空列表（发给自己）后，残留的旧键不得让收件人复活
        cfg = nc.notify_config({"notify_username": "a@qq.com",
                                "notify_receivers": [],
                                "notify_receiver": "b@qq.com"})
        self.assertEqual(cfg["receivers"], [])

    def test_bare_account_autocompletes_domain(self):
        # 只填 QQ 号/163 账号:自动补全成完整邮箱(SMTP 登录名必须是完整地址)
        cfg = nc.notify_config({"notify_provider": "qq",
                                "notify_username": "12345"})
        self.assertEqual(cfg["username"], "12345@qq.com")
        cfg = nc.notify_config({"notify_provider": "163",
                                "notify_username": "12345"})
        self.assertEqual(cfg["username"], "12345@163.com")
        # 自定义服务商无法猜域名,保持原样
        cfg = nc.notify_config({"notify_provider": "custom",
                                "notify_username": "12345"})
        self.assertEqual(cfg["username"], "12345")


class TestNormalizeReceivers(unittest.TestCase):
    def test_none_and_weird_types(self):
        self.assertEqual(nc.normalize_receivers(None), [])
        self.assertEqual(nc.normalize_receivers(12345), [])
        self.assertEqual(nc.normalize_receivers(["a@qq.com", None, 3]),
                         ["a@qq.com", "3"])

    def test_separators_and_dedupe(self):
        # 逗号/分号/中文分号/空白都能拆；去重保序
        self.assertEqual(
            nc.normalize_receivers("a@qq.com, b@163.com；c@qq.com;a@qq.com"),
            ["a@qq.com", "b@163.com", "c@qq.com"])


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
            "partial", None)
        self.assertIn("完成 1/3", subject)
        self.assertIn("有任务未完成或未确认", subject)
        self.assertNotIn("全部完成", subject)
        self.assertIn("❌ 未完成 · 原神", body)
        self.assertIn("⚠ 未能确认 · 崩坏:星穹铁道", body)
        self.assertIn("未完成 1 个，未能确认 1 个", body)
        self.assertIn("本轮状态：有任务未完成或未确认", body)

    def test_stale_completed_result_cannot_hide_incomplete_task(self):
        subject, body = nc.build_summary_mail(
            [("终末地", "incomplete")], "completed", None)
        self.assertNotIn("全部完成", subject + body)
        self.assertIn("本轮状态：有任务未完成", body)

    def test_failed_and_skipped_tasks_are_counted_as_incomplete(self):
        subject, body = nc.build_summary_mail(
            [("坏配置", "skipped"), ("崩铁", "failed")], "partial", None)
        self.assertIn("完成 0/2", subject)
        self.assertIn("未完成 2 个", body)
        self.assertIn("❌ 未完成 · 坏配置", body)
        self.assertIn("❌ 未完成 · 崩铁", body)
        self.assertNotIn("未能确认", body)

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
               "receivers": ["b@qq.com"]}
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

    def test_multi_receivers_group_send(self):
        """多收件人：To 头与信封收件人都带上全部地址，一封群发。"""
        recorder = []
        ok, msg = nc.send_email(
            self._cfg(receivers=["b@qq.com", "c@163.com", "d@qq.com"]),
            "主题", "正文", smtp_factory=_fake_smtp_class(recorder))
        self.assertTrue(ok, msg)
        server = recorder[0]
        self.assertEqual(server.mail_to, ["b@qq.com", "c@163.com", "d@qq.com"])
        self.assertIn("b@qq.com", server.msg)
        self.assertIn("c@163.com", server.msg)
        self.assertIn("邮件已发送至 b@qq.com, c@163.com, d@qq.com", msg)

    def test_empty_receivers_falls_back_to_username(self):
        """列表为空 = 发给登录邮箱自己。"""
        recorder = []
        ok, msg = nc.send_email(
            self._cfg(receivers=[]), "主题", "正文",
            smtp_factory=_fake_smtp_class(recorder))
        self.assertTrue(ok, msg)
        self.assertEqual(recorder[0].mail_to, ["a@qq.com"])

    def test_legacy_single_receiver_dict_still_sends(self):
        """旧式 cfg（只带单个 receiver 字符串）保持可发，兼容外部调用。"""
        recorder = []
        cfg = self._cfg()
        del cfg["receivers"]
        cfg["receiver"] = "old@qq.com"
        ok, _ = nc.send_email(cfg, "主题", "正文",
                              smtp_factory=_fake_smtp_class(recorder))
        self.assertTrue(ok)
        self.assertEqual(recorder[0].mail_to, ["old@qq.com"])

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
                log=lambda m, level=None: logs.append((m, level)), scheduled=True)
            self.assertTrue(scheduled)
            self.assertTrue(done.wait(2), "发送线程未在 2 秒内完成")
            self.assertIn("1/1", sent[0][0])
            self.assertTrue(any("📧" in m for m, _ in logs))
        finally:
            nc.send_email = orig

    def test_run_types_can_be_switched_independently(self):
        from unittest.mock import patch

        tasks = [("原神", "incomplete")]
        for source, config, expected in (
                (True, {}, True), (False, {}, False),
                (True, {"notify_scheduled": False, "notify_manual": True}, False),
                (False, {"notify_scheduled": False, "notify_manual": True}, True),
                (True, {"notify_scheduled": True, "notify_enabled": False}, False),
                (False, {"notify_manual": True, "notify_enabled": False}, False),
        ):
            with (self.subTest(scheduled=source, config=config),
                  patch.object(nc.threading, "Thread") as thread):
                settings = {"notify_enabled": True, **config}
                self.assertEqual(nc.notify_run_finished(
                    settings, tasks, "partial", None, scheduled=source), expected)
                self.assertEqual(thread.return_value.start.call_count, int(expected))

    def test_empty_tasks_skips(self):
        self.assertFalse(nc.notify_run_finished(
            {"notify_enabled": True}, [], "completed", None))

    def test_manual_stop_skips(self):
        """用户手动停止：不发邮件（人就在电脑前），写一行跳过日志。"""
        sent = []
        logs = []

        def fake_send(cfg, subject, body, smtp_factory=None):
            sent.append(subject)
            return True, "ok"

        orig = nc.send_email
        nc.send_email = fake_send
        try:
            scheduled = nc.notify_run_finished(
                {"notify_enabled": True, "notify_username": "a@qq.com",
                 "notify_auth_code": "x"},
                [("原神", "incomplete")], "stopped", None,
                log=lambda m, level=None: logs.append((m, level)))
            self.assertFalse(scheduled)
            self.assertEqual(sent, [])
            self.assertTrue(any("手动停止" in m and "跳过" in m
                                for m, _ in logs))
        finally:
            nc.send_email = orig

    def test_manual_stop_without_log_callback(self):
        """手动停止且无日志回调（log=None）也要安静跳过，不抛异常。"""
        self.assertFalse(nc.notify_run_finished(
            {"notify_enabled": True, "notify_username": "a@qq.com",
             "notify_auth_code": "x"},
            [("原神", "completed")], "stopped", None, log=None))

    def test_timeout_still_sends(self):
        """超时强制结束通常发生在人不在场：必须照发通知。"""
        sent = []
        done = threading.Event()

        def fake_send(cfg, subject, body, smtp_factory=None):
            sent.append(subject)
            done.set()
            return True, "ok"

        orig = nc.send_email
        nc.send_email = fake_send
        try:
            scheduled = nc.notify_run_finished(
                {"notify_enabled": True, "notify_username": "a@qq.com",
                 "notify_auth_code": "x"},
                [("原神", "completed")], "timeout", None, scheduled=True)
            self.assertTrue(scheduled)
            self.assertTrue(done.wait(2), "发送线程未在 2 秒内完成")
            self.assertTrue(sent)
        finally:
            nc.send_email = orig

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
                                   "completed", None, scheduled=True)
            nc.send_test_email(nc.notify_config(settings), log=None)
        finally:
            nc.threading.Thread = orig_thread
        self.assertEqual(len(created), 2)
        for kw in created:
            self.assertFalse(kw.get("daemon", False),
                             "邮件发送线程不应是 daemon")


if __name__ == "__main__":
    unittest.main()
