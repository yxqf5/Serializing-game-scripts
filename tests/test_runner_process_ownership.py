# -*- coding: utf-8 -*-
"""进程清理只能针对本轮启动的 PID，不能误杀系统中的同名实例。"""
import os
import subprocess
import sys
import threading
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import runner_core as rc


class FakeProcess:
    def __init__(self, pid):
        self.pid = pid
        self.running = True
        self.terminated = False

    def poll(self):
        return None if self.running else 0

    def terminate(self):
        self.terminated = True
        self.running = False


class TestOwnedProcessCleanup(unittest.TestCase):
    def test_queue_cleans_verified_residue_before_reporting_finished(self):
        launcher_path = r"E:\open\Hypergryph Launcher\1.6.0\Games.exe"
        tree = {101: ("games.exe", 1)}
        births = {101: 10, 200: 20, 201: 21, 202: 22, 203: 23, 204: 24,
                  300: 30, 301: 31}
        paths = {101: launcher_path, 201: launcher_path, 204: launcher_path,
                 203: r"C:\Unrelated\Games.exe", 301: launcher_path}
        closed = []
        closed_at_finish = []
        helper = FakeProcess(200)

        def run_task(_idx, _total, plugin, _name, _event):
            if plugin["name"] == "MaaEnd":
                tree[200] = ("maaend.exe", 1)
                rc._process_scope.owner.add_root(helper)
                # Both launch intermediaries have already exited.
                tree.update({201: ("games.exe", 999), 202: ("web.exe", 201),
                             203: ("games.exe", 1), 204: ("games.exe", 998)})
                helper.running = False
                tree.pop(200)
                rc._kill("Games.exe", lambda *_args, **_kwargs: None, label="游戏")
            else:
                self.assertEqual(closed, [])
                # PID 204 was reused, and a new instance was started after MaaEnd.
                births[204] = 32
                tree[301] = ("games.exe", 1)
            return "completed"

        def terminate(pid, born, path=None):
            closed.append((pid, born, path))
            tree.pop(pid)
            return True

        def event(event):
            if event["type"] == "queue_finished":
                closed_at_finish.extend(closed)

        runner = rc.Runner(lambda *_args: None, event_func=event)
        with (patch.object(runner, "_run_one_body", side_effect=run_task),
              patch.object(rc, "_snapshot_process_tree", side_effect=lambda: dict(tree)),
              patch.object(rc, "_process_creation_time", side_effect=births.get),
              patch.object(rc, "_process_executable_path", side_effect=paths.get),
              patch.object(rc.time, "time_ns", return_value=(25 - 116444736000000000) * 100),
              patch.object(rc, "_terminate_verified_process", side_effect=terminate)):
            runner.run_all([{"name": "MaaEnd", "queue_cleanup_paths": [launcher_path]},
                            {"name": "Next"}])
        self.assertEqual(closed, [(202, 22, None), (201, 21, launcher_path)])
        self.assertEqual(closed_at_finish, closed)
        self.assertEqual(set(tree), {101, 203, 204, 301})

    def test_march7th_launch_witness_closes_detached_game_on_timeout(self):
        path = r"E:\Games\Star Rail Game\StarRail.exe"
        tree = {}
        births = {200: 20, 201: 21, 202: 22}
        root = FakeProcess(200)
        events = []
        runner = rc.Runner(lambda *_args: None, event_func=events.append, settle_sec=0)

        def expire(_procs, **kwargs):
            kwargs["on_tick"]()
            self.assertEqual(rc._process_scope.owner.detached_path(201), path)
            tree[202] = ("starrail.exe", 998)  # Later same-name process in another directory.
            return "task_timeout"

        def terminate(pid, born, expected):
            self.assertEqual((pid, born, expected), (201, 21, path))
            del tree[pid]
            return True

        with tempfile.TemporaryDirectory() as temp_dir:
            log = Path(temp_dir) / "2026-12-07.log"
            log.write_text("历史日志\n", encoding="utf-8")

            def launch(*_args, **_kwargs):
                tree.update({200: ("march7th launcher.exe", 1), 201: ("starrail.exe", 999)})
                log.write_text("历史日志\n2026-12-07 05:22:56,230 | INFO | 游戏启动：" +
                               path + "\n", encoding="utf-8")
                return root

            plugin = {"name": "崩铁", "launcher": os.path.abspath(__file__),
                      "game_processes": ["StarRail.exe"], "log_file": str(log),
                      "queue_cleanup_paths": [path], "adopt_detached_game": True}
            with (patch.object(rc, "_snapshot_process_tree", side_effect=lambda: dict(tree)),
                  patch.object(rc, "_process_creation_time", side_effect=births.get),
                  patch.object(rc, "_process_executable_path",
                               side_effect=lambda pid: path if pid == 201 else r"C:\Other\StarRail.exe"),
                  patch.object(rc, "_tasklist_running", return_value=True),
                  patch.object(rc.subprocess, "Popen", side_effect=launch),
                  patch.object(rc, "_terminate_verified_process", side_effect=terminate) as kill,
                  patch.object(runner, "_wait_until_all_gone", side_effect=expire)):
                runner.run_all([plugin])
            kill.assert_called_once_with(201, 21, path)
            self.assertTrue(root.terminated)
            self.assertIn(202, tree)
            self.assertEqual(events[-1]["result"], "partial")

    def test_cleanup_retries_and_reports_a_process_that_still_exists(self):
        path = r"E:\Games\StarRail.exe"
        for exits_after_retry in (True, False):
            with self.subTest(exits_after_retry=exits_after_retry):
                tree = {}
                births = {200: 20, 201: 21}
                events = []
                log = []
                runner = rc.Runner(log.append, event_func=events.append, settle_sec=0)

                def run_task(*_args):
                    tree[200] = ("launcher.exe", 1)
                    rc._process_scope.owner.add_root(FakeProcess(200))
                    tree[201] = ("starrail.exe", 999)
                    return "completed"

                calls = []

                def terminate(pid, born, expected):
                    calls.append((pid, born, expected))
                    if exits_after_retry and len(calls) == 2:
                        tree.pop(pid)
                        return True
                    return False

                with (patch.object(runner, "_run_one_body", side_effect=run_task),
                      patch.object(rc, "_snapshot_process_tree", side_effect=lambda: dict(tree)),
                      patch.object(rc, "_process_creation_time", side_effect=births.get),
                      patch.object(rc, "_process_executable_path", return_value=path),
                      patch.object(rc, "_terminate_verified_process", side_effect=terminate),
                      patch.object(rc.time, "sleep")):
                    runner.run_all([{"name": "崩铁", "queue_cleanup_paths": [path]}])
                expected_calls = 2 if exits_after_retry else 3
                self.assertEqual(calls, [(201, 21, path)] * expected_calls)
                self.assertEqual(events[-1]["result"], "partial" if exits_after_retry else "cleanup_failed")
                self.assertEqual(any("[收尾异常]" in line and "PID 201" in line for line in log),
                                 not exits_after_retry)

    def test_unverified_new_pid_causes_cleanup_error_without_termination(self):
        tree = {}
        events = []
        runner = rc.Runner(lambda *_args: None, event_func=events.append, settle_sec=0)

        def run_task(*_args):
            tree[200] = ("launcher.exe", 1)
            rc._process_scope.owner.add_root(FakeProcess(200))
            tree[201] = ("starrail.exe", 999)
            return "completed"

        with (patch.object(runner, "_run_one_body", side_effect=run_task),
              patch.object(rc, "_snapshot_process_tree", side_effect=lambda: dict(tree)),
              patch.object(rc, "_process_creation_time", side_effect={200: 20}.get),
              patch.object(rc, "_process_executable_path", return_value=None),
              patch.object(rc, "_terminate_verified_process") as kill,
              patch.object(rc.time, "sleep")):
            runner.run_all([{"name": "崩铁", "game_processes": ["StarRail.exe"]}])
        kill.assert_not_called()
        self.assertEqual(events[-1]["result"], "cleanup_failed")

    @unittest.skipUnless(os.name == "nt", "Windows process handle check")
    def test_detached_kill_rechecks_path_on_same_handle(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            born = rc._process_creation_time(child.pid)
            path = rc._process_executable_path(child.pid)
            self.assertIsNotNone(born)
            self.assertTrue(path and path.lower().endswith("python.exe"))
            self.assertFalse(rc._terminate_verified_process(
                child.pid, born, r"C:\wrong\python.exe"))
            self.assertIsNone(child.poll())
            self.assertFalse(rc._terminate_verified_process(
                child.pid, born + 1, path))
            self.assertIsNone(child.poll())
            self.assertTrue(rc._terminate_verified_process(child.pid, born, path))
            child.wait(timeout=5)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)

    def _scope(self, owner):
        prior = getattr(rc._process_scope, "owner", None)
        rc._process_scope.owner = owner
        self.addCleanup(setattr, rc._process_scope, "owner", prior)

    def test_only_new_descendant_is_killed_when_names_match(self):
        # PID 100 原本由用户打开；PID 201 是本轮助手 PID 200 启动的游戏；
        # PID 300 则是运行期间另外打开的同名游戏。
        tree = {100: ("game.exe", 1)}
        births = {100: 10, 200: 20, 201: 21, 300: 30}
        with patch.object(rc, "_snapshot_process_tree",
                          side_effect=lambda: dict(tree)), \
                patch.object(rc, "_process_creation_time",
                             side_effect=lambda pid: births.get(pid)):
            owner = rc._ProcessOwnership()
            tree.update({200: ("helper.exe", 1),
                         201: ("game.exe", 200),
                         300: ("game.exe", 1)})
            owner.add_root(FakeProcess(200))
            self._scope(owner)
            with patch.object(rc, "_terminate_verified_process", return_value=True) as terminate:
                rc._kill("Game.exe", lambda _msg, level=None: None,
                         label="游戏")
            terminate.assert_called_once_with(201, 21)

    def test_cleanup_log_identifies_descendant_instead_of_repeating_game_name(self):
        tree = {}
        births = {200: 20, 201: 21}
        game = FakeProcess(200)
        logs = []
        with (patch.object(rc, "_snapshot_process_tree", side_effect=lambda: dict(tree)),
              patch.object(rc, "_process_creation_time", side_effect=lambda pid: births.get(pid)),
              patch.object(rc, "_terminate_verified_process", return_value=True) as terminate):
            owner = rc._ProcessOwnership()
            tree.update({200: ("game.exe", 1), 201: ("crashhandler.exe", 200)})
            owner.add_root(game)
            self._scope(owner)
            rc._kill("Game.exe", lambda msg, level=None: logs.append(msg), label="游戏")

        terminate.assert_called_once_with(201, 21)
        self.assertTrue(game.terminated)
        child_line = next(line for line in logs if "PID 201" in line)
        self.assertIn("crashhandler.exe", child_line)
        self.assertIn("后代", child_line)
        self.assertIn("Game.exe", next(line for line in logs if "PID 200" in line))

    def test_detached_game_from_fresh_script_launch_can_be_closed(self):
        # cmd /c start 在下次快照前就退出，游戏的父 PID 无法沿已知进程树追溯。
        tree = {}
        births = {200: 20, 201: 21}
        game_path = r"E:\Games\ZenlessZoneZero Game\ZenlessZoneZero.exe"
        with (patch.object(rc, "_snapshot_process_tree", side_effect=lambda: dict(tree)),
              patch.object(rc, "_process_creation_time", side_effect=lambda pid: births.get(pid)),
              patch.object(rc, "_process_executable_path", side_effect=lambda pid: game_path if pid == 201 else None),
              patch.object(rc, "_terminate_verified_process", return_value=True) as terminate):
            owner = rc._ProcessOwnership()
            tree[200] = ("onedragon-launcher.exe", 1)
            owner.add_root(FakeProcess(200))
            tree[201] = ("zenlesszonezero.exe", 999)  # 短命 cmd 的 PID
            self.assertEqual(owner.matching_pids("ZenlessZoneZero.exe"), [])
            self.assertEqual(owner.claim_detached_game("ZenlessZoneZero.exe", game_path), 201)
            self._scope(owner)
            rc._kill("ZenlessZoneZero.exe", lambda _msg, level=None: None, label="游戏")
            terminate.assert_called_once_with(201, 21, game_path)

    def test_detached_adoption_rejects_preexisting_or_ambiguous_game(self):
        game_path = r"E:\Games\ZenlessZoneZero Game\ZenlessZoneZero.exe"
        for baseline, extra in [
            ({100: ("zenlesszonezero.exe", 1)}, {201: ("zenlesszonezero.exe", 999)}),
            ({}, {201: ("zenlesszonezero.exe", 999), 202: ("zenlesszonezero.exe", 998)}),
        ]:
            with self.subTest(baseline=baseline, extra=extra):
                tree = dict(baseline)
                births = {100: 10, 200: 20, 201: 21, 202: 22}
                with (patch.object(rc, "_snapshot_process_tree", side_effect=lambda: dict(tree)),
                      patch.object(rc, "_process_creation_time", side_effect=lambda pid: births.get(pid)),
                      patch.object(rc, "_process_executable_path", return_value=game_path)):
                    owner = rc._ProcessOwnership()
                    tree[200] = ("onedragon-launcher.exe", 1)
                    owner.add_root(FakeProcess(200))
                    tree.update(extra)
                    self.assertIsNone(owner.claim_detached_game("ZenlessZoneZero.exe", game_path))

    def test_detached_adoption_rejects_wrong_path_and_pid_reuse(self):
        tree = {}
        births = {200: 20, 201: 21}
        game_path = r"E:\Games\ZenlessZoneZero Game\ZenlessZoneZero.exe"
        with (patch.object(rc, "_snapshot_process_tree", side_effect=lambda: dict(tree)),
              patch.object(rc, "_process_creation_time", side_effect=lambda pid: births.get(pid)),
              patch.object(rc, "_process_executable_path", return_value=r"C:\Other\ZenlessZoneZero.exe")):
            owner = rc._ProcessOwnership()
            tree[200] = ("onedragon-launcher.exe", 1)
            owner.add_root(FakeProcess(200))
            tree[201] = ("zenlesszonezero.exe", 999)
            self.assertIsNone(owner.claim_detached_game("ZenlessZoneZero.exe", game_path))
        with (patch.object(rc, "_snapshot_process_tree", side_effect=lambda: dict(tree)),
              patch.object(rc, "_process_creation_time", side_effect=lambda pid: births.get(pid)),
              patch.object(rc, "_process_executable_path", return_value=game_path)):
            self.assertEqual(owner.claim_detached_game("ZenlessZoneZero.exe", game_path), 201)
            births[201] = 31
            self.assertEqual(owner.matching_pids("ZenlessZoneZero.exe"), [])

    def test_one_launch_witness_cannot_claim_a_second_game(self):
        tree = {}
        births = {200: 20, 201: 21, 202: 22}
        game_path = r"E:\Games\ZenlessZoneZero Game\ZenlessZoneZero.exe"
        with (patch.object(rc, "_snapshot_process_tree", side_effect=lambda: dict(tree)),
              patch.object(rc, "_process_creation_time", side_effect=lambda pid: births.get(pid)),
              patch.object(rc, "_process_executable_path", return_value=game_path)):
            owner = rc._ProcessOwnership()
            tree[200] = ("onedragon-launcher.exe", 1)
            owner.add_root(FakeProcess(200))
            tree[201] = ("zenlesszonezero.exe", 999)
            self.assertEqual(owner.claim_detached_game("ZenlessZoneZero.exe", game_path,
                                                       launch_sequence=1), 201)
            del tree[201]
            tree[202] = ("zenlesszonezero.exe", 998)
            self.assertIsNone(owner.claim_detached_game("ZenlessZoneZero.exe", game_path,
                                                        launch_sequence=1))
            self.assertEqual(owner.claim_detached_game("ZenlessZoneZero.exe", game_path,
                                                       launch_sequence=2), 202)

    def test_unverified_process_is_left_running(self):
        tree = {100: ("game.exe", 1)}
        logs = []
        with patch.object(rc, "_snapshot_process_tree",
                          side_effect=lambda: dict(tree)), \
                patch.object(rc, "_process_creation_time", return_value=10):
            owner = rc._ProcessOwnership()
            owner.add_root(FakeProcess(200))  # 快照中没有本轮启动的进程
            self._scope(owner)
            with patch.object(rc, "_terminate_verified_process") as terminate:
                rc._kill("Game.exe",
                         lambda msg, level=None: logs.append(msg),
                         label="游戏")
            terminate.assert_not_called()
        self.assertIn("无法确认", "\n".join(logs))

    def test_pid_reuse_is_not_killed(self):
        tree = {}
        births = {200: 20, 201: 21}
        with patch.object(rc, "_snapshot_process_tree",
                          side_effect=lambda: dict(tree)), \
                patch.object(rc, "_process_creation_time",
                             side_effect=lambda pid: births.get(pid)):
            owner = rc._ProcessOwnership()
            tree.update({200: ("helper.exe", 1), 201: ("game.exe", 200)})
            owner.add_root(FakeProcess(200))
            # 旧子进程退出，PID 201 被别的进程复用。
            tree[201] = ("game.exe", 999)
            births[201] = 31
            self._scope(owner)
            with patch.object(rc, "_terminate_verified_process") as terminate:
                rc._kill("Game.exe", lambda _msg, level=None: None)
            terminate.assert_not_called()

    def test_child_remains_owned_after_launcher_exits(self):
        tree = {}
        births = {200: 20, 201: 21}
        process = FakeProcess(200)
        with patch.object(rc, "_snapshot_process_tree",
                          side_effect=lambda: dict(tree)), \
                patch.object(rc, "_process_creation_time",
                             side_effect=lambda pid: births.get(pid)):
            owner = rc._ProcessOwnership()
            tree[200] = ("launcher.exe", 1)
            owner.add_root(process)
            tree[201] = ("game.exe", 200)
            owner.observe()  # 父进程还在时核验子进程身份
            process.running = False
            del tree[200]
            self._scope(owner)
            with patch.object(rc, "_terminate_verified_process", return_value=True) as terminate:
                rc._kill("Game.exe", lambda _msg, level=None: None)
            terminate.assert_called_once_with(201, 21)

    def test_exited_reused_launcher_pid_cannot_claim_new_child(self):
        tree = {}
        births = {200: 20, 201: 21}
        process = FakeProcess(200)
        with patch.object(rc, "_snapshot_process_tree",
                          side_effect=lambda: dict(tree)), \
                patch.object(rc, "_process_creation_time",
                             side_effect=lambda pid: births.get(pid)):
            owner = rc._ProcessOwnership()
            tree[200] = ("launcher.exe", 1)
            owner.add_root(process)
            process.running = False
            births[200] = 30  # 同一个 PID 被外部进程复用后再次退出
            tree.clear()
            tree[201] = ("game.exe", 200)
            self.assertEqual(owner.matching_targets("game.exe"), [])

    def test_child_older_than_root_is_not_claimed_after_pid_reuse(self):
        tree = {}
        births = {200: 20, 201: 19}
        with patch.object(rc, "_snapshot_process_tree",
                          side_effect=lambda: dict(tree)), \
                patch.object(rc, "_process_creation_time",
                             side_effect=lambda pid: births.get(pid)):
            owner = rc._ProcessOwnership()
            tree.update({200: ("launcher.exe", 1),
                         201: ("game.exe", 200)})
            owner.add_root(FakeProcess(200))
            self.assertEqual(owner.matching_targets("game.exe"), [])

    def test_reused_launcher_pid_does_not_own_new_process(self):
        tree = {}
        births = {200: 20, 201: 21}
        process = FakeProcess(200)
        with patch.object(rc, "_snapshot_process_tree",
                          side_effect=lambda: dict(tree)), \
                patch.object(rc, "_process_creation_time",
                             side_effect=lambda pid: births.get(pid)):
            owner = rc._ProcessOwnership()
            tree[200] = ("launcher.exe", 1)
            owner.add_root(process)
            process.running = False
            births[200] = 30  # PID 200 已分配给别的进程
            tree[200] = ("other.exe", 1)
            tree[201] = ("game.exe", 200)
            self._scope(owner)
            with patch.object(rc, "_terminate_verified_process") as terminate:
                rc._kill("Game.exe", lambda _msg, level=None: None)
            terminate.assert_not_called()

    def test_root_cleanup_does_not_kill_unverified_descendant(self):
        tree = {}
        process = FakeProcess(200)
        with patch.object(rc, "_snapshot_process_tree",
                          side_effect=lambda: dict(tree)), \
                patch.object(rc, "_process_creation_time",
                             side_effect=lambda pid: 20 if pid == 200 else None):
            owner = rc._ProcessOwnership()
            tree.update({200: ("helper.exe", 1), 201: ("game.exe", 200)})
            owner.add_root(process)
            self._scope(owner)
            rc._kill("helper.exe", lambda _msg, level=None: None)
            self.assertTrue(process.terminated)
            self.assertEqual(owner.matching_targets("game.exe"), [])

    def test_stop_cleans_only_this_task_processes(self):
        """停止时结束本任务启动的游戏和助手，保留用户原先打开的同名进程。"""
        tree = {100: ("game.exe", 1)}
        births = {100: 10, 200: 20, 201: 21, 300: 30}
        root = FakeProcess(200)
        with (patch.object(rc, "_snapshot_process_tree",
                           side_effect=lambda: dict(tree)),
              patch.object(rc, "_process_creation_time",
                           side_effect=lambda pid: births.get(pid)),
              patch.object(rc, "_terminate_verified_process",
                           return_value=True) as terminate):
            owner = rc._ProcessOwnership()
            tree.update({200: ("helper.exe", 1),
                         201: ("game.exe", 200),
                         300: ("game.exe", 1)})
            owner.add_root(root)
            owner.cleanup_owned(lambda _msg, level=None: None)
        terminate.assert_called_once_with(201, 21)
        self.assertTrue(root.terminated)
        self.assertNotIn(100, [c.args[0] for c in terminate.call_args_list])
        self.assertNotIn(300, [c.args[0] for c in terminate.call_args_list])

    def test_run_one_stop_uses_owned_cleanup_before_return(self):
        tree = {}
        births = {200: 20}
        root = FakeProcess(200)
        stopped = threading.Event()
        logs = []
        runner = rc.Runner(lambda msg, level=None: logs.append(msg), stopped)

        def body(*_args):
            tree[200] = ("helper.exe", 1)
            rc._process_scope.owner.add_root(root)
            stopped.set()
            return "stopped"

        with (patch.object(rc, "_snapshot_process_tree",
                           side_effect=lambda: dict(tree)),
              patch.object(rc, "_process_creation_time",
                           side_effect=lambda pid: births.get(pid)),
              patch.object(runner, "_run_one_body", side_effect=body)):
            result = runner._run_one(1, 1, {"name": "测试任务"})
        self.assertEqual(result, "stopped")
        self.assertTrue(root.terminated)
        self.assertTrue(any("已关闭本轮启动" in line for line in logs))

    def test_parallel_tasks_have_separate_ownership(self):
        with patch.object(rc, "_terminate_verified_process", return_value=True) as terminate:
            barrier = threading.Barrier(2)
            errors = []

            def clean(pid):
                try:
                    class Owner:
                        def matching_targets(self, _name):
                            return [(pid, pid + 100, None)]

                    rc._process_scope.owner = Owner()
                    barrier.wait(timeout=2)
                    rc._kill("Helper.exe", lambda _msg, level=None: None)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    rc._process_scope.owner = None

            threads = [threading.Thread(target=clean, args=(pid,))
                       for pid in (200, 201)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=3)
            self.assertFalse(errors)
            self.assertEqual(
                {call.args for call in terminate.call_args_list},
                {(200, 300), (201, 301)})


if __name__ == "__main__":
    unittest.main()
