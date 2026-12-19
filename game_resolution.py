# -*- coding: utf-8 -*-
"""原神游戏内分辨率同步(注册表):防止游戏全屏启动时把桌面顶回非 16:9。

原神是 Unity 游戏,窗口分辨率存在注册表 HKCU 的 Screenmanager 键里
(CN 客户端 Software\\miHoYo\\原神,国际服 COGNOSPHERE\\GenshinImpact),
游戏每次启动按它设置显示模式,退出时把实际分辨率写回。

若里面存的是原生 2560x1600(16:10),即使助手开跑前已把桌面切到 16:9 的
2560x1440,游戏一启动也会把桌面顶回 1600,BetterGI 这类只支持 16:9 的
脚本会立即报「游戏窗口分辨率不是 16:9」拒跑(2026-09-14 实测)。

用法(模式同 display_ctrl 的"切换-还原"):
    changed, original, msg = game_resolution.sync(2560, 1440, game_running=False)
    ... 任务运行 ...
    game_resolution.restore_original(original, synced_wh=(2560, 1440))

崩溃兜底:主程序启动时调用 restore_pending()——上次进程被强杀/断电没走
收尾还原时,把注册表恢复为记录的原值(状态文件里同时记录了原始值与
当时写入的目标值,用户已自行改过则尊重现状只清记录)。

- sync:把注册表宽高暂改为运行分辨率,原值记入状态文件;
- restore_original:结束后还原原值(手动玩仍可用原生分辨率);
  若游戏退出时已自行写入别的值,则尊重游戏、不再还原。
- 只读写宽高两个值,全屏/窗口偏好(Fullscreen mode)不动;
  游戏正在运行时不写(避免被游戏退出时覆盖)。非 Windows 全部降级为空操作。
"""
import json
import os

try:
    import winreg
except ImportError:   # 非 Windows:降级为不可用
    winreg = None

from app_paths import data_dir
from recovery_state import write_json

# CN 客户端在前,国际服兜底
GAME_KEYS = ("Software\\miHoYo\\原神",
             "Software\\COGNOSPHERE\\GenshinImpact")
W_NAME = "Screenmanager Resolution Width_h182942802"
H_NAME = "Screenmanager Resolution Height_h2627697771"

STATE_FILE = os.path.join(data_dir(), "game_resolution_state.json")


def _read_wh():
    """遍历候选键,返回 (key_path, w, h);都不存在或不可用返回 None。"""
    if winreg is None or os.name != "nt":
        return None
    for path in GAME_KEYS:
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            continue
        try:
            w = int(winreg.QueryValueEx(k, W_NAME)[0])
            h = int(winreg.QueryValueEx(k, H_NAME)[0])
            return (path, w, h)
        except OSError:
            continue
        finally:
            k.Close()
    return None


def _write_wh(path, w, h):
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0,
                           winreg.KEY_SET_VALUE)
    except OSError:
        return False
    try:
        winreg.SetValueEx(k, W_NAME, 0, winreg.REG_DWORD, int(w))
        winreg.SetValueEx(k, H_NAME, 0, winreg.REG_DWORD, int(h))
        return True
    except OSError:
        return False
    finally:
        k.Close()


def _read_state():
    """→ (原始(w,h), 同步写入的目标(w,h)或None);无记录/损坏返回 None。

    旧格式状态文件没有目标值(tw/th),按 target=None 读入:恢复时不再
    校验当前值,直接还原(与 display_ctrl 的恢复语义一致)。
    """
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        orig = (int(d["w"]), int(d["h"]))
        target = None
        if d.get("tw") is not None and d.get("th") is not None:
            target = (int(d["tw"]), int(d["th"]))
        return (orig, target)
    except Exception:
        return None


def _write_state(original, target):
    return write_json(STATE_FILE, {"w": int(original[0]), "h": int(original[1]),
                                   "tw": int(target[0]), "th": int(target[1])})


