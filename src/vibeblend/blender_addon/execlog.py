"""Exec log: one JSON line per code run (exec and inspect), kept for 14 days.

Stdlib only (no bpy), so it is testable in plain Python. Off with VIBEBLEND_LOG=0. A log that cannot be written never
breaks a call: the first failure comes back as a note, later ones are silent.
"""
import datetime
import glob
import json
import os
import time

try:
    from . import guard
except ImportError:                      # loaded by path (tests): the sibling file is the same module
    import importlib.util
    _spec = importlib.util.spec_from_file_location("vb_execlog_guard", os.path.join(os.path.dirname(
        os.path.abspath(__file__)), "guard.py"))
    guard = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(guard)

KEEP_DAYS = 14
MAX_CODE = 20000

_state = {"warned": False, "swept": None}


def log_dir():
    """VIBEBLEND_LOG_DIR, else %LOCALAPPDATA%/vibeblend/logs on Windows, else ~/.local/state/vibeblend/logs."""
    return guard.logs_folder()


def _sweep(folder):
    limit = time.time() - KEEP_DAYS * 86400
    for p in glob.glob(os.path.join(folder, "exec-*.jsonl")):
        try:
            if os.path.getmtime(p) < limit:
                os.remove(p)
        except OSError:
            pass


def write(cmd, code, ok, ms, tier, refused):
    """Append one entry. None when written or off; a note the first time writing fails in this process."""
    if not guard.log_enabled():
        return None
    now = datetime.datetime.now().astimezone()
    code = code or ""
    if len(code) > MAX_CODE:
        mark = "\n[truncated, %d chars]" % len(code)
        code = code[:MAX_CODE - len(mark)] + mark
    row = {"t": now.isoformat(timespec="milliseconds"), "tier": tier, "cmd": cmd, "code": code,
           "ok": bool(ok), "ms": round(ms, 1), "refused": list(refused or [])}
    # one line: U+2028/2029 escaped (line splitters), lone surrogates written as \udXXX text instead of failing
    line = json.dumps(row, ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    data = (line + "\n").encode("utf-8", "backslashreplace")
    try:
        with guard.trusted():                     # the log folder is managed; the write is our own
            folder = log_dir()
            os.makedirs(folder, exist_ok=True)
            day = now.strftime("%Y%m%d")
            with open(os.path.join(folder, "exec-%s.jsonl" % day), "ab") as f:
                f.write(data)           # one write: lines of parallel writers do not interleave
            if _state["swept"] != day:            # first write of the day
                _state["swept"] = day
                _sweep(folder)
    except (OSError, ValueError) as e:        # a log must never break the call
        if _state["warned"]:
            return None
        _state["warned"] = True
        return "exec log off: %s" % e
    return None
