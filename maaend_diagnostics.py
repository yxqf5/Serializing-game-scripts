"""Keep bounded, local-only evidence before MaaEnd clears its next run's logs.

No game configuration is copied and no network operations are performed. Text is
filtered by the run start time, read line by line, and keeps its most recent tail.
The total uncompressed archive content is limited to 32 MiB.
"""
from collections import deque
import datetime as dt
import heapq
import json
import os
from pathlib import Path
import re
import tempfile
import uuid
import zipfile


TEXT_LIMIT = 4 * 1024 * 1024
SCREENSHOT_LIMIT = 8 * 1024 * 1024
TOTAL_LIMIT = 32 * 1024 * 1024
SUMMARY_LIMIT = 64 * 1024
LINE_LIMIT = 256 * 1024
OWN_ARCHIVE_RE = re.compile(r"maaend-failure-\d{8}T\d{12}Z-[0-9a-f]{12}\.zip")
APP_LOG_RE = re.compile(r"20\d{2}-\d{2}-\d{2}(?:-\d+)?\.log")
MAAFW_LOG_RE = re.compile(r"maafw(?:\.bak\..+)?\.log")
PREFIX_TIME_RE = re.compile(rb"^\[?(\d{4}-\d{2}-\d{2})[ T\]]\[?(\d{2}:\d{2}:\d{2}(?:\.\d+)?)")
JSON_TIME_RE = re.compile(rb'"time"\s*:\s*"([^"\r\n]+)"')
MAAFW_EVIDENCE_RE = re.compile(
    rb"Tasker\.Task\.|Node\.(?:PipelineNode|Action|Recognition)\.Failed|"
    rb"Resolution changed|raw\.(?:cols|rows)|image_raw_(?:width|height)|"
    rb"image_target_(?:long|short)_side|new_window_[xywh]|"
    rb"(?:aspect.?ratio|resolution).*(?:failed|passed)|"
    rb"GetClientRect|client_(?:width|height)|window_(?:width|height)", re.I)


def _utc(timestamp):
    return dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).isoformat()


def _line_time(line):
    match = PREFIX_TIME_RE.search(line[:96])
    if match:
        value = (match[1] + b" " + match[2]).decode("ascii")
    else:
        match = JSON_TIME_RE.search(line)
        if not match:
            return None
        value = match[1].decode("ascii", "replace")
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        return None


def _fresh_files(directory, started, predicate):
    if not directory.is_dir():
        return []
    found = []
    for path in directory.iterdir():
        if not predicate(path.name) or path.is_symlink():
            continue
        try:
            # Reject reparse links pointing out of the requested source directory.
            if path.resolve().parent != directory.resolve() or not path.is_file():
                continue
            stat = path.stat()
            if stat.st_mtime >= started:
                found.append((path, stat))
        except OSError:
            continue
    return sorted(found, key=lambda item: (item[1].st_mtime, item[0].name))


def _run_lines(path, started, evidence_only):
    in_run = False
    with path.open("rb") as handle:
        while True:
            line = handle.readline(LINE_LIMIT + 1)
            if not line:
                break
            if len(line) > LINE_LIMIT:
                # Even a malformed or giant pipeline/config line stays bounded.
                while not line.endswith(b"\n"):
                    tail = handle.readline(LINE_LIMIT + 1)
                    if not tail:
                        break
                    if tail.endswith(b"\n"):
                        break
                line = line[:LINE_LIMIT - 1] + b"\n"
            timestamp = _line_time(line)
            if timestamp is not None:
                in_run = timestamp >= started
            if in_run and (not evidence_only or MAAFW_EVIDENCE_RE.search(line)):
                yield line


