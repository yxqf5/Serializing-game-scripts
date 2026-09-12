# -*- coding: utf-8 -*-
"""日志回顾：按天列出 + 拆分运行记录（log_saver 纯函数）。"""
import os
import sys
import tempfile
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from log_saver import list_log_days, split_run_records

_SAMPLE = """# 运行日志 · 2026-09-12

## 运行记录 · 第 1 次 · 08:07:48 → 08:09:18 · 部分未完成

### 摘要

- 共 1 个游戏，完成 0 个，1 个未完成
- ❌ 明日方舟 · MAA · 一键长草（MuMu/ADB）

### 日志

```text
[08:07:48] 开始串行执行。
```

---

## 运行记录 · 第 2 次 · 08:11:14 → 08:15:54 · 用户停止

### 摘要

- 共 2 个游戏

### 日志

```text
[08:11:14] 已被用户中止。
```
"""


class TestListLogDays(unittest.TestCase):
    def test_only_date_md_files_sorted_desc(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("2026-09-10.md", "2026-09-12.md", "notes.txt",
                         "2026-09-11.md", "backup-2026-09-13.md"):
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    f.write("x")
            self.assertEqual(list_log_days(d),
                             ["2026-09-12.md", "2026-09-11.md", "2026-09-10.md"])

    def test_missing_dir_returns_empty(self):
        self.assertEqual(list_log_days(os.path.join(tempfile.gettempdir(), "no_such_dir_x")),
                         [])


class TestSplitRunRecords(unittest.TestCase):
    def test_splits_records_with_titles_and_bodies(self):
        records = split_run_records(_SAMPLE)
        self.assertEqual(len(records), 2)
        title1, text1 = records[0]
        self.assertEqual(title1, "运行记录 · 第 1 次 · 08:07:48 → 08:09:18 · 部分未完成")
        self.assertIn("## 运行记录 · 第 1 次", text1)
        self.assertIn("[08:07:48] 开始串行执行。", text1)
        # 「---」分隔线与下一条记录互不混入
        self.assertNotIn("---", text1)
        self.assertNotIn("第 2 次", text1)
        title2, text2 = records[1]
        self.assertIn("第 2 次", title2)
        self.assertIn("已被用户中止", text2)

    def test_file_header_not_in_any_record(self):
        records = split_run_records(_SAMPLE)
        joined = "\n".join(text for _t, text in records)
        self.assertNotIn("# 运行日志 · 2026-09-12", joined)

    def test_last_record_without_trailing_separator(self):
        text = "# 头\n\n## 运行记录 · 第 1 次 · a\n内容甲\n## 运行记录 · 第 2 次 · b\n内容乙\n"
        records = split_run_records(text)
        self.assertEqual([t for t, _ in records], ["运行记录 · 第 1 次 · a",
                                                   "运行记录 · 第 2 次 · b"])
        self.assertIn("内容甲", records[0][1])
        self.assertNotIn("内容乙", records[0][1])
        self.assertIn("内容乙", records[1][1])

    def test_no_records_returns_empty(self):
        self.assertEqual(split_run_records("# 运行日志 · 2026-09-12\n\n没有内容\n"), [])


if __name__ == "__main__":
    unittest.main()
