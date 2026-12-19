"""当前 Windows 用户的交互式登录任务。仅在应用设置时修改。"""
import os
import sys
from pathlib import Path

MARK = "GameAssistantQt.Login.v1"
ARG = "--login-startup"


def _target():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    return Path(__file__).resolve().parent / "一键长草助手Qt" / "一键长草助手Qt.exe"


def _connect():
    from win32com.client.dynamic import Dispatch
    import win32api
    import win32security
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    user = win32security.ConvertSidToStringSid(sid)
    service = Dispatch("Schedule.Service")
    service.Connect()
    return service, service.GetFolder("\\"), user, "GameAssistantQt-Login-" + user


def _existing(folder, name):
    import pywintypes
    try:
        task = folder.GetTask(name)
    except pywintypes.com_error as exc:
        code = exc.excepinfo[5] if exc.excepinfo else exc.hresult
        if code == -2147024894:  # ERROR_FILE_NOT_FOUND
            return None
        raise
    if task.Definition.RegistrationInfo.Source != MARK:
        raise RuntimeError("存在同名的其他计划任务，未改动它。")
    return task


def _definition(service, user, exe):
    task = service.NewTask(0)
    task.RegistrationInfo.Source = MARK
    task.RegistrationInfo.Description = "登录 Windows 后将一键长草助手启动到托盘"
    principal = task.Principal
    principal.UserId = user
    principal.LogonType = 3  # 仅使用已登录用户的交互式会话
    principal.RunLevel = 1  # 与安装程序的管理员清单一致
    settings = task.Settings
    settings.DisallowStartIfOnBatteries = False
    settings.StopIfGoingOnBatteries = False
    settings.ExecutionTimeLimit = "PT0S"
    settings.MultipleInstances = 2
    trigger = task.Triggers.Create(9)
    trigger.UserId = user
    trigger.Delay = "PT10S"
    action = task.Actions.Create(0)
    action.Path = str(exe)
    action.WorkingDirectory = str(exe.parent)
    action.Arguments = ARG
    return task


def enabled():
    _, folder, user, name = _connect()
    task = _existing(folder, name)
    if task is None or not task.Enabled:
        return False
    d = task.Definition
    return (d.Actions.Count == 1 and d.Triggers.Count == 1
            and d.Triggers.Item(1).Type == 9 and d.Triggers.Item(1).Enabled
            and d.Actions.Item(1).Type == 0 and d.Actions.Item(1).Arguments == ARG
            and os.path.normcase(d.Actions.Item(1).Path) == os.path.normcase(str(_target())))


def apply(value):
    service, folder, user, name = _connect()
    old = _existing(folder, name)
    if value:
        exe = _target()
        if not exe.is_file():
            raise RuntimeError("未找到助手安装程序。")
        definition = _definition(service, user, exe)
        folder.RegisterTaskDefinition(name, definition, 4 if old else 2, user, None, 3)
    elif old:
        folder.DeleteTask(name, 0)
