"""Best-effort process evidence for the console-free desktop application."""
import datetime
import faulthandler
import json
import os
from pathlib import Path
import sys
import threading

_sink = None
_native_file = None  # faulthandler needs an open handle for the process lifetime.
_lock = threading.Lock()
_MAX_BYTES = 1024 * 1024


def _rotate(path):
    if path.exists() and path.stat().st_size >= _MAX_BYTES:
        os.replace(path, path.with_suffix(path.suffix + ".1"))


def record_lifecycle(event, **fields):
    """Never prevent startup/cleanup when the evidence file cannot be written."""
    if _sink is None:
        return
    try:
        row = {"time": datetime.datetime.now().isoformat(timespec="milliseconds"),
               "pid": os.getpid(), "event": str(event), **fields}
        data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
        with _lock:
            with _sink.open("ab") as stream:
                stream.write(data)
    except Exception:
        pass


def initialize_lifecycle(log_dir, *, smoke=False):
    global _sink, _native_file
    try:
        folder = Path(log_dir)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "进程生命周期.jsonl"
        _rotate(target)
        _sink = target
        record_lifecycle("process_start", smoke=bool(smoke),
                         frozen=bool(getattr(sys, "frozen", False)),
                         executable=sys.executable)
    except Exception:
        _sink = None
    if _native_file is not None:
        return
    try:
        native_path = Path(log_dir) / "原生崩溃.log"
        _rotate(native_path)
        handle = native_path.open("a", encoding="utf-8")
        handle.write("\n=== %s PID %s ===\n" % (
            datetime.datetime.now().isoformat(timespec="seconds"), os.getpid()))
        handle.flush()
        try:
            faulthandler.enable(file=handle, all_threads=True)
        except Exception:
            handle.close()
            raise
        _native_file = handle
    except Exception as exc:
        record_lifecycle("native_capture_unavailable", error=str(exc))
