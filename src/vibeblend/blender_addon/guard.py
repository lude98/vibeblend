"""Permission guard: tiers, allowed write folders and an audit hook that only watches user code.

Stdlib only (no bpy), so it is testable in plain Python. Tiers: read < scene < files.
Defaults (tier files, allow "*") change nothing and never install the hook.
Known limit: on Linux/macOS a dir_fd-relative os.open is judged against the working directory
(the "open" audit event carries no dir_fd).
"""
import contextlib
import fnmatch
import os
import sys
import tempfile
import threading

TIERS = ("read", "scene", "files")
FILE_STEPS = ("export", "engine_verify")

_lock = threading.Lock()
_tls = threading.local()
_state = {"tier": "files", "allow": "*", "managed_base": None, "log_dir": None, "log_on": None}
_added = []          # folders added by add_managed (the ledger root)
_hook_installed = False
_user_depth = 0      # user_code() blocks running on any thread
_saved_bytecode = False
_bytecode_set = False     # this outermost user_code() block switched sys.dont_write_bytecode on
_ADDON_DIR = os.path.normcase(os.path.realpath(os.path.dirname(os.path.abspath(__file__))))
_CTX_FILE = os.path.normcase(os.path.abspath(contextlib.__file__))


def _norm(p):
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def _inside(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _from_addon():
    """True when the code calling trusted() / add_managed() lies inside the add-on folder (call-time check; user code
    runs as "<string>" / "<vb>", never from there). contextlib's own frame in between is skipped. A file name that is
    not absolute (user code) counts as outside, whatever the working folder is. Goes by the file name only: a
    forged compile() file name passes (guard-rail, not a sandbox)."""
    f = sys._getframe(3)       # _from_addon, _require_addon, trusted/add_managed, caller
    while f is not None and os.path.normcase(os.path.abspath(f.f_code.co_filename)) == _CTX_FILE:
        f = f.f_back
    if f is None or not os.path.isabs(f.f_code.co_filename):
        return False
    return _inside(_norm(f.f_code.co_filename), _ADDON_DIR)


def _require_addon(what):
    if not _from_addon():                  # at the default tier too: a block or folder added then would outlive it
        _refuse("%s from outside the add-on" % what)


def _check_tier(tier):
    if tier not in TIERS:
        raise ValueError("unknown tier %r (%s)" % (tier, ", ".join(TIERS)))


def check_env():
    """ValueError (one clear line) when VIBEBLEND_TIER names no tier; call before anything is registered."""
    t = os.environ.get("VIBEBLEND_TIER") or "files"
    if t not in TIERS:
        raise ValueError("VIBEBLEND_TIER=%r is not a tier (%s)" % (t, ", ".join(TIERS)))


def _cache_root():
    return os.environ.get("VIBEBLEND_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "vibeblend")


def log_dir():
    """Protocol folder: VIBEBLEND_LOG_DIR, else %LOCALAPPDATA%/vibeblend/logs, else ~/.local/state/vibeblend/logs."""
    env = os.environ.get("VIBEBLEND_LOG_DIR")
    if env:
        return env
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "vibeblend", "logs")
    return os.path.join(os.path.expanduser("~"), ".local", "state", "vibeblend", "logs")


def logs_folder():
    """The protocol folder in force: the one captured at configure() (else the environment's)."""
    return _state["log_dir"] or log_dir()


def log_enabled():
    """False when VIBEBLEND_LOG=0 was set at configure() (never configured: the environment's value now)."""
    on = _state.get("log_on")
    return os.environ.get("VIBEBLEND_LOG") != "0" if on is None else on


def _default_managed():
    return [tempfile.gettempdir(), _cache_root(), log_dir()]


def _depth(name):
    return getattr(_tls, name, 0)


def _in_user_code():
    return _depth("user") > 0 and _depth("trusted") == 0 and not getattr(_tls, "busy", False)


def configure(tier=None, allow=None, managed=None):
    """Set tier, allowed write folders and managed folders. None falls back to env, then defaults."""
    global _hook_installed
    with _lock:
        running = _user_depth > 0          # any thread: a worker started by user code must not lift the guard
    if running:
        raise PermissionError("refused: configure while user code runs (tier %s; VIBEBLEND_TIER / VIBEBLEND_ALLOW)"
                              % _state["tier"])
    if tier is None:
        tier = os.environ.get("VIBEBLEND_TIER") or "files"
    _check_tier(tier)
    if allow is None:
        allow = os.environ.get("VIBEBLEND_ALLOW") or "*"
    if isinstance(allow, str):
        allow = [a.strip() for a in allow.split(os.pathsep) if a.strip()]
        if "*" in allow:
            allow = "*"
    elif "*" in allow:
        allow = "*"
    else:
        allow = [a for a in allow if a]
    with _lock:
        _state["tier"] = tier
        _state["allow"] = allow if allow == "*" else [_norm(a) for a in allow]
        # snapshot: user code changing VIBEBLEND_CACHE or tempfile.tempdir later must not widen the defaults
        _state["managed_base"] = [_norm(m) for m in (_default_managed() if managed is None else managed)]
        _state["log_dir"] = log_dir()       # the add-on's log writes go here, whatever user code does to the environment
        _state["log_on"] = os.environ.get("VIBEBLEND_LOG") != "0"      # likewise the on/off switch
        if not is_default() and not _hook_installed:
            sys.addaudithook(_hook)
            _hook_installed = True


def add_managed(path):
    """Add a folder whose writes are always allowed (the ledger root). Add-on code only."""
    _require_addon("add_managed")
    p = _norm(path)
    with _lock:
        if _state["managed_base"] is None:
            _state["managed_base"] = [_norm(m) for m in _default_managed()]
        if p not in _added:
            _added.append(p)


def _managed():
    base = _state["managed_base"]
    if base is None:                       # never configured: nothing to protect yet
        base = [_norm(m) for m in _default_managed()]
    return base + [a for a in _added if a not in base]


def state():
    return {"tier": _state["tier"], "allow": _state["allow"] if _state["allow"] == "*" else list(_state["allow"]),
            "managed": _managed()}


def tier():
    return _state["tier"]


def active():
    """True while the current thread runs user code (and not our own trusted code)."""
    return _in_user_code()


def record(text):
    """Note a refusal made outside the audit hook (file operators) in the running user_code() record."""
    rec = getattr(_tls, "rec", None)
    if rec is not None:
        rec.refused.append(text[len("refused: "):] if text.startswith("refused: ") else text)


def count_op():
    rec = getattr(_tls, "rec", None)
    if rec is not None:
        rec.ops += 1


def is_default():
    return _state["tier"] == "files" and _state["allow"] == "*"


def allowed(path):
    """Write permission for path at the current tier."""
    p = _norm(path)
    if any(_inside(p, m) for m in _managed()):
        return True
    if _state["tier"] == "files":
        allow = _state["allow"]
        return allow == "*" or any(_inside(p, a) for a in allow)
    return False


class _Record:
    def __init__(self):
        self.refused = []
        self.ops = 0          # operators the code called (each may push an undo step)


@contextlib.contextmanager
def user_code():
    """Mark the current thread as running user code; yields a record with the refusals.

    sys.dont_write_bytecode is set meanwhile so imports never try to write .pyc files (restored afterwards); at the
    default tier nothing is guarded, so the flag is left alone.
    """
    global _user_depth, _saved_bytecode, _bytecode_set
    rec = _Record()
    prev = getattr(_tls, "rec", None)
    _tls.rec = rec
    _tls.user = _depth("user") + 1
    with _lock:
        if _user_depth == 0 and not is_default():
            _saved_bytecode = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            _bytecode_set = True
        _user_depth += 1
    try:
        yield rec
    finally:
        with _lock:
            _user_depth -= 1
            if _user_depth == 0 and _bytecode_set:
                sys.dont_write_bytecode = _saved_bytecode
                _bytecode_set = False
        _tls.user = _depth("user") - 1
        _tls.rec = prev


@contextlib.contextmanager
def trusted():
    """Our own code inside user_code(): the hook stays quiet. Add-on code only (user code is refused)."""
    _require_addon("trusted")
    _tls.trusted = _depth("trusted") + 1
    try:
        yield
    finally:
        _tls.trusted = _depth("trusted") - 1


def require(tier, what):
    """None when the current tier reaches tier, else the refusal line."""
    cur = _state["tier"]
    if TIERS.index(cur) >= TIERS.index(tier):
        return None
    return "%s: refused: tier %s, needs %s (VIBEBLEND_TIER)" % (what, cur, tier)


# loading a file replaces the scene (the undo stack goes with it): tier scene
_NEEDS_SCENE = ("wm.open_mainfile", "import_scene.*", "wm.*_import", "wm.read_homefile", "wm.read_factory_settings",
                "wm.revert_mainfile", "wm.recover_last_session", "wm.recover_auto_save")
# write to a place the user's setup lives in (no path to judge): tier files
_NEEDS_FILES = ("wm.save_homefile", "wm.save_userpref")
_WRITES = ("wm.save_mainfile", "wm.save_as_mainfile", "export_scene.*", "wm.*_export", "image.save_as",
           "render.render", "render.opengl", "text.save_as", "screen.screenshot*", "sound.mixdown")


def checked(idname):
    """True when ops_check judges this operator (the others pass through untouched)."""
    return any(fnmatch.fnmatchcase(idname, pat) for pat in _NEEDS_SCENE + _NEEDS_FILES + _WRITES)


def ops_check(idname, path):
    """Refusal text for a file operator, or None."""
    if any(fnmatch.fnmatchcase(idname, pat) for pat in _NEEDS_FILES):
        if TIERS.index(_state["tier"]) < TIERS.index("files"):
            return "refused: %s needs files (tier %s)" % (idname, _state["tier"])
        return None
    if any(fnmatch.fnmatchcase(idname, pat) for pat in _NEEDS_SCENE):
        if TIERS.index(_state["tier"]) < TIERS.index("scene"):
            return "refused: %s needs scene (tier %s)" % (idname, _state["tier"])
        return None
    if any(fnmatch.fnmatchcase(idname, pat) for pat in _WRITES):
        if path and not allowed(path):
            return "refused: write %s (tier %s)" % (path, _state["tier"])
    return None


# ---- audit hook -----------------------------------------------------------------------------------------------

_WRITE_FLAGS = tuple(getattr(os, n, 0) for n in ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND"))


def _is_write_open(mode, flags):
    if isinstance(mode, str):
        return any(c in mode for c in "wax+")
    if isinstance(flags, int):
        return any(flags & f for f in _WRITE_FLAGS if f)
    return False


def _refuse(what):
    rec = getattr(_tls, "rec", None)
    if rec is not None:
        rec.refused.append(what)
    raise PermissionError("refused: %s (tier %s; VIBEBLEND_TIER / VIBEBLEND_ALLOW)" % (what, _state["tier"]))


def _fd_path(fd):
    """Folder an open directory descriptor points at (Linux /proc, macOS F_GETPATH), else None."""
    try:
        if sys.platform.startswith("linux"):
            return os.readlink("/proc/self/fd/%d" % fd)
        import fcntl
        res = fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024)
        return os.fsdecode(res.split(b"\0", 1)[0])
    except Exception:
        return None


def _resolve(path, dir_fd=None, fd_path=_fd_path):
    """Absolute path for a dir_fd-relative name; None when it cannot be resolved."""
    if dir_fd is None or dir_fd == -1 or os.path.isabs(path):
        return path
    base = fd_path(dir_fd)
    return os.path.join(base, path) if base else None


def _check_write(*items):
    """Items are paths or (path, dir_fd) pairs."""
    for p in items:
        dir_fd = None
        if isinstance(p, tuple):
            p, dir_fd = p
        if isinstance(p, bytes):
            p = os.fsdecode(p)
        elif isinstance(p, os.PathLike):
            p = os.fspath(p)
            if isinstance(p, bytes):
                p = os.fsdecode(p)
        if not isinstance(p, str):
            continue                      # file descriptors etc.
        full = _resolve(p, dir_fd)
        if full is None:
            _refuse("write " + p)
        if not allowed(full):
            _refuse("write " + full)


def _arg(args, i):
    return args[i] if len(args) > i else None


def _check_process(what):
    if _state["tier"] == "files" and _state["allow"] == "*":
        return
    if isinstance(what, (list, tuple)):
        what = what[0] if what else ""
    if isinstance(what, bytes):
        what = os.fsdecode(what)
    if isinstance(what, os.PathLike):
        what = os.fspath(what)
    _refuse("process %s" % (what,))


def _hook(event, args):
    if not _in_user_code() or is_default():
        return
    _tls.busy = True
    try:
        if event == "open":
            if _is_write_open(args[1] if len(args) > 1 else None, args[2] if len(args) > 2 else None):
                _check_write(args[0])
        elif event in ("os.remove", "os.rmdir", "shutil.rmtree"):
            _check_write((args[0], _arg(args, 1)))        # rmtree: (path,) on 3.10, (path, dir_fd) on 3.11+
        elif event in ("os.mkdir", "os.chmod"):
            _check_write((args[0], _arg(args, 2)))
        elif event == "os.truncate":
            _check_write(args[0])
        elif event in ("os.rename", "os.link"):
            _check_write((args[0], _arg(args, 2)), (args[1], _arg(args, 3)))
        elif event == "shutil.move":
            _check_write(args[0], args[1])
        elif event == "os.symlink":
            _check_write((args[1], _arg(args, 2)))
        elif event == "_winapi.CreateProcess":
            _check_process(args[0] or args[1])
        elif event == "shutil.copyfile":
            _check_write(args[1])
        elif event == "subprocess.Popen":
            _check_process(args[0] if args[0] else args[1])
        elif event in ("os.system", "os.exec", "os.posix_spawn", "os.startfile"):
            _check_process(args[0])
        elif event == "os.spawn":
            _check_process(args[1])
    finally:
        _tls.busy = False
