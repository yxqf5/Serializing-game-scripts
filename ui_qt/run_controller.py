# -*- coding: utf-8 -*-
"""运行链路控制器:Runner/preflight 守护线程 + 队列→Qt 信号。

移植自 tkinter 版:start_run(2755)/_finish_preflight(2780)/stop_run(2828)/
_apply_run_event(2843)/_drain_log(3059)/_save_run_log(3116)。
工作线程只 put 队列,不碰任何 QWidget;队列协议见 PORTING.md 附录 B。
"""
import datetime
import os
import queue
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

import log_saver
import notify_core
import power_ctrl
import preflight
import runner_core
import run_stats
import display_ctrl
import endfield_resolution
import game_resolution
from ui_qt.core_glue import DAILY_STATE_FILE, LOG_DIR, refresh_pattern_fields

# 自动保存/导出用的完整日志缓冲上限(界面显示另受 LogStore 1 万行限制)
RUN_LOG_BUFFER_MAX = 50000

# 任务结束后多久无键鼠输入就主动关闭显示器(挂机过夜场景防屏幕整夜常亮)
POST_RUN_BLANK_IDLE_SEC = 300


def build_display_release_message(idle, blanked, timeout=None,
                                  blank_after_sec=POST_RUN_BLANK_IDLE_SEC):
    """任务结束时的屏幕电源日志文案(纯函数,便于测试)。

    idle:距上次键鼠输入的秒数(None=未知);blanked:是否已主动熄屏;
    timeout:电源计划熄屏超时秒数(0=从不,None=未知)。
    返回 (日志行, 级别或None)。
    """
    if blanked:
        return ("任务结束：屏幕常亮已解除；已无操作 %d 分钟，已主动熄屏（动鼠标即亮）"
                % (blank_after_sec // 60)), None
    if timeout == 0:
        return ("任务结束：屏幕常亮已解除；熄屏条件未满足：电源计划设为"
                "「从不关闭显示器」，屏幕不会自动熄灭"), "warn"
    if timeout:
        extra = "系统将在无操作约 %d 分钟后自动熄屏" % max(1, round(timeout / 60))
    else:
        extra = "系统将按电源计划自动熄屏"
    idle_txt = ("刚检测到操作（闲置 %d 秒）" % int(idle)
                if isinstance(idle, (int, float)) else "熄屏条件未满足")
    return ("任务结束：屏幕常亮已解除；%s，未主动熄屏；%s" % (idle_txt, extra)), None


class RunController(QObject):
    log_lines = Signal(list)                  # list[(text, level|None)] 批量
    run_event = Signal(dict)                  # 与旧 ui_queue "run_event" 的 event 字典一致
    preflight_done = Signal(int, list, list)  # token, active, issues
    state_changed = Signal(dict)              # run_state 快照
    finished = Signal()                       # Runner 结束(__DONE__)

    def __init__(self, settings: dict):
        super().__init__()
        self.settings = settings
        self.log_queue = queue.Queue()
        self.ui_queue = queue.Queue()
        self.stop_event = threading.Event()
        self._run_thread = None
        self._preflight_thread = None
        self._preflight_token = 0
        self._preflight_busy = False
        self.run_state = {
            "state": "idle", "index": 0, "total": 0,
            "name": "", "message": "就绪", "result": None,
            "parallel_names": [],
        }
        # 本轮运行开始时间(自动保存日志用)/每个游戏的执行结果 [(name, result)]
        self._run_started_at = None
        self._run_tasks = []
        # 保存专用缓冲:md 日志取自这里而非界面 LogStore(后者 1 万行上限
        # 会静默丢最旧行),运行中「清空日志」也不影响已记录的内容
        self._run_log_buffer = []     # [(text, level), ...]
        self._run_log_dropped = 0     # 缓冲超限被丢弃的行数
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._drain)
        self._timer.start()

    # ---- 对外状态 ----
    @property
    def running(self) -> bool:
        return self.run_state.get("state") in ("running", "stopping")

    @property
    def preflight_busy(self) -> bool:
        return self._preflight_busy

    @property
    def run_started_at(self):
        """本轮运行开始时间(datetime 或 None),主窗口计时显示用。"""
        return self._run_started_at

    def _snapshot(self) -> dict:
        return dict(self.run_state)

    # ---- 运行前检查(移植 start_run 前半段) ----
    def start(self, plugins: list) -> None:
        """校验有 enabled 插件 → 守护线程跑 preflight → ui_queue 回投结果。"""
        if self.running or self._preflight_busy:
            return
        active = [p for p in plugins if p.get("enabled", True)]
        if not active:
            return  # 无启用插件:由主窗口负责提示,这里不启动
        self._preflight_token += 1   # token 自增,过期结果直接丢弃
        token = self._preflight_token
        self._preflight_busy = True
        self.run_state.update(state="preflight", message="正在运行前检查")
        self.state_changed.emit(self._snapshot())

        def worker():
            try:
                issues = preflight.check_plugins(
                    active, running_names=runner_core.snapshot_running_processes())
            except Exception as e:
                issues = [{"level": "error", "plugin_name": "",
                           "message": "运行前检查失败：%s" % e}]
            self.ui_queue.put(("preflight", token, active, issues))

        self._preflight_thread = threading.Thread(target=worker, daemon=True)
        self._preflight_thread.start()

    def cancel_preflight(self) -> None:
        """放弃本次启动:token 自增使在途结果过期,状态复原为「就绪」。"""
        self._preflight_token += 1
        if self._preflight_busy:
            self._preflight_busy = False
            self.run_state.update(
                state="idle", index=0, total=0, name="",
                message="就绪", result=None, parallel_names=[])
            self.state_changed.emit(self._snapshot())

    # ---- 真正开跑(移植 _finish_preflight 后半段) ----
    def begin_run(self, active: list) -> None:
        """用户确认后开跑。清 log_queue/log_store 的语义由主窗口负责。"""
        self._preflight_busy = False
        self.stop_event.clear()
        self._run_started_at = datetime.datetime.now()
        self._run_tasks = []
        self._run_log_buffer = []
        self._run_log_dropped = 0
        self.run_state = {
            "state": "running", "index": 0, "total": len(active),
            "name": "", "message": "正在启动任务队列", "result": None,
            "parallel_names": [],
        }
        self.state_changed.emit(self._snapshot())
        # 运行期间阻止系统空闲睡眠(脚本跑一半被睡眠打断基本等于报废);
        # 与定时等待的防睡眠共用 power_ctrl 计数器,可安全叠加。
        # 注意须在主线程调用(SetThreadExecutionState 线程相关)。
        power_ctrl.hold_awake()
        # 运行期间保持显示器常亮(脚本要截屏;MAA/MuMu 这类 ADB 任务长时间
        # 无键鼠输入,电源计划可能按空闲超时把屏幕关掉,统一由这里兜住)。
        power_ctrl.hold_display()
        self._enqueue_log("运行期间保持屏幕常亮（脚本需要截屏）；任务结束后若无人操作，"
                          "约 %d 分钟内会自动熄屏" % (POST_RUN_BLANK_IDLE_SEC // 60))

        def worker():
            # 运行时分辨率(适配只支持 16:9 的开源脚本):开跑前切换,
            # 结束/停止/异常都经 finally 恢复;崩溃兜底由状态文件+下次启动恢复。
            # 整个函数体纳入 try/finally:任何异常都保证入队 __DONE__,
            # 否则主窗口会永久停在「运行中」且防睡眠不归还。
            self._display_switched = False
            self._game_res_original = None
            self._game_res_synced = None
            self._endfield_original = None
            try:
                target = display_ctrl.parse_target(self.settings.get("run_resolution", "off"))
                if target:
                    ok, msg = display_ctrl.apply_for_run(*target)
                    if ok:
                        self._display_switched = True
                        self._enqueue_log(msg)
                    elif msg.startswith("当前已是"):
                        self._enqueue_log(msg)   # 已在目标分辨率:正常情形,不算警告
                    else:
                        self._enqueue_log("[警告] %s(脚本可能无法运行)" % msg, level="warn")
                    # 原神自己的全屏分辨率存在注册表里,若存的是非 16:9(如原生
                    # 2560x1600),游戏启动时会把桌面顶回去导致 BetterGI 拒跑;
                    # 开跑前暂改为运行分辨率,结束后还原原值(手动玩不受影响)。
                    running = runner_core.snapshot_running_processes()
                    changed, original, gmsg = game_resolution.sync(
                        target[0], target[1],
                        game_running=bool({"yuanshen.exe", "genshinimpact.exe"} & running))
                    if gmsg:
                        self._enqueue_log(gmsg)
                    if changed:
                        self._game_res_original = original
                        self._game_res_synced = tuple(target)
                # 终末地:MaaEnd 的宽高比检查要求游戏窗口 16:9——无边框/
                # 窗口模式会被任务栏夹成 2560x1380(非 16:9),第一个任务即被
                # 掐停(2026-10-23 排查实证)。开跑前暂改独占全屏,结束后还原
                if any(p.get("preset_game_id") == "endfield" for p in active):
                    ef_w, ef_h = target if target else (2560, 1440)
                    _ef_changed, ef_original, ef_msg = endfield_resolution.sync(
                        ef_w, ef_h,
                        game_running=bool(
                            {"endfield.exe"} & runner_core.snapshot_running_processes()))
                    if ef_msg:
                        self._enqueue_log(ef_msg)
                    if _ef_changed:
                        self._endfield_original = ef_original
                # 开跑前从磁盘同步插件的日志关键词/兜底字段:外部或手动
                # 修改插件 json 后无需重启助手即可生效
                refresh_pattern_fields(active)
                # 单轮总时长上限：设置值优先，否则按日志统计的正常完整运行
                # 平均耗时给出（run_stats），0 = 不限制
                queue_cap = run_stats.resolve_queue_timeout_min(
                    self.settings, LOG_DIR)
                # 各游戏的单任务超时预算：按日志里各自的成功耗时统计给出，
                # 单个游戏卡住时按自己的上限提前收尾，不拖到整轮总上限
                task_budgets = run_stats.resolve_task_budgets(
                    LOG_DIR, [p.get("name") for p in active])
                runner = runner_core.Runner(self._enqueue_log, self.stop_event,
                                            self._enqueue_run_event,
                                            daily_state_file=DAILY_STATE_FILE,
                                            queue_timeout_min=queue_cap,
                                            task_budgets=task_budgets)
                try:
                    runner.run_all(active)
                except Exception as e:
                    self._enqueue_log("发生错误：%s" % e, level="error")
            except Exception as e:
                self._enqueue_log("发生错误：%s" % e, level="error")
            finally:
                if self._display_switched:
                    self._display_switched = False
                    done, msg = display_ctrl.restore_if_needed()
                    self._enqueue_log(msg if done else "[警告] %s" % msg,
                                      level=None if done else "warn")
                orig = getattr(self, "_game_res_original", None)
                if orig:
                    self._game_res_original = None
                    done, rmsg = game_resolution.restore_original(
                        orig, synced_wh=getattr(self, "_game_res_synced", None))
                    self._game_res_synced = None
                    if rmsg:
                        self._enqueue_log(rmsg if done else "[警告] %s" % rmsg,
                                          level=None if done else "warn")
                ef_orig = getattr(self, "_endfield_original", None)
                if ef_orig:
                    self._endfield_original = None
                    done, emsg = endfield_resolution.restore_original(ef_orig)
                    if emsg:
                        self._enqueue_log(emsg if done else "[警告] %s" % emsg,
                                          level=None if done else "warn")
                self.log_queue.put(("__DONE__", None, None))

        self._run_thread = threading.Thread(target=worker, daemon=True)
        self._run_thread.start()

    # ---- 停止(移植 stop_run) ----
    def stop(self) -> None:
        if not self.running or self.run_state.get("state") == "stopping":
            return
        self.stop_event.set()
        self.run_state["state"] = "stopping"
        self.run_state["message"] = "正在结束当前等待…"
        self.state_changed.emit(self._snapshot())
        self._enqueue_log("已请求停止，正在结束当前等待…", level="warn")

    def shutdown_save(self) -> None:
        """确认退出助手时的收尾:标记停止并落盘本轮已产生的日志。

        正常路径的日志保存随 __DONE__ 在 _finish_run 里执行;用户在任务
        运行中确认退出时进程即将结束,不会再有收尾排水周期——不在这里
        保存的话,本轮已跑任务的 md 记录全部丢失(恰恰是排障最需要的
        日志)。stop_event 置位让运行线程尽快走停止分支收尾进程。
        """
        if not self.stop_event.is_set():
            self.stop_event.set()
        if self.run_state.get("state") in ("running", "stopping", "preflight"):
            self.run_state.update(
                result=self.run_state.get("result") or "stopped",
                state="finished", message="助手已退出，本轮任务已停止")
        self.save_run_log()

    # ---- 队列回调(工作线程调用,只 put) ----
    def _enqueue_log(self, msg, level=None):
        self.log_queue.put(("line", msg, level))

    def _enqueue_run_event(self, event):
        self.ui_queue.put(("run_event", event))

    # ---- 运行事件 → run_state(移植 _apply_run_event 全部 kind) ----
    def _apply_run_event(self, event):
        kind = event.get("type")
        active_state = "stopping" if self.stop_event.is_set() else "running"
        parallel_names = self.run_state.setdefault("parallel_names", [])
        if kind == "queue_started":
            n_parallel = int(event.get("parallel_total", 0) or 0)
            self.run_state.update(state=active_state, total=event.get("total", 0),
                                  index=0, parallel_names=[],
                                  message=("任务队列已开始（并行 %d 个）" % n_parallel)
                                  if n_parallel else "任务队列已开始")
        elif kind == "task_started" and event.get("parallel"):
            name = event.get("name", "")
            if name and name not in parallel_names:
                parallel_names.append(name)
            self.run_state.update(state=active_state,
                                  message="并行任务「%s」启动" % name)
        elif kind == "task_finished" and event.get("parallel"):
            name = event.get("name", "")
            if name in parallel_names:
                parallel_names.remove(name)
            result = event.get("result", "")
            stored = result
            if stored == "completed":
                stored = event.get("task_status") or stored
            self._run_tasks.append((name, stored, event.get("rewards")))
            labels = {"completed": "已完成", "skipped": "已跳过",
                      "failed": "启动失败", "stopped": "已停止"}
            self.run_state.update(state=active_state,
                                  message="并行任务「%s」%s" % (name, labels.get(result, "已结束")))
        elif kind == "task_started":
            self.run_state.update(state=active_state, index=event.get("index", 0),
                                  total=event.get("total", 0), name=event.get("name", ""),
                                  message="正在检查配置")
        elif kind == "stage_changed":
            if event.get("parallel"):
                return  # 并行任务不占据运行栏标题位
            self.run_state.update(state=active_state, index=event.get("index", 0),
                                  total=event.get("total", 0), name=event.get("name", ""),
                                  message=event.get("message", "运行中"))
        elif kind == "task_finished":
            labels = {"completed": "已完成", "skipped": "已跳过",
                      "failed": "启动失败", "stopped": "已停止"}
            # md 日志摘要用关键词判定结果（task_status）而非脚本是否跑完
            # （result），否则「脚本正常跑完但每日未完成」会在摘要里显示 ✅。
            stored = event.get("result", "")
            if stored == "completed":
                stored = event.get("task_status") or stored
            self._run_tasks.append((event.get("name", ""), stored, event.get("rewards")))
            self.run_state.update(index=event.get("index", 0), total=event.get("total", 0),
                                  name=event.get("name", ""),
                                  message=labels.get(event.get("result"), "已结束"))
        elif kind == "queue_finished":
            result = event.get("result", "completed")
            self.run_state.update(state="finished", result=result,
                                  index=int(self.run_state.get("total", 0) or 0),
                                  parallel_names=[],
                                  message={
                                      "stopped": "用户已停止本轮任务",
                                      "timeout": "已达总时长上限，本轮任务被强制结束",
                                  }.get(result, "全部任务执行完成"))
        else:
            return
        self.run_event.emit(event)
        self.state_changed.emit(self._snapshot())

    # ---- 33ms 排水(移植 _drain_log 节奏:12ms ui 时间片 / 1000 行 / 20ms) ----
    def _drain(self) -> None:
        start = time.perf_counter()
        # ui_queue:preflight 结果与运行事件
        try:
            for _ in range(100):
                item = self.ui_queue.get_nowait()
                kind = item[0]
                if kind == "preflight":
                    token, active, issues = item[1], item[2], item[3]
                    # token 比对:过期结果直接丢弃(旧 _finish_preflight 语义)
                    if token == self._preflight_token and self._preflight_busy:
                        self.preflight_done.emit(token, active, issues)
                elif kind == "run_event":
                    self._apply_run_event(item[1])
                if (time.perf_counter() - start) >= 0.012:
                    break
        except queue.Empty:
            pass

        # log_queue:攒批(≤1000 行或 20ms)
        lines = []
        done = False
        try:
            while len(lines) < 1000 and (time.perf_counter() - start) < 0.020:
                item = self.log_queue.get_nowait()
                kind = item[0]
                if kind == "__DONE__":
                    done = True
                elif len(item) >= 3:
                    lines.append((str(item[1]).rstrip("\r\n"), item[2]))
                else:
                    lines.append((str(item[1]).rstrip("\r\n"), None))
        except queue.Empty:
            pass

        if lines:
            # 保存专用缓冲同步记录(超上限丢最旧,统计丢弃行数)
            self._run_log_buffer.extend(lines)
            excess = len(self._run_log_buffer) - RUN_LOG_BUFFER_MAX
            if excess > 0:
                del self._run_log_buffer[:excess]
                self._run_log_dropped += excess
            self.log_lines.emit(lines)

        if done:
            self._finish_run()

        pending = not self.log_queue.empty() or not self.ui_queue.empty()
        # 33ms 节奏足够流畅;空闲时降到 80ms 省电,吞吐靠单次 1000 行补偿
        interval = 33 if (pending or self._preflight_busy) else 80
        self._timer.setInterval(interval)

    def _finish_run(self) -> None:
        """__DONE__ 到达:结束运行、自动保存 md、发 finished。"""
        if self.run_state.get("state") not in ("finished",):
            self.run_state.update(state="finished", message="本轮任务已结束")
        power_ctrl.release_awake()    # 归还 begin_run 的防睡眠(计数器可叠加,安全)
        power_ctrl.release_display()  # 归还显示器常亮
        # 挂机过夜场景:任务结束后长时间无人操作 → 主动关屏。电源计划的空闲
        # 关屏可能被模拟器等残留进程顶住(实测 MuMu 残留会让屏幕整夜常亮),
        # 这里广播 SC_MONITORPOWER 不依赖空闲超时;人在电脑前(idle 小)不关。
        idle = power_ctrl.input_idle_seconds()
        blanked = False
        if isinstance(idle, (int, float)) and idle >= POST_RUN_BLANK_IDLE_SEC:
            blanked = bool(power_ctrl.turn_display_off())
        timeout = power_ctrl.video_idle_timeout_sec()
        line, level = build_display_release_message(idle, blanked, timeout)
        # 先写入保存专用缓冲(save_run_log 从这里取 md 内容),再入界面队列——
        # 直接 _enqueue_log 要等下个排水周期才进缓冲,会漏出 md(09-15 实测)
        self._run_log_buffer.append((line, level))
        self._enqueue_log(line, level)
        # 邮件通知须在 save_run_log 之前：那之后 _run_started_at 被置空；
        # 异步发送，失败只写日志，不影响收尾流程
        notify_core.notify_run_finished(
            self.settings, self._run_tasks, self.run_state.get("result"),
            self._run_started_at, log=self._enqueue_log)
        self.save_run_log()
        self.state_changed.emit(self._snapshot())
        self.finished.emit()

    # ---- 日志自动保存(移植 _save_run_log) ----
    def save_run_log(self) -> None:
        """本轮运行结束后追加保存到今天的 md 文件,并按保留策略清理过期文件。"""
        if self._run_started_at is None:
            return
        try:
            lines = [text for text, _ in self._run_log_buffer]
            if self._run_log_dropped:
                lines.insert(0, "⚠ 本次运行日志共约 %d 行，超过保留上限，较早的 %d 行已省略。"
                             % (self._run_log_dropped + len(lines), self._run_log_dropped))
            result = self.run_state.get("result") or "completed"
            if result == "completed" and self._run_tasks and any(
                    r != "completed" for _, r, *_ in self._run_tasks):
                result = "partial"   # md 标题不再把有未完成的一轮标成「全部完成」
            end_dt = datetime.datetime.now()
            record_no = log_saver.today_record_count(LOG_DIR, now=end_dt) + 1
            record = log_saver.build_run_markdown(
                record_no, self._run_started_at, end_dt, result, self._run_tasks, lines)
            path, _ = log_saver.append_run_record(LOG_DIR, record, now=end_dt)
            removed = log_saver.cleanup_old_logs(
                LOG_DIR, log_saver.retention_days(self.settings.get("log_retention", "month")))
            self._enqueue_log("日志已自动保存：%s（今天第 %d 次运行%s）" % (
                os.path.basename(path), record_no,
                "，已清理 %d 个过期文件" % removed if removed else ""))
        except Exception as e:
            self._enqueue_log("自动保存日志失败：%s" % e, level="error")
        finally:
            self._run_started_at = None
