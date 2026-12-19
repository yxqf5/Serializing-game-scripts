import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import app_lifecycle as lifecycle


class LifecycleTests(unittest.TestCase):
    def test_records_start_and_exit_with_native_handle_kept_open(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(lifecycle, "_sink", None), \
                patch.object(lifecycle, "_native_file", None), \
                patch.object(lifecycle.faulthandler, "enable") as enable:
            lifecycle.initialize_lifecycle(folder, smoke=True)
            handle = lifecycle._native_file
            try:
                lifecycle.record_lifecycle("event_loop_return", exit_code=0)
                rows = [json.loads(line) for line in
                        (Path(folder) / "进程生命周期.jsonl").read_text(
                            encoding="utf-8").splitlines()]
                self.assertEqual([r["event"] for r in rows],
                                 ["process_start", "event_loop_return"])
                self.assertTrue(rows[0]["smoke"])
                self.assertEqual(rows[1]["exit_code"], 0)
                self.assertGreater(rows[0]["pid"], 0)
                enable.assert_called_once_with(file=handle, all_threads=True)
                self.assertFalse(handle.closed)
            finally:
                if handle:
                    handle.close()

    def test_rotation_keeps_previous_evidence(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(lifecycle, "_sink", None), \
                patch.object(lifecycle, "_native_file", object()), \
                patch.object(lifecycle, "_MAX_BYTES", 16):
            path = Path(folder) / "进程生命周期.jsonl"
            old = b"preserved previous evidence\n"
            path.write_bytes(old)
            lifecycle.initialize_lifecycle(folder)
            self.assertEqual(path.with_suffix(".jsonl.1").read_bytes(), old)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))[
                "event"], "process_start")

    def test_unwritable_log_does_not_interrupt_startup_or_exit(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(lifecycle, "_sink", None), \
                patch.object(lifecycle, "_native_file", None):
            blocked = Path(folder) / "file"
            blocked.write_text("not a directory", encoding="utf-8")
            lifecycle.initialize_lifecycle(blocked)
            lifecycle.record_lifecycle("close_accepted")
            self.assertIsNone(lifecycle._sink)


if __name__ == "__main__":
    unittest.main()
