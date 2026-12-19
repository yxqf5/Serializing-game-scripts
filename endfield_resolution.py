# -*- coding: utf-8 -*-
"""临时同步终末地的 16:9 窗口，并在队列收尾时还原。

独占全屏在切号弹出窗口或失去焦点后，MaaFramework 可能按桌面工作区
重设游戏窗口。选用小于桌面的普通窗口，避免控件重新对齐时被任务栏裁剪。
崩溃后可用 restore_pending 按原始值和写入目标恢复。
"""
import json
import os

try:
    import winreg
except ImportError:   # 非 Windows:降级为不可用
    winreg = None

from app_paths import data_dir
from recovery_state import write_json

GAME_KEY = r"Software\Hypergryph\Endfield"
# Unity ScreenManager 标准键(终末地注册表实测键名,哈希后缀固定)
W_NAME = "Screenmanager Resolution Width_h182942802"
H_NAME = "Screenmanager Resolution Height_h2627697771"
WIN_W_NAME = "Screenmanager Resolution Window Width_h2524650974"
WIN_H_NAME = "Screenmanager Resolution Window Height_h1684712807"
MODE_NAME = "Screenmanager Fullscreen mode_h3630240806"
# Unity FullScreenMode: 0=Exclusive(独占全屏) 1=FullScreenWindow 2=MaximizedWindow 3=Windowed
MODE_WINDOWED = 3
# Unity 会单独回写窗口尺寸；它不应阻止全屏模式/分辨率的恢复。
VIDEO_MODE_NAME = "video_full_screen_h1998742411"
VIDEO_W_NAME = "video_resolution_width_h583690364"
VIDEO_H_NAME = "video_resolution_height_h2517654917"
CORE_NAMES = (MODE_NAME, W_NAME, H_NAME, VIDEO_MODE_NAME, VIDEO_W_NAME, VIDEO_H_NAME)
WINDOW_NAMES = (WIN_W_NAME, WIN_H_NAME)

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
        for name in CORE_NAMES + WINDOW_NAMES:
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
    return write_json(STATE_FILE, {"original": original, "target": target or None})


def _clear_state():
    try:
        if os.path.isfile(STATE_FILE):
            os.remove(STATE_FILE)
    except Exception:
        pass


def window_size(desktop):
    """为标题栏、边框和任务栏预留空间，并保持 16:9。"""
    width, height = desktop
    for w, h in ((1920, 1080), (1600, 900), (1280, 720)):
        if w + 96 <= width and h + 96 <= height:
            return w, h
    return 1280, 720  # MaaEnd 的最小支持尺寸


def sync(w, h, game_running=False):
    """开跑前把显示模式暂改为窗口模式，客户区分辨率同步为 (w, h)。

    返回 (是否改动, 原值 dict 或 None, 说明文本)。游戏正在运行 / 找不到
    注册表 / 已是目标状态时不动(已一致时顺带清掉上次可能残留的还原记录)。
    存在上次崩溃遗留的未还原记录时,先还原再读「当前值」。
    """
    if winreg is None or os.name != "nt":
        return (False, None, "")
    if game_running:
        return (False, None, "终末地正在运行，跳过显示模式同步")
    pending = _read_state()
    if pending:
        restored, msg = restore_pending()
        if not restored and _read_state():
            return (False, None, msg or "终末地显示恢复失败，已取消同步")
    elif os.path.exists(STATE_FILE):
        return (False, None, "终末地显示恢复记录损坏，已取消同步")
    cur = _read_values()
    if not cur:
        return (False, None, "")
    wanted = {
        MODE_NAME: MODE_WINDOWED,
        W_NAME: int(w), H_NAME: int(h),
        WIN_W_NAME: int(w), WIN_H_NAME: int(h),
    }
    if any(name not in cur for name in wanted):
        return (False, None, "终末地显示设置缺少必要注册表值，已取消同步以免无法还原")
    # 终末地启动时会按自己的 video_* 设置重建窗口。同步现有字段，
    # 旧版只有 Unity 字段时沿用原路径，也避免创建无法回滚的键。
    video = {VIDEO_MODE_NAME: 0, VIDEO_W_NAME: int(w), VIDEO_H_NAME: int(h)}
    wanted.update((name, value) for name, value in video.items() if name in cur)
    if all(cur.get(name) == val for name, val in wanted.items()):
        return (False, None, "")
    original = {name: cur.get(name) for name in wanted if name in cur}
    if not _write_state(original, wanted):
        return (False, None, "无法保存终末地显示恢复记录，已取消同步")
    if not _write_values(wanted):
        current = _read_values()
        if current and any(current.get(name) != val for name, val in original.items()):
            _write_values(original)
        current = _read_values()
        if current and all(current.get(name) == val for name, val in original.items()):
            _clear_state()
        return (False, None, "终末地显示设置写入失败；已尝试恢复原值，必要时下次启动重试")
    return (True, original,
            "已把终末地暂改为 %dx%d 窗口模式（结束后自动还原），"
            "为任务栏和窗口边框留出空间" % (w, h))


