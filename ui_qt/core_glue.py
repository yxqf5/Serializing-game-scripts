# -*- coding: utf-8 -*-
"""逻辑层粘合:从 tkinter 版 游戏助手.pyw 平移的模块级辅助(契约见 PORTING.md)。"""
import glob
import base64
import json
import os
import sys
import tempfile
import threading
from contextlib import contextmanager

from app_paths import data_dir

BASE_DIR = data_dir()
PLUGIN_DIR = os.path.join(BASE_DIR, "plugins")
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")
LOG_DIR = os.path.join(BASE_DIR, "logs")
DAILY_STATE_FILE = os.path.join(BASE_DIR, "daily_state.json")

# 界面日志视图最多保留的行数(只影响上屏;复制/导出走 LogStore 全量,是另一回事)
LOG_VIEW_LINES = 2000

_CONFIG_THREAD_LOCK = threading.RLock()

WAIT_MODE_LABELS = {
    "game": "等待游戏进程（助手跑完会关游戏）",
    "helper": "等待助手自己退出（如 MAA／模拟器类）",
}

# 开跑前从磁盘重读的插件字段:日志关键词/兜底开关只影响运行行为、不涉及
# 界面显示,同步一次即可让外部(或手动)修改 json 后无需重启助手
RUNTIME_PATTERN_KEYS = (
    "daily_done_patterns", "daily_pending_patterns", "stamina_patterns",
    "reward_patterns", "abort_on_pending", "finish_on_done", "max_run_min",
    "max_run_mode",
    "completion_mode",
    "diagnostic_patterns",
)


def refresh_pattern_fields(plugins: list) -> None:
    """从磁盘重读插件的日志关键词/兜底字段，覆盖内存中的同名值。

    助手常驻等定时任务，运行期间插件 json 可能被外部更新；单个插件
    读取失败或字段缺失时保留内存值（显示类字段不动）。
    """
    with _config_write_lock():
        _recover_json_batch_locked()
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
    with _config_write_lock():
        _recover_json_batch_locked()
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
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        raise


def _json_batch_journal_path():
    """未完成的设置提交记录放在 settings.json 旁边。"""
    return SETTINGS_FILE + ".apply-journal"


@contextmanager
def _config_write_lock():
    """串行化多文件提交和恢复；进程退出会自动释放系统文件锁。"""
    with _CONFIG_THREAD_LOCK:
        lock_path = _json_batch_journal_path() + ".lock"
        with open(lock_path, "a+b") as lock_file:
            if os.name == "nt":
                import msvcrt
                if os.path.getsize(lock_path) == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _atomic_write_bytes(path, content):
    """在目标所在目录创建临时文件，写入并刷盘后原子替换。"""
    folder = os.path.dirname(os.path.abspath(path))
    fd, temp_path = tempfile.mkstemp(prefix=".settings-apply-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def _is_config_target(path):
    """恢复记录只能改写本设置文件或当前插件目录中的 JSON。"""
    if not os.path.isabs(path):
        return False
    actual = os.path.normcase(os.path.realpath(path))
    settings = os.path.normcase(os.path.realpath(SETTINGS_FILE))
    if actual == settings:
        return True
    plugin_root = os.path.normcase(os.path.realpath(PLUGIN_DIR))
    try:
        return (actual.lower().endswith(".json") and
                os.path.commonpath((actual, plugin_root)) == plugin_root)
    except ValueError:
        return False


def _restore_json_batch(snapshots):
    """按原始字节恢复；中途失败时保留日志，下次启动可重试。"""
    for snapshot in reversed(snapshots):
        path = snapshot["path"]
        if not _is_config_target(path):
            raise ValueError("设置恢复记录包含非法路径：%s" % path)
        if snapshot["existed"]:
            content = base64.b64decode(snapshot["content"], validate=True)
            _atomic_write_bytes(path, content)
        elif os.path.exists(path):
            os.remove(path)


def _recover_json_batch_locked():
    journal_path = _json_batch_journal_path()
    if not os.path.exists(journal_path):
        return
    with open(journal_path, "r", encoding="utf-8") as fh:
        journal = json.load(fh)
    if (not isinstance(journal, dict) or journal.get("version") != 1 or
            not isinstance(journal.get("files"), list)):
        raise ValueError("无法识别设置恢复记录：%s" % journal_path)
    # 先核验所有目标，避免一半恢复后才发现记录损坏。
    for snapshot in journal["files"]:
        if (not isinstance(snapshot, dict) or
                not isinstance(snapshot.get("path"), str) or
                not isinstance(snapshot.get("existed"), bool) or
                not isinstance(snapshot.get("content"), str) or
                not _is_config_target(snapshot["path"])):
            raise ValueError("设置恢复记录无效：%s" % journal_path)
        base64.b64decode(snapshot["content"], validate=True)
    _restore_json_batch(journal["files"])
    os.remove(journal_path)


def _recover_json_batch():
    if os.path.exists(_json_batch_journal_path()):
        with _config_write_lock():
            _recover_json_batch_locked()


def _atomic_write_json_batch(updates):
    """多配置文件提交：预校验、持久化原始内容、失败回滚。"""
    updates = list(updates)
    if not updates:
        return
    with _config_write_lock():
        _recover_json_batch_locked()
        snapshots = []
        prepared = []
        seen = set()
        for path, data in updates:
            path = os.path.abspath(os.fspath(path))
            if not _is_config_target(path):
                raise ValueError("设置文件不在配置目录中：%s" % path)
            key = os.path.normcase(os.path.realpath(path))
            if key in seen:
                raise ValueError("重复的设置文件：%s" % path)
            seen.add(key)
            json.dumps(data, ensure_ascii=False, indent=2)  # 改盘前验证全部内容
            try:
                with open(path, "rb") as fh:
                    old_content = fh.read()
                existed = True
            except FileNotFoundError:
                old_content = b""
                existed = False
            snapshots.append({"path": path, "existed": existed,
                              "content": base64.b64encode(old_content).decode("ascii")})
            prepared.append((path, data))
        journal_path = _json_batch_journal_path()
        record = json.dumps({"version": 1, "files": snapshots},
                            ensure_ascii=False).encode("utf-8")
        _atomic_write_bytes(journal_path, record)
        try:
            for path, data in prepared:
                _atomic_write_json(path, data)
            os.remove(journal_path)
        except Exception as exc:
            try:
                _restore_json_batch(snapshots)
                if os.path.exists(journal_path):
                    os.remove(journal_path)
            except Exception as rollback_exc:
                raise RuntimeError(
                    "设置提交失败且回滚未完成，恢复记录保留在 %s：%s" %
                    (journal_path, rollback_exc)) from exc
            raise


def save_settings(d: dict) -> None:
    try:
        with _config_write_lock():
            _recover_json_batch_locked()
            _atomic_write_json(SETTINGS_FILE, d)
    except Exception as e:
        print("保存设置失败:", e)


def load_plugins() -> list:
    with _config_write_lock():
        _recover_json_batch_locked()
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
                    _atomic_write_json(d["_file"],
                                       {k: v for k, v in d.items()
                                        if not k.startswith("_")})
                except Exception as e:
                    print("保存插件失败:", d.get("name"), e)
        return items


def save_plugin(p: dict) -> None:
    data = {k: v for k, v in p.items() if not k.startswith("_")}
    try:
        with _config_write_lock():
            _recover_json_batch_locked()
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
