# -*- coding: utf-8 -*-
"""Recovery records must survive an interrupted replacement."""

import json
import os
import tempfile
import unittest
from unittest.mock import patch

import recovery_state


class TestRecoveryState(unittest.TestCase):
    def test_replace_failure_keeps_original_record(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"w": 2560}, handle)
            with patch.object(recovery_state.os, "replace", side_effect=OSError("disk full")):
                self.assertFalse(recovery_state.write_json(path, {"w": 1920}))
            with open(path, "r", encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"w": 2560})
            self.assertEqual(os.listdir(folder), ["state.json"])

    def test_written_record_is_readable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            self.assertTrue(recovery_state.write_json(path, {"original": [2560, 1600]}))
            with open(path, "r", encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"original": [2560, 1600]})


if __name__ == "__main__":
    unittest.main()