def _clear_state():
    try:
        if os.path.isfile(STATE_FILE):
            os.remove(STATE_FILE)
    except Exception:
        pass


def sync(w, h, game_running=False):
    """开跑前把原神注册表分辨率暂改为 (w, h)。

    返回 (是否改动, 原始(w,h)或None, 说明文本)。
    游戏正在运行 / 找不到配置 / 已是目标值 时不动(已一致时顺带清掉
    上次可能残留的还原记录)。存在上次崩溃遗留的未还原记录时,先还原
    再读「当前值」——否则运行分辨率会被错记成原始值,原分辨率从此丢失。
    """
    if winreg is None or os.name != "nt":
        return (False, None, "")
    if game_running:
        return (False, None, "原神正在运行，跳过游戏分辨率同步")
    pending = _read_state()
    if pending:
        restored, msg = restore_pending()
        if not restored and _read_state():
            return (False, None, msg or "原神分辨率恢复失败，已取消同步")
    elif os.path.exists(STATE_FILE):
        return (False, None, "原神分辨率恢复记录损坏，已取消同步")
    found = _read_wh()
    if not found:
        return (False, None, "")
    path, cw, ch = found
    if (cw, ch) == (int(w), int(h)):
        return (False, None, "")
    if not _write_state((cw, ch), (int(w), int(h))):
        return (False, None, "无法保存原神分辨率恢复记录，已取消同步")
    if not _write_wh(path, w, h):
        current = _read_wh()
        if current and (current[1], current[2]) != (cw, ch):
            _write_wh(path, cw, ch)
        current = _read_wh()
        if current and (current[1], current[2]) == (cw, ch):
            _clear_state()
        return (False, None, "原神分辨率写入失败；已尝试恢复原值，必要时下次启动重试")
    return (True, (cw, ch),
            "已把原神分辨率从 %dx%d 暂改为 %dx%d（结束后自动还原），"
            "避免游戏启动时把桌面顶回非 16:9" % (cw, ch, w, h))


def restore_pending():
    """存在未还原的 sync 记录时,把注册表恢复为记录的原值(崩溃兜底)。

    由主程序启动时调用(模式同 display_ctrl.restore_if_needed):进程被
    强杀/断电后收尾还原没执行,注册表会一直停在运行分辨率。记录里同时
    存有当时写入的目标值:注册表当前值已不等于它(用户手动改过/游戏自己
    写过)时尊重现状、只清记录。返回 (是否恢复, 说明)。
    """
    state = _read_state()
    if not state:
        return (False, "")
    original, target = state
    found = _read_wh()
    if not found:
        return (False, "无法读取原神分辨率，已保留恢复记录")
    path, cw, ch = found
    if (cw, ch) == original:
        _clear_state()
        return (True, "原神分辨率已是原值，已清除恢复记录")
    if target and not all(current in (before, after) for current, before, after
                          in zip((cw, ch), original, target)):
        _clear_state()
        return (False, "")
    if _write_wh(path, original[0], original[1]):
        _clear_state()
        return (True, "已恢复原神分辨率 %dx%d（上次运行未正常收尾）" % original)
    return (False, "恢复原神分辨率失败（下次启动将重试）")


def restore_original(original, synced_wh=None):
    """任务结束后还原 sync 记录的原值。

    若注册表已不等于我们写入的值(游戏退出时自行写了别的分辨率),
    尊重游戏不再还原。返回 (是否还原, 说明)。
    """
    found = _read_wh()
    if not found:
        return (False, "无法读取原神分辨率，已保留恢复记录")
    path, cw, ch = found
    if synced_wh and (cw, ch) != (int(synced_wh[0]), int(synced_wh[1])):
        _clear_state()
        return (False, "原神分辨率已是 %dx%d（游戏自行写入），不再还原"
                % (cw, ch))
    if _write_wh(path, original[0], original[1]):
        _clear_state()
        return (True, "已还原原神分辨率 %dx%d" % original)
    return (False, "还原原神分辨率失败（下次开跑会重新同步）")