def restore_original(original):
    """任务结束后还原 sync 记录的原值。

    返回 (是否还原, 说明)。全屏模式/分辨率与窗口尺寸分组核验，某组在
    运行期间发生变化时保留该组现状；其他组仍可正常恢复。
    """
    state = _read_state()
    if not state:
        _clear_state()
        return (False, "")
    saved_original, target = state
    if original:
        # 先前恢复失败可能已从记录中移除发生冲突的组，调用方手里的旧
        # original 不得把那些字段重新加入，否则重试会覆盖已保留的现状。
        saved_original.update({name: value for name, value in original.items()
                               if name in saved_original})
    return _restore_saved(saved_original, target)


def _restore_saved(original, target, pending=False):
    """按组恢复，写入前先持久化剔除冲突/已恢复组后的剩余记录。"""
    cur = _read_values()
    if not cur:
        return (False, "无法读取终末地显示设置，已保留恢复记录")
    groups = (("全屏模式/分辨率", CORE_NAMES), ("窗口尺寸", WINDOW_NAMES))
    remaining = {}
    conflicts = []
    for label, names in groups:
        saved = {name: original[name] for name in names if name in original}
        if not saved:
            continue
        # 原值也视为安全状态：一次写入中途失败后，重试面对的可以是
        # 原值与目标值混合的状态。第三种值或字段消失才属于外部变化。
        changed = [name for name in saved
                   if target and (name not in cur or
                                  cur[name] not in (saved[name], target.get(name)))]
        if changed:
            detail = "，".join("%s: %s→%s" % (
                name.split("_h")[0].replace("Screenmanager ", ""),
                target.get(name), cur.get(name, "缺失")) for name in changed)
            conflicts.append("%s在运行期间发生变化（用户或游戏），已保留当前值：%s"
                             % (label, detail))
        elif any(cur.get(name) != value for name, value in saved.items()):
            remaining.update(saved)

    conflict_msg = "；".join(conflicts)
    if not remaining:
        _clear_state()
        if conflicts:
            return (False, "终末地%s" % conflict_msg)
        return (True, "终末地显示设置已是原值，已清除恢复记录")
    remaining_target = ({name: target[name] for name in remaining if name in target}
                        if target else None)
    if remaining != original and not _write_state(remaining, remaining_target):
        return (False, "无法保存终末地剩余显示恢复记录，已取消还原并保留记录")
    written = _write_values(remaining)
    restored = _read_values()
    if restored and all(restored.get(name) == value
                        for name, value in remaining.items()):
        _clear_state()
        message = ("已还原终末地显示模式（上次运行未正常收尾）" if pending else
                   "已还原终末地显示设置（fullscreen mode=%s）"
                   % restored.get(MODE_NAME))
        if conflict_msg:
            message += "；" + conflict_msg
        return (True, message)
    # 写入可能只完成了一部分；剩余记录仍保留完整的组，以便下次继续
    # 核验原值/目标值，且已经剔除的冲突组永远不会在重试时复活。
    message = "还原终末地显示设置失败，已保留剩余恢复记录供下次重试"
    if written:
        message = "终末地显示恢复写入后未能确认，已保留剩余恢复记录供下次重试"
    if conflict_msg:
        message += "；" + conflict_msg
    return (False, message)


def restore_pending():
    """存在未还原的 sync 记录时,把注册表恢复为记录的原值(崩溃兜底)。

    由主程序启动时调用(模式同 game_resolution.restore_pending)。
    与正常收尾使用相同分组规则；发生变化的组保留现状，其他组继续恢复。
    """
    state = _read_state()
    if not state:
        return (False, "")
    original, target = state
    return _restore_saved(original, target, pending=True)
