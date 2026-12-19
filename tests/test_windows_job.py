# -*- coding: utf-8 -*-
"""Job startup handoff gates and failure paths, without launching the GUI."""
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import windows_job as jobs


class JobHandoffTests(unittest.TestCase):
    def setUp(self):
        self.logs = []
        self.env_patch = patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        os.environ.pop(jobs.HANDOFF_ENV, None)
        self.addCleanup(self.env_patch.stop)
        self.platform_patch = patch.object(jobs.os, "name", "nt")
        self.platform_patch.start()
        self.addCleanup(self.platform_patch.stop)
        self.info_patch = patch.object(jobs, "current_job_info",
                                      return_value=jobs.JobInfo(True, 0x2800))
        self.info = self.info_patch.start()
        self.addCleanup(self.info_patch.stop)
        self.in_job_patch = patch.object(jobs, "process_in_job", return_value=False)
        self.in_job = self.in_job_patch.start()
        self.addCleanup(self.in_job_patch.stop)
        self.popen_patch = patch.object(jobs.subprocess, "Popen")
        self.popen = self.popen_patch.start()
        self.addCleanup(self.popen_patch.stop)
        self.child = self.popen.return_value
        self.child._handle = 1234
        self.child.pid = 5678
        self.child.poll.return_value = None
        self.real_parent_wait = jobs._wait_parent_exit
        self.wait_patch = patch.object(jobs, "_wait_parent_exit", return_value=True)
        self.wait = self.wait_patch.start()
        self.addCleanup(self.wait_patch.stop)

    def run_handoff(self, **kwargs):
        kwargs.setdefault("frozen", True)
        return jobs.maybe_relaunch_outside_kill_job(log=self.logs.append, **kwargs)

    def test_source_smoke_and_non_windows_never_spawn(self):
        self.assertFalse(self.run_handoff(frozen=False))
        self.assertFalse(self.run_handoff(smoke=True))
        with patch.object(jobs.os, "name", "posix"):
            self.assertFalse(self.run_handoff())
        self.info.assert_not_called()
        self.popen.assert_not_called()

    def test_no_job_or_either_missing_flag_never_spawn(self):
        for info in (jobs.JobInfo(False), jobs.JobInfo(True, 0),
                     jobs.JobInfo(True, 0x2000), jobs.JobInfo(True, 0x800),
                     jobs.JobInfo(True, 0x3000)):
            with self.subTest(info=info):
                self.info.return_value = info
                self.assertFalse(self.run_handoff())
        self.popen.assert_not_called()

    def test_success_verifies_child_before_parent_exits(self):
        self.assertTrue(self.run_handoff(argv=["--example", "含空格 path"]))
        args, kwargs = self.popen.call_args
        self.assertEqual(args[0], [sys.executable, "--example", "含空格 path"])
        self.assertEqual(kwargs["creationflags"], jobs.CREATE_BREAKAWAY_FROM_JOB)
        self.assertTrue(kwargs["close_fds"])
        for key in ("stdin", "stdout", "stderr"):
            self.assertEqual(kwargs[key], jobs.subprocess.DEVNULL)
        self.assertEqual(kwargs["env"][jobs.HANDOFF_ENV], str(os.getpid()))
        self.assertEqual(kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertNotIn(jobs.HANDOFF_ENV, os.environ)
        self.in_job.assert_called_once_with(1234)
        self.child.terminate.assert_not_called()

    def test_query_failure_preserves_original_process(self):
        self.info.side_effect = OSError("query denied")
        self.assertFalse(self.run_handoff())
        self.popen.assert_not_called()
        self.assertIn("保留当前进程", self.logs[-1])

    def test_spawn_failure_preserves_original_process(self):
        self.popen.side_effect = OSError("breakaway denied")
        self.assertFalse(self.run_handoff())
        self.assertIn("保留当前进程", self.logs[-1])

    def test_nested_job_rejects_and_stops_only_created_child(self):
        self.in_job.return_value = True
        self.assertFalse(self.run_handoff())
        self.child.terminate.assert_called_once_with()
        self.child.wait.assert_called_once_with(timeout=2)
        self.assertIn("外层 Job", self.logs[-1])

    def test_verification_error_rejects_child_and_keeps_parent(self):
        self.in_job.side_effect = OSError("query child failed")
        self.assertFalse(self.run_handoff())
        self.child.terminate.assert_called_once_with()

    def test_child_already_exited_keeps_parent(self):
        self.child.poll.return_value = 12
        self.child.returncode = 12
        self.assertFalse(self.run_handoff())
        self.child.terminate.assert_not_called()
        self.assertIn("退出码 12", self.logs[-1])

    def test_child_consumes_marker_and_waits_before_gui(self):
        os.environ[jobs.HANDOFF_ENV] = "999999"
        self.assertFalse(self.run_handoff())
        self.in_job.assert_called_once_with()
        self.wait.assert_called_once_with(999999)
        self.popen.assert_not_called()
        self.assertNotIn(jobs.HANDOFF_ENV, os.environ)

    def test_nested_job_child_exits_without_recursion(self):
        os.environ[jobs.HANDOFF_ENV] = "999999"
        self.in_job.return_value = True
        self.assertTrue(self.run_handoff())
        self.wait.assert_not_called()
        self.popen.assert_not_called()

    def test_child_parent_wait_timeout_exits_without_duplicate_gui(self):
        os.environ[jobs.HANDOFF_ENV] = "999999"
        self.wait.return_value = False
        self.assertTrue(self.run_handoff())
        self.popen.assert_not_called()
        self.assertIn("超时", self.logs[-1])

    def test_child_bad_marker_or_wait_error_never_relaunches(self):
        for marker in ("invalid", "0", str(os.getpid())):
            with self.subTest(marker=marker):
                os.environ[jobs.HANDOFF_ENV] = marker
                self.assertTrue(self.run_handoff())
        os.environ[jobs.HANDOFF_ENV] = "999999"
        self.wait.side_effect = OSError("parent wait denied")
        self.assertTrue(self.run_handoff())
        self.popen.assert_not_called()

    def test_windows_parent_wait_has_bounded_timeout_and_closes_handle(self):
        kernel = MagicMock()
        kernel.OpenProcess.return_value = 123
        for wait_result, expected in ((0, True), (258, False)):
            with self.subTest(result=wait_result):
                kernel.reset_mock()
                kernel.WaitForSingleObject.return_value = wait_result
                with patch.object(jobs, "_kernel32", return_value=kernel):
                    self.assertEqual(self.real_parent_wait(987654), expected)
                kernel.OpenProcess.assert_called_once_with(0x00100000, False,
                                                           987654)
                kernel.WaitForSingleObject.assert_called_once_with(
                    123, jobs.HANDOFF_TIMEOUT_MS)
                kernel.CloseHandle.assert_called_once_with(123)

    @unittest.skipUnless(os.name == "nt", "Windows ctypes error handling")
    def test_parent_already_gone_is_allowed_but_access_denied_is_rejected(self):
        kernel = MagicMock()
        kernel.OpenProcess.return_value = None
        with patch.object(jobs, "_kernel32", return_value=kernel):
            with patch("ctypes.get_last_error", return_value=87):
                self.assertTrue(self.real_parent_wait(987654))
            with patch("ctypes.get_last_error", return_value=5):
                with self.assertRaises(OSError):
                    self.real_parent_wait(987654)
        kernel.CloseHandle.assert_not_called()

    def test_broken_diagnostic_sink_does_not_prevent_handoff(self):
        sink = MagicMock(side_effect=OSError("log not writable"))
        self.assertTrue(jobs.maybe_relaunch_outside_kill_job(frozen=True, log=sink))


if __name__ == "__main__":
    unittest.main()
