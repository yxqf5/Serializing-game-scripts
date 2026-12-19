"""Failed daily runs must retain the native reason without changing completion."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import log_watcher
import preset_catalog
import runner_core
from ui_qt import core_glue


class FailureDiagnosticsTests(unittest.TestCase):
    def test_zzz_group_finished_is_not_daily_reward_success(self):
        import re
        root = Path(__file__).resolve().parents[1]
        plugin = json.loads((root / "plugins/1_绝区零.json").read_text(encoding="utf-8"))
        catalog = preset_catalog.load_catalog()
        game = preset_catalog.get_game(catalog, "zzz")
        preset = preset_catalog.get_script(game, "onedragon")
        for config in (plugin, preset):
            rules = [re.compile(text) for text in config["daily_done_patterns"]]
            for misleading in (
                "指令[ 一条龙 ] 执行成功 返回状态 全部结束",
                "指令[ 活跃度奖励 ] 节点 点击奖励 -> 查看奖励结果 返回状态 日常奖励领取成功",
            ):
                self.assertFalse(any(rule.search(misleading) for rule in rules))
            self.assertTrue(any(rule.search("指令[ 活跃度奖励 ] 执行成功 返回状态 成功") for rule in rules))
            self.assertTrue(any(rule.search("指令[ 执行应用组 one_dragon ] 节点 执行应用 返回状态 应用已完成 活跃度奖励") for rule in rules))

    def test_native_failure_reason_survives_runner_and_later_success(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "run.log"
            path.write_text("ReadPathSync 目录不存在: 昨日旧错误\n", encoding="utf-8")
            plugin = dict(log_file=str(path), log_encoding="utf-8",
                          daily_done_patterns=["今日奖励已领取"],
                          daily_pending_patterns=["未领取"],
                          diagnostic_patterns=["ReadPathSync 目录不存在", "未找到委托.*流程"])
            runner = runner_core.Runner(lambda *args, **kwargs: None)
            watcher = runner._start_log_watcher(plugin)
            with path.open("a", encoding="utf-8") as output:
                output.write('ReadPathSync 目录不存在: "process/至冬/Basic/邪恶的扩张"\n'
                             '未找到委托 "邪恶的扩张" 的流程\n'
                             '检查每日奖励结果："未领取"\n')
            watcher.poll()
            result = watcher.finish()
            self.assertEqual(result["task_status"], log_watcher.TASK_INCOMPLETE)
            self.assertEqual(len(result["diagnostics"]), 2)
            self.assertIn("process/至冬", result["diagnostics"][0])
            self.assertNotIn("昨日", "".join(result["diagnostics"]))
            with path.open("a", encoding="utf-8") as output:
                output.write("今日奖励已领取\n")
            watcher.poll()
            self.assertEqual(watcher.finish()["task_status"], log_watcher.TASK_COMPLETED)

    def test_config_reload_and_preset_import_preserve_native_diagnostics(self):
        rules = ["切换到游戏窗口失败", "PrintWindow.*超时"]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plugin.json"
            path.write_text(json.dumps({"diagnostic_patterns": rules}), encoding="utf-8")
            plugin = {"_file": str(path), "diagnostic_patterns": []}
            with patch.object(core_glue, "SETTINGS_FILE", str(Path(folder) / "settings.json")):
                core_glue.refresh_pattern_fields([plugin])
            self.assertEqual(plugin["diagnostic_patterns"], rules)
        imported = preset_catalog.build_plugin(
            {"id": "zzz", "name": "绝区零"},
            {"id": "onedragon", "name": "OneDragon", "diagnostic_patterns": rules},
            r"C:\Games\OneDragon.exe")
        self.assertEqual(imported["diagnostic_patterns"], rules)
