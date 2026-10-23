# -*- coding: utf-8 -*-
"""终末地游戏内显示模式同步(注册表):保证自动运行时游戏窗口是 16:9 全屏。

背景(2026-10-23 排查,logs/2026-10-23.md + MaaEnd debug/go-service.log 实证):
MaaEnd 的宽高比检查器要求游戏窗口为 16:9 且不超过显示器边缘。助手开跑前
虽把桌面切到 2560x1440(16:9),但终末地按「用户上次手动游玩保存的显示模式」
启动——无边框/窗口模式会被任务栏(本机 60 物理像素)把窗口夹成 2560x1380
(宽高比 1.855),第一个任务(AccountSwitchStart)即被 stop_task 掐掉,整轮
失败(10-20/10-21/10-23 自动运行全部如此;10-22 通过是因为用户上次手动
玩用的是真全屏)。实测本机 Win11 26200 上 TaskbarAl(任务栏自动隐藏)改
注册表+广播无法即时生效,不能从任务栏侧解决,只能改游戏显示模式。

方案(模式同 game_resolution 的"切换-还原"):开跑前把 Unity ScreenManager
的显示模式暂改为独占全屏(Fullscreen mode=0)并同步分辨率到运行分辨率——
独占全屏的窗口就是完整 2560x1440,不受工作区/任务栏影响;结束后还原用户
自己的模式与数值。游戏正在运行时不写(避免被游戏退出时覆盖)。

用法:
    changed, original, msg = endfield_resolution.sync(2560, 1440, game_running=False)
    ... 任务运行 ...
    endfield_resolution.restore_original(original)
崩溃兜底:启动时调用 restore_pending()(状态文件记录原值+写入的目标值,
用户已自行改过则尊重现状只清记录)。
"""
import json
import os

try:
    import winreg
except ImportError:   # 非 Windows:降级为不可用
    winreg = None

from app_paths import data_dir

GAME_KEY = r"Software\Hypergryph\Endfield"
# Unity ScreenManager 标准键(终末地注册表实测键名,哈希后缀固定)
W_NAME = "Screenmanager Resolution Width_h182942802"
H_NAME = "Screenmanager Resolution Height_h2627697771"
WIN_W_NAME = "Screenmanager Resolution Window Width_h2524650974"
WIN_H_NAME = "Screenmanager Resolution Window Height_h1684712807"
MODE_NAME = "Screenmanager Fullscreen mode_h3630240806"
# Unity FullScreenMode: 0=Exclusive(独占全屏) 1=FullScreenWindow 2=MaximizedWindow 3=Windowed
MODE_EXCLUSIVE = 0

STATE_FILE = os.path.join(data_dir(), "endfield_resolution_state.json")


def _read_values():
    """读终末地注册表键值 {名字: int};键不存在/不可用返回 {}。"""
    if winreg is None or os.name != "nt":
        return {}
    out = {}
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAME_KEY)
    except OSError:
        return {}
    try:
        for name in (W_NAME, H_NAME, WIN_W_NAME, WIN_H_NAME, MODE_NAME):
            try:
                out[name] = int(winreg.QueryValueEx(k, name)[0])
            except OSError:
                continue
        return out
    finally:
        k.Close()


def _write_values(values):
    """把 {名字: int} 写回注册表;返回是否全部成功。"""
    if winreg is None or os.name != "nt":
        return False
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAME_KEY, 0,
                           winreg.KEY_SET_VALUE)
    except OSError:
        return False
    try:
        for name, val in values.items():
            try:
                winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(val))
            except OSError:
                return False
        return True
    finally:
        k.Close()


def _read_state():
    """→ (原值 dict, 写入的目标值 dict 或 None);无记录/损坏返回 None。"""
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        original = {str(k): int(v) for k, v in (d.get("original") or {}).items()}
        target = d.get("target")
        target = {str(k): int(v) for k, v in target.items()} if target else None
        if original:
            return (original, target)
    except Exception:
        pass
    return None


def _write_state(original, target):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"original": original, "target": target or None}, f)
    except Exception:
        pass


def _clear_state():
    try:
        if os.path.isfile(STATE_FILE):
            os.remove(STATE_FILE)
    except Exception:
        pass


def sync(w, h, game_running=False):
    """开跑前把显示模式暂改为独占全屏、分辨率同步为 (w, h)。

    返回 (是否改动, 原值 dict 或 None, 说明文本)。游戏正在运行 / 找不到
    注册表 / 已是目标状态时不动(已一致时顺带清掉上次可能残留的还原记录)。
    存在上次崩溃遗留的未还原记录时,先还原再读「当前值」。
    """
    if winreg is None or os.name != "nt":
        return (False, None, "")
    if game_running:
        return (False, None, "终末地正在运行，跳过显示模式同步")
    if _read_state():
        restore_pending()
    cur = _read_values()
    if not cur:
        return (False, None, "")
    wanted = {
        MODE_NAME: MODE_EXCLUSIVE,
        W_NAME: int(w), H_NAME: int(h),
        WIN_W_NAME: int(w), WIN_H_NAME: int(h),
    }
    if all(cur.get(name) == val for name, val in wanted.items()):
        _clear_state()
        return (False, None, "")
    original = {name: cur.get(name) for name in wanted if name in cur}
    if not _write_values(wanted):
        return (False, None, "")
    _write_state(original, wanted)
    return (True, original,
            "已把终末地显示模式暂改为独占全屏 %dx%d（结束后自动还原），"
            "避免无边框/窗口被任务栏夹成非 16:9" % (w, h))


def restore_original(original):
    """任务结束后还原 sync 记录的原值。

    返回 (是否还原, 说明)。注册表当前值已不等于我们写入的目标值
    (用户手动改过/游戏自行写过)时尊重现状,不再还原。
    """
    state = _read_state()
    if not state:
        _clear_state()
        return (False, "")
    saved_original, target = state
    if original:
        saved_original = {**saved_original, **original}
    cur = _read_values()
    if not cur:
        _clear_state()
        return (False, "")
    # 只在注册表仍停留在我们写入的目标值时还原;用户改过则尊重现状
    if target and any(name in cur and cur[name] != val
                      for name, val in target.items()):
        _clear_state()
        return (False, "终末地显示设置已是用户手动修改过的值，不再还原")
    if _write_values(saved_original):
        _clear_state()
        mode = saved_original.get(MODE_NAME)
        return (True, "已还原终末地显示模式（fullscreen mode=%s）" % mode)
    return (False, "还原终末地显示模式失败（下次开跑会重新同步）")


def restore_pending():
    """存在未还原的 sync 记录时,把注册表恢复为记录的原值(崩溃兜底)。

    由主程序启动时调用(模式同 game_resolution.restore_pending)。
    注册表当前值已不等于写入的目标值时尊重现状、只清记录。
    """
    state = _read_state()
    if not state:
        return (False, "")
    original, target = state
    cur = _read_values()
    if not cur:
        _clear_state()
        return (False, "")
    if target and any(name in cur and cur[name] != val
                      for name, val in target.items()):
        _clear_state()
        return (False, "")
    if _write_values(original):
        _clear_state()
        return (True, "已还原终末地显示模式（上次运行未正常收尾）")
    return (False, "还原终末地显示模式失败（下次启动将重试）")
