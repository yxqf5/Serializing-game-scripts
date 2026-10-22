# -*- coding: utf-8 -*-
"""逻辑层粘合:从 tkinter 版 游戏助手.pyw 平移的模块级辅助(契约见 PORTING.md)。"""
import glob
import json
import os
import sys

from app_paths import data_dir

BASE_DIR = data_dir()
PLUGIN_DIR = os.path.join(BASE_DIR, "plugins")
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")
LOG_DIR = os.path.join(BASE_DIR, "logs")
DAILY_STATE_FILE = os.path.join(BASE_DIR, "daily_state.json")

# 界面日志视图最多保留的行数(只影响上屏;复制/导出走 LogStore 全量,是另一回事)
LOG_VIEW_LINES = 2000

WAIT_MODE_LABELS = {
    "game": "等待游戏进程（助手跑完会关游戏）",
    "helper": "等待助手自己退出（如 MAA／模拟器类）",
}

# 开跑前从磁盘重读的插件字段:日志关键词/兜底开关只影响运行行为、不涉及
# 界面显示,同步一次即可让外部(或手动)修改 json 后无需重启助手
RUNTIME_PATTERN_KEYS = (
    "daily_done_patterns", "daily_pending_patterns", "stamina_patterns",
    "reward_patterns", "abort_on_pending", "finish_on_done", "max_run_min",
)


def refresh_pattern_fields(plugins: list) -> None:
    """从磁盘重读插件的日志关键词/兜底字段，覆盖内存中的同名值。

    助手常驻等定时任务，运行期间插件 json 可能被外部更新；单个插件
    读取失败或字段缺失时保留内存值（显示类字段不动）。
    """
    for p in plugins:
        file_path = p.get("_file")
        if not file_path:
            continue
        try:
            with open(file_path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            continue
        for key in RUNTIME_PATTERN_KEYS:
            if key in d:
                p[key] = d[key]


def load_settings() -> dict:
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _atomic_write_json(path, data):
    """先写临时文件再原子替换,写一半崩溃/断电不会留下半截 json。

    直接覆盖写目标文件时进程中途被杀会留下截断的 json:settings.json
    损坏即全部设置丢失(路径缓存/邮件授权码/定时/窗口几何),插件 json
    损坏即该游戏配置丢失。os.replace 在同一卷上是原子操作。
    """
    tmp = "%s.tmp" % path
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        raise


def save_settings(d: dict) -> None:
    try:
        _atomic_write_json(SETTINGS_FILE, d)
    except Exception as e:
        print("保存设置失败:", e)


def load_plugins() -> list:
    items = []
    if not os.path.isdir(PLUGIN_DIR):
        return items
    for f in glob.glob(os.path.join(PLUGIN_DIR, "*.json")):
        try:
            with open(f, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            d["_file"] = f
            items.append(d)
        except Exception as e:
            print("读取插件失败:", f, e)
    items.sort(key=lambda x: (int(x.get("order", 999)), x.get("name", "")))
    for d in items:
        if d.get("preset_id") == "maa_gui" and "parallel" not in d:
            d["parallel"] = True
            try:
                save_plugin(d)
            except Exception:
                pass
    return items


def save_plugin(p: dict) -> None:
    data = {k: v for k, v in p.items() if not k.startswith("_")}
    try:
        _atomic_write_json(p["_file"], data)
    except Exception as e:
        print("保存插件失败:", p.get("name"), e)


def log_tag_for(msg: str, level=None):
    """日志着色:结构化级别优先,无级别时回退关键词匹配(移植 App._log_tag_for)。"""
    if level:
        tag = {
            "error": "log_err",
            "warn": "log_warn",
            "gold": "log_gold",
            "blue": "log_blue",
            "ok": "log_ok",
        }.get(level)
        if tag:
            return tag
    if "[每日未完成]" in msg:
        return "log_err"
    if "[每日完成]" in msg:
        return "log_gold"
    if "[体力]" in msg:
        return "log_blue"
    if any(k in msg for k in ("[跳过]", "[失败]", "未找到启动器", "未配置启动器", "配置不完整")):
        return "log_err"
    if "[警告]" in msg:
        return "log_warn"
    if ("==========" in msg) or ("────────" in msg) or ("任务结果 ·" in msg) or ("结果输出完毕" in msg):
        return "log_ok"
    if msg.startswith(("# ", "## ", "### ")) or msg.startswith("```"):
        return "log_ok"
    return None