def _text_tail(sources, started, limit, evidence_only=False):
    # Recognition retries can fill megabytes in seconds. Keep task lifecycle
    # evidence in an independent allowance so the first account's completion
    # cannot be displaced by the second account's transient recognition noise.
    lifecycle_limit = min(1024 * 1024, limit // 4) if evidence_only else 0
    noise_limit = limit - lifecycle_limit
    lifecycle = deque()
    noise = deque()
    lifecycle_size = noise_size = 0
    sequence = 0
    for path, _stat in sources:
        first = True
        for line in _run_lines(path, started, evidence_only):
            priority = evidence_only and b"Tasker.Task." in line
            if evidence_only and first:
                line = b"\n--- " + path.name.encode("utf-8") + b" ---\n" + line
            first = False
            allowance = lifecycle_limit if priority else noise_limit
            if allowance <= 0:
                continue
            line = line[:allowance]
            sequence += 1
            if priority:
                lifecycle.append((sequence, line))
                lifecycle_size += len(line)
                while lifecycle_size > lifecycle_limit:
                    lifecycle_size -= len(lifecycle.popleft()[1])
            else:
                noise.append((sequence, line))
                noise_size += len(line)
                while noise_size > noise_limit:
                    noise_size -= len(noise.popleft()[1])
    # Each queue is ordered already; merge without making another list of all
    # events, preserving their original scan order in the exported text.
    return b"".join(line for _sequence, line in heapq.merge(lifecycle, noise))


def _prune_owned(output):
    archives = []
    for path in output.iterdir():
        if OWN_ARCHIVE_RE.fullmatch(path.name) and path.is_file() and not path.is_symlink():
            try:
                archives.append((path.stat().st_mtime_ns, path.name, path))
            except OSError:
                pass
    for _mtime, _name, path in sorted(archives, reverse=True)[5:]:
        try:
            path.unlink()
        except OSError:
            pass


def save_failure_bundle(debug_dir, output_dir, started_at, summary):
    """Return an absolute local ZIP path, or None on any collection/write error.

    started_at accepts epoch seconds or a datetime. Only fresh, directly selected
    logs and at most three fresh on_error images are copied. Existing unrelated
    archives and every source file remain untouched.
    """
    temporary = None
    try:
        started = (started_at.timestamp() if isinstance(started_at, dt.datetime)
                   else float(started_at))
        root = Path(debug_dir).resolve()
        if not root.is_dir():
            return None
        output = Path(output_dir).resolve()
        output.mkdir(parents=True, exist_ok=True)
        now = dt.datetime.now(dt.timezone.utc)
        manifest = {"created_at": now.isoformat(), "started_at": _utc(started), "files": []}
        app = _fresh_files(root, started, lambda name: bool(APP_LOG_RE.fullmatch(name)))[-1:]
        go = _fresh_files(root, started, lambda name: name == "go-service.log")
        mxu = _fresh_files(root, started, lambda name: name == "mxu-tauri.log")
        maafw = _fresh_files(root, started, lambda name: bool(MAAFW_LOG_RE.fullmatch(name)))
        sources = [("app/" + app[0][0].name, app, False)] if app else []
        sources += [("go-service.log", go, False), ("mxu-tauri.log", mxu, False),
                    ("maafw-key-events.log", maafw, True)]
        # Reserve space for metadata so logs/images can never consume the total
        # allowance and make the resulting archive exceed its promised size.
        reserve = min(128 * 1024, TOTAL_LIMIT // 2)
        remaining = TOTAL_LIMIT - reserve
        with tempfile.NamedTemporaryFile(dir=output, prefix=".maaend-failure-",
                                         suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            note = str(summary).encode("utf-8", "replace")[:min(SUMMARY_LIMIT, remaining)]
            archive.writestr("summary.txt", note)
            remaining -= len(note)
            for name, selected, evidence_only in sources:
                if not selected or remaining <= 0:
                    continue
                content = _text_tail(selected, started, min(TEXT_LIMIT, remaining), evidence_only)
                archive.writestr(name, content)
                remaining -= len(content)
                manifest["files"].extend({"name": path.name, "modified_at": _utc(stat.st_mtime)}
                                         for path, stat in selected)
            errors = root / "on_error"
            images = []
            if errors.is_dir() and not errors.is_symlink() and errors.resolve().parent == root:
                images = _fresh_files(errors, started, lambda name:
                                      Path(name).suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp"))
            # Preserve the first failure screen as well as the final state. An
            # oversized early image must not crowd out usable later evidence.
            images = [(path, stat) for path, stat in images if stat.st_size <= SCREENSHOT_LIMIT]
            selected_images = images[:1] + list(reversed(images[-2:]))
            added = 0
            seen = set()
            for path, stat in selected_images:
                if added >= 3:
                    break
                if path in seen:
                    continue
                seen.add(path)
                if stat.st_size > min(SCREENSHOT_LIMIT, remaining):
                    continue
                with path.open("rb") as source, archive.open("on_error/" + path.name, "w") as entry:
                    left = stat.st_size
                    while left:
                        block = source.read(min(64 * 1024, left))
                        if not block:
                            raise OSError("Screenshot changed while collecting diagnostics")
                        entry.write(block)
                        left -= len(block)
                remaining -= stat.st_size
                added += 1
                manifest["files"].append({"name": "on_error/" + path.name,
                                           "modified_at": _utc(stat.st_mtime)})
            metadata = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            if len(metadata) > reserve:
                raise OSError("Diagnostic manifest exceeds its byte allowance")
            archive.writestr("manifest.json", metadata)
        with temporary.open("rb+") as handle:
            os.fsync(handle.fileno())
        name = "maaend-failure-%s-%s.zip" % (now.strftime("%Y%m%dT%H%M%S%fZ"), uuid.uuid4().hex[:12])
        final = output / name
        os.replace(temporary, final)
        temporary = None
        try:
            _prune_owned(output)
        except OSError:
            pass
        return str(final)
    except Exception:
        return None
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass
